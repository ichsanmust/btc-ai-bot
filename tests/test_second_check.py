"""Temuan "Pemeriksaan kedua, 2 Jan 2027" di bug.md (L21 sampai L28, B10, B14)."""
import asyncio
from dataclasses import replace
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from bot import notifier as notifier_mod
from bot.broker import PaperBroker
from bot.engine import runner as runner_mod
from bot.market.feed import StaleCandles
from bot.market.types import Candle
from bot.models import Counterfactual, Trade
from bot.notifier import QueuedNotifier, fmt_filled
from bot.performance import resolve_counterfactuals, simulate_hold
from bot.settings_store import PeriodBlocked, get_state
from tests.conftest import NOW
from tests.test_planner_runner import T0 as P0, Rig as PlannerRig, rig  # noqa: F401  (fixture)
from tests.test_price_gap import M, gap  # noqa: F401  (fixture)
from tests.test_runner import FEES, PRICE, T0, FakeFeed, flat, make_runner, order, reload, spike_feed, wait_synced

H4 = 14400


# ---- L21: harga yang gagal diproses diperiksa ulang ----------------------------------------------
async def test_prices_that_failed_to_process_are_replayed(gap):  # noqa: F811
    """Database mati 30 detik saat harga menembus SL, lalu harga kembali: dulu posisi tetap terbuka."""
    t = gap.open()
    await gap.price(PRICE, M + 60)
    good = gap.broker.session_factory

    def down():
        raise RuntimeError("database mati")

    gap.broker.session_factory = gap.r.session_factory = down
    for i in range(1, 31):
        await gap.price(99_000.0, M + 60 + i)
    gap.broker.session_factory = gap.r.session_factory = good
    assert reload(gap.sf, t.id).status == "OPEN"
    gap.feed.candles["Min1"] = [Candle(M, PRICE, PRICE, PRICE, PRICE, 1.0), Candle(M + 60, PRICE, PRICE, 98_900, PRICE, 1.0)]
    await gap.price(PRICE, M + 101)
    await wait_synced(gap.r)
    got = reload(gap.sf, t.id)
    assert got.status == "CLOSED" and got.exit_reason == "SL"


async def test_restart_replays_prices_that_failed_to_process(gap):  # noqa: F811
    gap.open()
    await gap.price(PRICE, M + 60)

    async def broken(price, now):
        raise RuntimeError("gagal")

    gap.r.ai.on_tick = broken
    gap.feed.klines = broken  # pemeriksaan ulangnya juga belum bisa
    for i in range(1, 40):
        await gap.price(PRICE, M + 60 + i)
    with gap.sf() as s:
        assert get_state(s, "last_tick_ts") <= M + 61


async def test_an_account_that_keeps_failing_does_not_flood_mexc(gap):  # noqa: F811
    async def broken(price, now):
        raise RuntimeError("gagal terus")

    gap.r.ai.on_tick = broken
    gap.feed.candles["Min1"] = flat("Min1", M, M + 600)
    for i in range(300):
        await gap.price(PRICE, M + 60 + i)
        await wait_synced(gap.r)
    assert 1 <= len(gap.feed.requests) <= 10  # bukan satu permintaan per harga


def fail_once(gap, price, t):
    """Satu harga gagal diproses akun AI karena database mati."""
    async def run():
        good = gap.broker.session_factory
        gap.broker.session_factory = lambda: (_ for _ in ()).throw(RuntimeError("database mati"))
        await gap.price(price, t)
        gap.broker.session_factory = good
    return run()


SL_HIT = [Candle(M, PRICE, PRICE, PRICE, PRICE, 1.0), Candle(M + 60, PRICE, PRICE, 98_900, PRICE, 1.0)]


@pytest.mark.parametrize("step", ["trail", "answer"])
async def test_sl_is_not_moved_before_the_failed_price_is_checked(gap, step):  # noqa: F811
    """SL yang digeser lebih dulu membuat candle 1 menitnya tidak bisa membuktikan SL lama tersentuh."""
    t = gap.open()
    await gap.price(PRICE, M + 60)
    await fail_once(gap, 99_000.0, M + 61)
    gap.feed.candles["Min1"] = SL_HIT

    async def move(*a):
        if gap.broker.active_trade() is not None:
            gap.broker.set_sl(t.id, t.sl_current + 10, gap.t, actor="Trailing Stop")

    async def answer():
        await gap.r.ai.wait_price()
        await move()

    async def atr(now):
        pass

    gap.r.ai.on_hour_close, gap.r.market.refresh_atr = move, atr
    task = asyncio.create_task(gap.r._hour_close(M + 62) if step == "trail" else answer())
    for i in range(62, 80):
        for _ in range(10):
            await asyncio.sleep(0)
        await gap.price(PRICE, M + i)
        await wait_synced(gap.r)
    await asyncio.wait_for(task, 1)
    assert reload(gap.sf, t.id).exit_reason == "SL"


async def test_t1_level_waits_for_the_failed_price(gap):  # noqa: F811
    c = c4h(M // H4 * H4 - 60 * H4)
    gap.feed.candles["Hour4"] = c
    await gap.price(PRICE, M + 60)
    armed = []
    gap.r.t1.on_4h_close = lambda *a: armed.append(gap.r._unchecked("T1"))

    async def broken(price, now):
        raise RuntimeError("gagal")

    good, gap.r.t1.on_tick = gap.r.t1.on_tick, broken
    await gap.price(PRICE, M + 61)
    gap.r.t1.on_tick = good
    gap.feed.candles["Min1"] = flat("Min1", M, M + 200)
    task = asyncio.create_task(gap.r._four_hour_step(M + 61))
    for i in range(62, 80):
        for _ in range(10):
            await asyncio.sleep(0)
        await gap.price(PRICE, M + i)
        await wait_synced(gap.r)
    await asyncio.wait_for(task, 1)
    assert armed == [False]


async def test_one_failing_account_does_not_hold_the_others(gap, monkeypatch):  # noqa: F811
    """T1 gagal terus selama 1 jam: trailing Lonjakan tetap jalan, dan periode baru hanya ditolak di awal."""
    trailed, blocked = [], 0

    async def trail(now):
        trailed.append(now)

    async def quiet(price, now):
        pass

    async def broken(price, now):
        raise RuntimeError("gagal terus")

    eng = SimpleNamespace(on_5m_trail=trail, on_tick=quiet, account="SPK", gaps=0, label="Lonjakan")
    monkeypatch.setattr(gap.r, "_pair", lambda: [(eng, gap.broker)])
    gap.r.t1.on_tick = broken
    gap.feed.candles["Min1"] = flat("Min1", M, M + 4000)
    for i in range(3600):
        await gap.price(PRICE, M + 60 + i)
        await wait_synced(gap.r)
        if i % 300 == 5:
            await gap.r._five_min_step(M + 60 + i)
            try:
                gap.r.start_period(M + 60 + i, PRICE)
            except PeriodBlocked:
                blocked += 1
    assert len(trailed) == 12 and blocked == 1


async def test_own_steps_of_a_failing_account_are_not_held_forever(gap):  # noqa: F811
    async def broken(price, now):
        raise RuntimeError("gagal terus")

    gap.r.ai.on_tick = broken
    gap.feed.candles["Min1"] = flat("Min1", M, M + 600)
    await gap.price(PRICE, M + 60)
    task = asyncio.create_task(gap.r.ai.wait_price())
    for i in range(61, 61 + runner_mod.FAILED_HOLD_S + 5):
        await asyncio.sleep(0)
        await gap.price(PRICE, M + i)
        await wait_synced(gap.r)
    await asyncio.wait_for(task, 1)


async def test_failed_recovery_of_one_account_is_told_once(gap, monkeypatch):  # noqa: F811
    async def broken(price, now):
        raise RuntimeError("gagal terus")

    def bad(*a, **kw):
        raise RuntimeError("gagal terus")

    other = SimpleNamespace(changed_ts=lambda: 0, replay_candle=bad)
    eng = SimpleNamespace(on_tick=broken, account="AIP", gaps=0, label="AI Perencana", publish_position=lambda: None)
    monkeypatch.setattr(gap.r, "_pair", lambda: [(eng, other)])
    gap.r.t1.on_tick = broken
    gap.feed.candles["Min1"] = flat("Min1", M, M + 900)
    for i in range(600):
        await gap.price(PRICE, M + 60 + i)
        await wait_synced(gap.r)
    assert len(gap.feed.requests) > 3
    assert len([m for m in gap.notifier.sent if "pemulihan akun AI Perencana gagal" in m]) == 1


def down(*a, **kw):
    raise RuntimeError("database mati")


async def spin(n=30):
    for _ in range(n):
        await asyncio.sleep(0)


async def test_account_whose_recheck_fails_is_checked_again(rig):  # noqa: F811
    """AI Perencana dan Lonjakan dipulihkan terpisah: gagalnya tidak menggagalkan pemeriksaan, tetapi juga bukan selesai."""
    t = rig.broker.open(order(), "PLAN", 24, P0 - 600, price=PRICE)
    await rig.price(PRICE, P0 + 61)
    good, rig.broker.session_factory = rig.broker.session_factory, down
    await rig.price(99_000.0, P0 + 62)
    rig.feed.candles["Min1"] = [Candle(P0 - 60 + 60 * i, PRICE, PRICE, 98_900 if i == 2 else PRICE, PRICE, 1.0) for i in range(8)]
    for i in range(63, 69):
        await rig.price(PRICE, P0 + i)
        await wait_synced(rig.r)
    assert len(rig.feed.requests) >= 1
    rig.broker.session_factory = good
    for i in range(69, 160):
        await rig.price(PRICE, P0 + i)
        await wait_synced(rig.r)
    assert reload(rig.sf, t.id).exit_reason == "SL" and rig.r._failed_from == {}


async def test_account_that_cannot_be_recovered_is_given_up(rig, monkeypatch):  # noqa: F811
    rig.broker.open(order(), "PLAN", 24, P0 - 600, price=PRICE)
    monkeypatch.setattr(rig.broker, "replay_candle", down)
    rig.feed.candles["Min1"] = flat("Min1", P0 - 600, P0 + 6000)
    await rig.price(PRICE, P0 + 1)
    good, rig.planner.on_tick = rig.planner.on_tick, down
    await rig.price(PRICE, P0 + 2)
    rig.planner.on_tick = good
    for i in range(3, 5000):
        await rig.price(PRICE, P0 + i)
        await wait_synced(rig.r)
    assert rig.r._failed_from == {} and 5 < len([q for q in rig.feed.requests if q[0] == "Min1"]) < 80


async def test_spike_does_not_close_a_position_whose_sl_is_unchecked(session_factory, monkeypatch):
    rig = PlannerRig(session_factory, monkeypatch, spike_on=True)  # noqa: F811
    rig.planner.market = rig.follow.market = rig.r.market
    p = PRICE + 1500
    spike_feed(rig.feed, P0, p)
    t = rig.broker.open(order("SHORT", sl=p + 300, tp=p - 3000), "PLAN", 24, P0 - 600, price=p)
    rig.feed.candles["Min1"] = [Candle(P0 - 60, p, p, p, p, 1.0), Candle(P0, p, p + 400, p, p, 1.0)]
    await rig.price(p, P0 + 1)
    step = asyncio.create_task(rig.r._planner_step(P0 + 8))
    rig.t = P0 + 8
    await spin()
    good, rig.broker.session_factory = rig.broker.session_factory, down
    await rig.price(p + 400, P0 + 9)
    rig.broker.session_factory = good
    for i in range(10, 30):
        await rig.price(p, P0 + i)
        await wait_synced(rig.r)
        await spin()
    await step
    assert reload(rig.sf, t.id).exit_reason == "SL"


async def test_hold_has_a_limit_when_failures_come_and_go(gap):  # noqa: F811
    n = 0

    async def flaky(price, now):
        nonlocal n
        n += 1
        if n % 30 == 1:
            raise RuntimeError("gagal")

    async def no_candles(*a):
        raise RuntimeError("MEXC")

    gap.r.t1.on_tick, gap.feed.klines = flaky, no_candles
    await gap.price(PRICE, M + 60)
    task = asyncio.create_task(gap.r.wait_price("T1"))
    for i in range(61, 62 + 2 * runner_mod.FAILED_HOLD_S):
        await asyncio.sleep(0)
        await gap.price(PRICE, M + i)
        await wait_synced(gap.r)
    await asyncio.wait_for(task, 1)


async def test_hourly_check_of_the_ai_does_not_wait_for_ai_perencana(rig):  # noqa: F811
    done, real = [], rig.feed.klines

    async def hour(now, price):
        done.append(now - P0)

    async def no_minutes(interval, *a):
        if interval == "Min1":
            raise RuntimeError("MEXC")
        return await real(interval, *a)

    rig.r.ai.on_hour_close, rig.planner.on_tick, rig.feed.klines = hour, down, no_minutes
    await rig.price(PRICE, P0 + 1)
    task = asyncio.create_task(rig.r._hour_close(P0 + 5))
    for i in range(6, 200):
        await spin(5)
        await rig.price(PRICE, P0 + i)
        await wait_synced(rig.r)
    await asyncio.wait_for(task, 1)
    assert len(done) == 1 and done[0] < 10


async def test_t1_long_level_does_not_wait_for_t1(gap):  # noqa: F811
    gap.feed.candles["Hour4"] = c4h(M // H4 * H4 - 60 * H4)
    order_ = []
    other = SimpleNamespace(account="T1L", on_4h_close=lambda *a: order_.append("T1L"))
    gap.r.t1.on_4h_close = lambda *a: order_.append("T1")
    gap.r._t1_engines = lambda: [gap.r.t1, other]
    gap.t = M + 61
    gap.r._missed("T1", M)
    gap.r._hold("T1")
    gap.r._checked = lambda account: asyncio.sleep(0)
    assert await gap.r._four_hour_step(M + 61)
    assert order_ == ["T1L", "T1"]


async def test_step_released_just_before_a_failed_price_waits_again(gap):  # noqa: F811
    """Banyak harga datang tanpa jeda: langkahnya dilepas di harga pertama, lalu harga berikutnya gagal di SL."""
    gap.open()
    await gap.price(PRICE, M + 60)
    seen = []

    async def step():
        await gap.r.wait_price("AI")
        seen.append(gap.r._unchecked("AI"))

    task = asyncio.create_task(step())
    await asyncio.sleep(0)
    await gap.price(PRICE, M + 61)
    await fail_once(gap, 99_000.0, M + 61)
    gap.feed.candles["Min1"] = SL_HIT
    for i in range(62, 80):
        await asyncio.sleep(0)
        await gap.price(PRICE, M + i)
        await wait_synced(gap.r)
    await asyncio.wait_for(task, 1)
    assert seen == [False]


# ---- L22: level T1 yang sudah terpakai tidak dipasang lagi ---------------------------------------
def c4h(start, n=60):
    return [Candle(start + i * H4, PRICE, PRICE + 100, PRICE - 100, PRICE, 1.0) for i in range(n)]


@pytest.fixture
def t1(session_factory):
    return make_runner(session_factory)[0].t1


def restart(t1, sf):
    return type(t1)(sf, t1.broker, t1.notifier, t1.hub, t1.mmr_getter, t1.env)


async def test_used_t1_level_is_not_armed_again_by_a_restart(t1, session_factory):
    c = c4h(T0 - 60 * H4)
    t1.on_4h_close(c, T0)
    hi = t1.armed().hi
    await t1.on_tick(hi + 1, T0 + 10)
    await t1.on_tick(hi - 10_000, T0 + 20)  # kena SL
    again = restart(t1, session_factory)
    again.on_4h_close(c, T0 + 60)  # dijalankan setiap start
    assert again.armed() is None
    again.on_4h_close(c4h(T0 - 59 * H4), T0 + H4)
    assert again.armed() is not None


async def test_t1_level_dropped_during_a_position_stays_dropped(t1, session_factory):
    t1.on_4h_close(c4h(T0 - 60 * H4), T0)
    hi = t1.armed().hi
    await t1.on_tick(hi + 1, T0 + 10)
    later = c4h(T0 - 59 * H4)
    t1.on_4h_close(later, T0 + H4)
    await t1.on_tick(hi - 10_000, T0 + H4 + 20)
    again = restart(t1, session_factory)
    again.on_4h_close(later, T0 + H4 + 60)
    assert again.armed() is None


async def test_t1_level_is_used_even_when_the_bot_died_right_after_the_order(t1, session_factory):
    c = c4h(T0 - 60 * H4)
    t1.on_4h_close(c, T0)
    hi = t1.armed().hi

    def died(arm):
        raise KeyboardInterrupt

    t1._set_arm = died
    with pytest.raises(KeyboardInterrupt):
        await t1.on_tick(hi + 1, T0 + 10)
    again = restart(t1, session_factory)
    again.on_4h_close(c, T0 + 60)
    await again.on_tick(hi - 10_000, T0 + 70)  # kena SL
    await again.on_tick(hi + 1, T0 + 80)
    with session_factory() as s:
        assert s.query(Trade).count() == 1


async def test_new_t1_level_survives_when_the_old_one_was_used_after_the_close(t1, session_factory):
    """Level lama terisi beberapa detik setelah candle 4 jam tutup, sebelum level baru dipasang."""
    t1.on_4h_close(c4h(T0 - 60 * H4), T0)
    hi = t1.armed().hi
    t1._arm = replace(t1.armed(), lo=0.0)  # supaya hanya LONG yang terisi
    await t1.on_tick(hi + 1, T0 + H4 + 3)
    await t1.on_tick(hi - 10_000, T0 + H4 + 30)
    later = c4h(T0 - 59 * H4)
    t1.on_4h_close(later, T0 + H4 + 60)
    again = restart(t1, session_factory)
    again.on_4h_close(later, T0 + H4 + 90)
    assert again.armed() == t1.armed() and again.armed() is not None


def test_unused_t1_level_survives_a_restart(t1, session_factory):
    c = c4h(T0 - 60 * H4)
    t1.on_4h_close(c, T0)
    again = restart(t1, session_factory)
    again.on_4h_close(c, T0 + 60)
    assert again.armed() == t1.armed() and again.armed() is not None


# ---- L23: "andai ditahan" keluar di harga pembukaan bila melompati SL ----------------------------
@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_hold_exit_past_the_sl_uses_the_open(side):
    d = 1 if side == "LONG" else -1

    def hold(candles, start):
        return simulate_hold(side, PRICE, 0.02, 10.0, PRICE - d * 500, PRICE + d * 1000, start, NOW + 3600, candles, FEES, "MARKET")

    def bar(t, *p):
        o, far, near, c = (PRICE + d * x for x in p)
        return Candle(t, o, max(far, near), min(far, near), c, 1.0)

    at_sl = hold([bar(NOW, 0, -600, 10, -100)], NOW)
    jumped = hold([bar(NOW, -2000, -2100, -1900, -2000)], NOW)
    assert at_sl == pytest.approx(-1.0, abs=0.15) and jumped == pytest.approx(-4.0, abs=0.15)
    # candle yang sudah berjalan saat aksi: pembukaannya dari sebelum aksi, jadi tidak dipakai
    assert hold([bar(NOW, -2000, -2100, 10, -100)], NOW + 30) == at_sl


# ---- L24: penilaian "andai ditahan" ---------------------------------------------------------------
@pytest.fixture
def two_closed(session_factory):
    b = PaperBroker("AI", session_factory, FEES)
    ids = []
    with session_factory() as s:
        for i in range(2):
            t = b.open(order(), "FIRST", 1, NOW + i * 10, price=PRICE)
            b.close(t.id, PRICE, NOW + i * 10 + 5)
            s.add(Counterfactual(trade_id=t.id, first_action="CLOSE_NOW", first_action_ts=NOW + i * 10 + 1))
            ids.append(t.id)
        s.commit()
    return ids


async def test_one_failed_fetch_keeps_the_others(session_factory, two_closed):
    async def fetch(a, b):
        fetch.n += 1
        if fetch.n == 1:
            raise RuntimeError("MEXC 500")
        return flat("Min1", a, b)

    fetch.n = 0
    with session_factory() as s, pytest.raises(RuntimeError):  # tetap dilaporkan gagal di Jadwal
        await resolve_counterfactuals(s, fetch, FEES, NOW + 9000)
    with session_factory() as s:
        assert [s.get(Counterfactual, i).resolved for i in two_closed] == [False, True]


async def test_replay_judges_old_trades_too(session_factory, two_closed):
    """Replay menilai semuanya sekali di akhir jendela, jadi trade awal sudah berumur lebih dari 14 hari."""
    async def fetch(a, b):
        return flat("Min1", a // 60 * 60, b)

    with session_factory() as s:
        late = NOW + 40 * 86400
        assert await resolve_counterfactuals(s, fetch, FEES, late) == 0
        assert await resolve_counterfactuals(s, fetch, FEES, late, give_up_s=None) == 2


async def test_no_connection_is_held_while_waiting_for_mexc(session_factory, two_closed):
    with session_factory() as s:
        async def fetch(a, b):
            assert not s.in_transaction()
            return flat("Min1", a, b)

        assert await resolve_counterfactuals(s, fetch, FEES, NOW + 9000) == 2


async def test_candles_that_never_come_are_not_asked_forever(session_factory, two_closed):
    async def gone(a, b):
        gone.n += 1
        return []

    gone.n = 0
    with session_factory() as s:
        await resolve_counterfactuals(s, gone, FEES, NOW + 86400)
        assert gone.n == 2
        await resolve_counterfactuals(s, gone, FEES, NOW + 90 * 86400)
    assert gone.n == 2


# ---- L25, L26 --------------------------------------------------------------------------------------
def test_filled_message_of_a_trade_already_closed_shows_its_size(session_factory):
    b = PaperBroker("AI", session_factory, FEES)
    t = b.open(order(order_type="LIMIT"), "FIRST", 24, NOW, price=101_200)
    assert [e.kind for e in b.on_tick(99_400, NOW + 5)] == ["FILLED", "SL"]
    text = fmt_filled(reload(session_factory, t.id))
    assert "Ukuran: 0.0200 BTC" in text and "Margin: 1,000.00 USDT (2x)" in text


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
@pytest.mark.parametrize("open_, close, kinds", [
    (1200, 50, ["FILLED"]),          # TP tersentuh sebelum harga turun ke limit
    (1200, 1100, ["FILLED", "TP"]),  # ditutup di atas TP: pasti tersentuh sesudah terisi
    (-10, 50, ["FILLED", "TP"]),     # terisi sejak pembukaan: seluruh candle berlaku
])
def test_tp_in_the_candle_that_fills_the_limit(session_factory, side, open_, close, kinds):
    d = 1 if side == "LONG" else -1
    b = PaperBroker("AI", session_factory, FEES)
    b.open(order(side, "LIMIT", sl=PRICE - d * 500, tp=PRICE + d * 1000), "FIRST", 24, NOW, price=PRICE + d * 1200)
    hi, lo = PRICE + d * 1250, PRICE - d * 20
    events = b.replay_candle(Candle(NOW + 60, PRICE + d * open_, max(hi, lo), min(hi, lo), PRICE + d * close, 1.0))
    assert [e.kind for e in events] == kinds


# ---- L27, L28 --------------------------------------------------------------------------------------
@pytest.fixture
def fast(monkeypatch):
    async def sleep(s):
        pass
    monkeypatch.setattr(runner_mod, "_sleep", sleep)


async def test_spike_notice_waits_for_the_newest_candle(session_factory, fast, monkeypatch):
    r, feed, *_ = make_runner(session_factory)
    now = T0 // 900 * 900 + 10
    seen, plain = [], feed.klines
    monkeypatch.setattr(runner_mod, "spike_signal", lambda c15, c1h, n: seen.append((c15[-1].time, c1h[-1].time)))

    async def late(interval, start, end):  # candle terbaru baru ada di jawaban kedua
        late.n[interval] = late.n.get(interval, 0) + 1
        got = await plain(interval, start, end)
        return got if late.n[interval] > 1 else [c for c in got if c.time + 2 * tf[interval] <= now]

    late.n, tf = {}, {"Min15": 900, "Min60": 3600}
    for k, step in tf.items():
        feed.candles[k] = flat(k, now // step * step - 120 * step, now)
    feed.klines = late
    await r._spike_step(now)
    assert seen == [(now // 900 * 900 - 900, now // 3600 * 3600 - 3600)]


async def test_atr_refresh_asks_again_for_the_newest_hour(session_factory, fast):
    r, feed, *_ = make_runner(session_factory)
    now = T0 // 3600 * 3600 + 5
    hours = flat("Min60", now // 3600 * 3600 - 40 * 3600, now)
    feed.candles["Min60"] = hours[:-2]  # candle terakhir belum ada, juga setelah diminta ulang
    await r.market.refresh_atr(now)  # baru mulai: ATR sedikit lama lebih baik daripada tidak ada
    assert r.market.atr1h() == pytest.approx(20.0)
    with pytest.raises(StaleCandles):
        await r.market.refresh_atr(now)
    assert r.market.atr1h() == pytest.approx(20.0)


async def test_background_step_that_reports_failure_is_shown_as_failed(session_factory):
    r = make_runner(session_factory)[0]

    async def failed():
        return False

    r._spawn(failed(), "4h")
    await asyncio.gather(*r._tasks)
    await asyncio.sleep(0)
    assert r.trace.snapshot()["jobs"]["4h"]["ok"] is False


# ---- B10: pesan Telegram yang gagal dicoba lagi --------------------------------------------------
class Telegram:
    def __init__(self, *answers):
        self.answers, self.got = list(answers), []

    def __call__(self, request):
        answer = self.answers.pop(0) if self.answers else 200
        if isinstance(answer, Exception):
            raise answer
        code, body = answer if isinstance(answer, tuple) else (answer, {})
        if code == 200:
            self.got.append(parse_qs(request.content.decode())["text"][0].split("\n")[1])
        return httpx.Response(code, json=body)


async def send_all(tg, *texts, **kw):
    async with httpx.AsyncClient(transport=httpx.MockTransport(tg)) as http:
        n = QueuedNotifier("t", "1", http=http, **kw)
        for text in texts:
            await n.send(text)
        await asyncio.wait_for(n._task, 2)
    return tg.got


@pytest.fixture
def waits(monkeypatch):
    out = []

    async def wait(self, seconds):
        out.append(seconds)
        await asyncio.sleep(0)
    monkeypatch.setattr(QueuedNotifier, "_wait", wait)
    return out


async def test_failed_message_is_sent_again_in_order(waits):
    tg = Telegram(500, httpx.ConnectError("putus"), (429, {"parameters": {"retry_after": 37}}))
    assert await send_all(tg, "kena SL", "pesan kedua") == ["kena SL", "pesan kedua"]
    assert waits == [*notifier_mod.RETRY_WAIT_S[:2], 37]


async def test_message_telegram_refuses_is_not_sent_again(waits):
    assert await send_all(Telegram(400, 403), "a", "b", "c") == ["c"] and waits == []


async def test_old_message_is_given_up(waits, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(notifier_mod, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    async def wait(self, seconds):
        clock[0] += notifier_mod.GIVE_UP_S / 2 + 1
    monkeypatch.setattr(QueuedNotifier, "_wait", wait)
    assert await send_all(Telegram(500, 500, 500), "lama", "baru") == ["baru"]


async def test_close_does_not_wait_for_the_next_try():
    async with httpx.AsyncClient(transport=httpx.MockTransport(Telegram(500, 200))) as http:
        n = QueuedNotifier("t", "1", http=http, close_timeout=1)
        await n.send("x")
        await asyncio.sleep(0.05)  # gagal sekali, sekarang menunggu percobaan berikutnya
        await asyncio.wait_for(n.close(), 0.5)
        assert n._task.done()


# ---- B14: candle yang sama tidak diminta berulang ------------------------------------------------
@pytest.fixture
def kept(monkeypatch):
    feed = FakeFeed()
    feed.closed_cache = {}
    clock = [T0]
    monkeypatch.setattr(runner_mod, "_now", lambda: clock[0])
    feed.candles["Min15"] = flat("Min15", T0 // 900 * 900 - 200 * 900, T0 + 3600)
    return feed, clock


async def test_closed_candles_are_kept_for_a_moment(kept, fast):
    feed, clock = kept
    want = await runner_mod.fetch_closed(feed, "Min15", 100, T0, 1)
    got = await runner_mod.fetch_closed(feed, "Min15", 20, T0 + 5, 1)
    assert got == want[-20:] and len(feed.requests) == 1
    await runner_mod.fetch_closed(feed, "Min15", 150, T0 + 5, 1)  # lebih panjang: diminta
    assert len(feed.requests) == 2
    clock[0] = T0 + 120  # MEXC bisa merevisi candle yang baru tutup, jadi tidak disimpan lama
    await runner_mod.fetch_closed(feed, "Min15", 20, T0 + 120, 1)
    assert len(feed.requests) == 3


async def test_kept_candles_are_never_from_before_the_newest_close(kept, fast):
    feed, clock = kept
    edge = T0 // 900 * 900 + 900
    clock[0] = edge - 1
    await runner_mod.fetch_closed(feed, "Min15", 20, edge - 1, 1)
    clock[0] = edge + 5
    got = await runner_mod.fetch_closed(feed, "Min15", 20, edge + 5, 1)
    assert got[-1].time == edge - 900 and len(feed.requests) == 2


async def test_incomplete_candles_are_not_kept(kept, fast):
    feed, _ = kept
    del feed.candles["Min15"][195]
    await runner_mod.fetch_closed(feed, "Min15", 100, T0, 1)
    await runner_mod.fetch_closed(feed, "Min15", 100, T0, 1)
    assert len(feed.requests) == 2
