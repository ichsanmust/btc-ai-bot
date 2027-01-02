"""Pasar ramai: setiap transaksi MEXC harus murah diproses, dan harga yang telat harus dikenali (L19, L20)."""
import asyncio
import random
from types import SimpleNamespace

import pytest
from sqlalchemy import event

import bot.engine.runner as runner_mod
import bot.market.feed as feed_mod
from bot.broker import PaperBroker
from bot.config import Env
from bot.engine.ai_runner import AIRunner
from bot.engine.follow import FollowRunner
from bot.engine.planner import PlannerRunner
from bot.engine.t1_baseline import T1Baseline
from bot.engine.trigger_watcher import ADVERSE_WINDOW_S, PriceWindow
from bot.events import EventHub
from bot.market.types import Ticker
from bot.models import Trade
from tests.conftest import NOW
from tests.test_ai_runner import long_entry, until
from tests.test_price_gap import gap  # noqa: F401  (fixture)
from tests.test_runner import FEES, PRICE, T0, make_runner, order, reload


class _Notifier:
    async def send(self, text):
        return True


class _Market:
    mmr = 0.004

    def atr1h(self):
        return 400.0


@pytest.fixture
def sql(session_factory):
    """Banyaknya perintah SQL yang dijalankan."""
    seen = []
    event.listen(session_factory.kw["bind"], "before_cursor_execute", lambda *a: seen.append(a[2]))
    return seen


def _engines(session_factory):
    env, hub, n, m = Env(_env_file=None), EventHub(), _Notifier(), _Market()
    b = {a: PaperBroker(a, session_factory, FEES) for a in ("AI", "AIP", "SPK", "T1", "T1L")}
    return b, [AIRunner(session_factory, b["AI"], None, None, n, hub, m, env),
               PlannerRunner(session_factory, b["AIP"], None, None, n, hub, m, env),
               FollowRunner(session_factory, b["SPK"], n, hub, m, env),
               *(T1Baseline(session_factory, b[a], n, hub, lambda: 0.004, env) for a in ("T1", "T1L"))]


# ---- L19: biaya per transaksi ------------------------------------------------
@pytest.mark.parametrize("with_positions", [False, True])
async def test_quiet_ticks_do_not_touch_the_database(session_factory, sql, with_positions):
    brokers, engines = _engines(session_factory)
    if with_positions:
        for a, b in brokers.items():
            b.open(order(sl=95_000.0, tp=110_000.0), "SPIKE" if a == "SPK" else "FIRST", 24, NOW, price=PRICE)
    for e in engines:
        await e.on_tick(PRICE, NOW + 1)
    sql.clear()
    for i in range(20):
        for e in engines:
            await e.on_tick(PRICE + i, NOW + 2 + i)
    assert sql == []


def test_every_price_still_reaches_sl_and_tp(session_factory):
    b = PaperBroker("AI", session_factory, FEES)
    b.open(order(), "FIRST", 24, NOW, price=PRICE)
    assert b.on_tick(PRICE, NOW + 1) == []
    assert [e.kind for e in b.on_tick(99_500.0, NOW + 1)] == ["SL"]
    assert b.active_trade() is None


@pytest.mark.parametrize("side,prices,kinds", [
    ("LONG", [101_000.0], ["TP"]), ("SHORT", [100_500.0], ["SL"]), ("SHORT", [99_000.0], ["TP"]),
    ("LONG", [70_000.0], ["LIQUIDATION"])])
def test_exits_after_the_position_was_remembered(session_factory, side, prices, kinds):
    b = PaperBroker("AI", session_factory, FEES)
    d = 1 if side == "LONG" else -1
    o = order(side=side, sl=PRICE - d * 500, tp=PRICE + d * 1000)
    if kinds == ["LIQUIDATION"]:
        o.liq_price = 80_000.0
    b.open(o, "FIRST", 24, NOW, price=PRICE)
    b.on_tick(PRICE, NOW + 1)
    assert [e.kind for p in prices for e in b.on_tick(p, NOW + 2)] == kinds


def test_time_stop_and_limit_orders_still_work(session_factory):
    b = PaperBroker("AI", session_factory, FEES)
    b.open(order(order_type="LIMIT"), "FIRST", 1, NOW, price=101_000.0)
    assert b.on_tick(100_800.0, NOW + 1) == []
    assert [e.kind for e in b.on_tick(100_000.0, NOW + 2)] == ["FILLED"]
    assert b.on_tick(100_010.0, NOW + 3) == []
    assert [e.kind for e in b.on_tick(100_010.0, NOW + 2 + 3600)] == ["TIME"]
    b.open(order(order_type="LIMIT"), "FIRST", 1, NOW + 9000, price=101_000.0)
    assert [e.kind for e in b.on_tick(100_800.0, NOW + 9000 + 4 * 3600)] == ["EXPIRED"]


def test_trailing_position_remembers_the_best_price_in_the_database(session_factory):
    b = PaperBroker("SPK", session_factory, FEES)
    t = b.open(order(sl=95_000.0, tp=110_000.0), "SPIKE", 24, NOW, price=PRICE, trail=True)
    for i, p in enumerate((100_200.0, 100_900.0, 100_400.0)):
        b.on_tick(p, NOW + 1 + i)
    with session_factory() as s:
        assert s.get(Trade, t.id).trail_best == 100_900.0
    assert b.active_trade().trail_best == 100_900.0


def test_changes_from_anywhere_are_seen_at_once(session_factory):
    a, other = PaperBroker("AI", session_factory, FEES), PaperBroker("AI", session_factory, FEES)
    assert a.active_trade() is None
    t = other.open(order(), "FIRST", 24, NOW, price=PRICE)
    assert a.active_trade().id == t.id
    a.set_sl(t.id, 99_800.0, NOW + 1, "x")
    assert other.active_trade().sl_current == 99_800.0
    with session_factory() as s:  # update massal, tanpa objek Trade
        s.query(Trade).filter(Trade.id == t.id).update({"sl_current": 99_900.0}, synchronize_session=False)
        s.commit()
    assert a.active_trade().sl_current == 99_900.0
    with session_factory() as s:  # periode baru menutup posisi di transaksi pemanggil
        a.finish(s, PRICE, NOW + 2, "x")
        s.commit()
    assert a.active_trade() is None


def test_rolled_back_change_is_not_remembered(session_factory):
    b = PaperBroker("AI", session_factory, FEES)
    b.open(order(), "FIRST", 24, NOW, price=PRICE)
    with session_factory() as s:
        b.finish(s, PRICE, NOW + 2, "x")
        s.flush()
        s.rollback()
    assert b.active_trade().status == "OPEN"


def test_earlier_snapshot_does_not_change_under_the_caller(session_factory):
    """AIRunner membandingkan trade sebelum dan sesudah menunggu AI."""
    b = PaperBroker("AI", session_factory, FEES)
    t = b.open(order(), "FIRST", 24, NOW, price=PRICE)
    before = b.active_trade()
    b.set_sl(t.id, 99_800.0, NOW + 1, "x")
    assert (before.sl_current, b.active_trade().sl_current) == (99_500.0, 99_800.0)


def test_price_window_equals_the_full_list_and_stays_small():
    rnd, w, full, p = random.Random(7), PriceWindow(ADVERSE_WINDOW_S), [], 100_000.0
    for i in range(20_000):
        ts, p = NOW + i // 10, p + rnd.choice((-5.0, 0.0, 5.0))
        w.add(ts, p)
        full.append((ts, p))
        if i % 500 == 0:
            for since in (ts - ADVERSE_WINDOW_S, ts - 100, ts):
                want = [x for t, x in full if t >= since]
                got = [x for _, x in w.extremes(since)]
                assert (max(got), min(got)) == (max(want), min(want))
    assert w.extremes(ts + 1) == []
    assert len(w) < 2_000


async def test_reentry_setting_is_not_read_on_every_transaction(session_factory, sql):
    _, engines = _engines(session_factory)
    ai = engines[0]
    ai._set_pending({"side": "LONG", "sl_price": PRICE, "ts": NOW - 90_000, "used": False, "trade_id": 1})
    await ai.on_tick(PRICE + 10, NOW)
    sql.clear()
    for _ in range(50):
        await ai.on_tick(PRICE + 10, NOW)
    assert sql == []


# ---- L20: harga telat ----------------------------------------------------------
@pytest.fixture
def clock(monkeypatch):
    c = {"t": T0}
    monkeypatch.setattr(runner_mod, "_now", lambda: c["t"])
    return c


async def test_late_price_is_checked_but_decisions_wait(session_factory, clock):
    r, *_ = make_runner(session_factory)
    await r.on_price(PRICE, T0)
    waiter = asyncio.create_task(r.wait_price())
    await asyncio.sleep(0)
    clock["t"] = T0 + 40
    await r.on_price(PRICE, T0 + 10)  # transaksi 30 detik lalu
    await asyncio.sleep(0)
    assert not r.synced() and not waiter.done()
    await r.on_price(99_400.0, T0 + 11)
    assert ("tick", 99_400.0, T0 + 11) in r.ai.calls  # SL dan TP tetap diperiksa
    clock["t"] = T0 + 41
    await r.on_price(PRICE, T0 + 40)
    await asyncio.sleep(0)
    assert r.synced() and waiter.done() and waiter.result() is True


async def test_small_delay_does_not_hold_anything(session_factory, clock):
    r, *_ = make_runner(session_factory)
    await r.on_price(PRICE, T0)
    clock["t"] = T0 + 16
    await r.on_price(PRICE, T0 + 1)
    assert r.synced()


async def _late(gap, t, lag, price=PRICE):
    gap.t = t
    await gap.r.on_price(price, t - lag)
    for _ in range(5):
        await asyncio.sleep(0)


@pytest.mark.parametrize("lag,seconds,opened", [(50, 300, False), (70, 10, False), (30, 20, True)])
async def test_answer_held_over_a_minute_is_thrown_away(gap, lag, seconds, opened):
    """Lama tertahannya yang dinilai: telat 50 detik selama 5 menit sama basinya dengan telat 70 detik."""
    await gap.price(PRICE, T0)
    gap.ea.answers.append(long_entry())
    task = asyncio.create_task(gap.r.ai.on_hour_close(T0, PRICE))
    await until(lambda: gap.ea.calls)
    for i in range(lag + 1, lag + seconds + 1, 5):
        await _late(gap, T0 + i, lag)
    assert not task.done()
    await _late(gap, T0 + lag + seconds + 2, 0)
    await asyncio.wait_for(task, 1)
    assert (gap.broker.active_trade() is not None) is opened


async def test_ai_is_not_asked_about_a_late_price(gap):
    """Darurat dari harga lama menunggu harga terkini; SL tetap diperiksa di setiap harga."""
    t = gap.open(sl=99_000.0, tp=103_000.0)
    await gap.price(PRICE, T0)
    await _late(gap, T0 + 40, 40, 99_150.0)
    assert gap.pm.calls == []
    await _late(gap, T0 + 41, 0, 99_150.0)
    assert len(gap.pm.calls) == 1
    await _late(gap, T0 + 90, 40, 98_990.0)
    assert reload(gap.sf, t.id).exit_reason == "SL"
    await gap.r.ai.cancel()


async def test_rest_price_says_nothing_about_the_mexc_clock(gap, monkeypatch):
    """REST memakai jam server. Umurnya yang selalu 0 tidak boleh membuat transaksi berikutnya tampak telat."""
    monkeypatch.setattr(feed_mod.time, "time", lambda: float(gap.t))
    stream = gap.r.stream
    skew = 20

    async def ticker():
        return Ticker(PRICE, PRICE, 0.0, 0.0, gap.t)
    stream._rest = SimpleNamespace(ticker=ticker)
    poll = asyncio.create_task(stream._poll_loop())
    for _ in range(5):
        await asyncio.sleep(0)
    poll.cancel()
    assert gap.r.price == PRICE and gap.r.synced()
    gap.t, stream._resuming = T0 + 30, False
    await stream._deals([(PRICE + 1, T0 + 30 - skew)])
    assert gap.r.synced()


async def test_held_decisions_are_visible_before_a_minute(session_factory, clock):
    r, _, notifier, hub = make_runner(session_factory)
    r.started_at = T0
    await r.on_price(PRICE, T0)
    clock["t"] = T0 + 40
    await r.on_price(PRICE, T0 + 10)
    r.stream.last_tick_ts = T0 + 10
    hub.msgs.clear()
    await r._feed_step(T0 + 40)
    await r._feed_step(T0 + 45)
    assert [d["feed_late"] for ty, d in hub.msgs if ty == "status"] == [True]
    assert notifier.sent == []  # Telegram baru di atas 1 menit


async def test_five_minute_check_does_not_wait_for_a_stopped_feed(session_factory, clock):
    r, *_ = make_runner(session_factory)
    await r.on_price(PRICE, T0)
    clock["t"] = T0 + 40
    await r.on_price(PRICE, T0 + 10)
    clock["t"] = T0 + 300
    assert await asyncio.wait_for(r._five_min_step(T0 + 300), 1) is False


def test_savepoint_does_not_hide_a_change(session_factory, tmp_path):
    from bot.db import init_db, make_engine, make_session_factory
    eng = make_engine(f"sqlite:///{tmp_path}/a.db")  # dua koneksi sungguhan
    init_db(eng, NOW)
    b = PaperBroker("AI", make_session_factory(eng), FEES)
    t = b.open(order(), "FIRST", 24, NOW, price=PRICE)
    with b.session_factory() as s:
        s.get(Trade, t.id).ai_reason = "x"
        s.flush()  # SQLite baru membuka transaksi saat menulis
        with s.begin_nested():
            s.get(Trade, t.id).sl_current = 99_900.0
        assert b.active_trade().sl_current == 99_500.0  # belum tersimpan
        s.commit()
    assert b.active_trade().sl_current == 99_900.0


async def test_five_minute_check_waits_for_late_prices(session_factory, clock):
    r, *_ = make_runner(session_factory)
    await r.on_price(PRICE, T0)
    clock["t"] = T0 + 40
    await r.on_price(PRICE, T0 + 10)
    job = asyncio.create_task(r._five_min_step(T0 + 40))
    await asyncio.sleep(0)
    assert not job.done()
    await r.on_price(PRICE, T0 + 39)
    assert await job is not False


async def _feed(r, now, age, received=True):
    r.stream.last_tick_ts = now - age
    r.stream.ws_tick_at = now if received else 0.0
    await r._feed_step(now)


async def test_late_data_sends_one_message_and_one_recovery(session_factory):
    """Kejadian 2 Jan 07.14: umur harga naik turun di sekitar 60 detik selagi transaksi terus datang."""
    r, _, notifier, _ = make_runner(session_factory)
    r.started_at = T0
    for sec, age in ((0, 55), (5, 61), (10, 58), (15, 62), (20, 70), (60, 16)):
        await _feed(r, T0 + 1000 + sec, age)
    assert len(notifier.sent) == 1
    assert "telat" in notifier.sent[0] and "harga putus" not in notifier.sent[0]
    assert r.health()["feed_late"] is True
    await _feed(r, T0 + 1065, 15)
    assert notifier.sent[1:] == ["Data harga pulih"]
    assert r.health()["feed_late"] is False


async def test_late_data_that_stops_is_reported_as_an_outage(session_factory):
    r, _, notifier, _ = make_runner(session_factory)
    r.started_at = T0
    await _feed(r, T0 + 1000, 65)
    await _feed(r, T0 + 1060, 125, received=False)
    await _feed(r, T0 + 1065, 70)  # mengejar lagi: bukan kabar baru
    await _feed(r, T0 + 1070, 3)
    assert ["telat" in m for m in notifier.sent] == [True, False, False]
    assert notifier.sent[1:] == ["Error: data harga putus lebih dari 1 menit", "Data harga pulih"]


async def test_wrong_server_clock_is_not_a_late_price(session_factory, clock):
    """Jam server 2 menit lebih cepat: semua harga tampak berumur 2 menit, tetapi yang dihitung hanya tambahannya."""
    r, *_ = make_runner(session_factory)
    clock["t"] = T0 + 120
    await r.on_price(PRICE, T0)
    assert r.synced()
    clock["t"] = T0 + 180
    await r.on_price(PRICE, T0 + 30)
    assert not r.synced()
    await r.on_price(PRICE, T0 + 58)
    assert r.synced()


async def test_late_first_price_is_recognised_once_a_fresh_one_came(session_factory, clock):
    r, *_ = make_runner(session_factory)
    clock["t"] = T0 + 40
    await r.on_price(PRICE, T0)  # bot dimulai saat ramai: belum ada pembanding
    await r.on_price(PRICE, T0 + 39)
    clock["t"] = T0 + 80
    await r.on_price(PRICE, T0 + 45)
    assert not r.synced()
