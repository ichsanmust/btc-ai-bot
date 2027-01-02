"""Celah harga dengan AIRunner asli: perubahan SL, order, dan level T1 tidak boleh diadu dengan candle dari
sebelum perubahan itu terjadi."""
import asyncio
import time
from functools import partial

import pytest

from bot.broker import PaperBroker
from bot.engine import runner as runner_mod
from bot.engine.ai_runner import AIRunner
from bot.market.types import Candle, Funding
from bot.models import Trade
from bot.settings_store import get_state
from tests.test_ai_runner import FakeAgent, FakeMarket, FakePM, long_entry, manage, until
from tests.test_runner import FEES, PRICE, T0, dip, flat, make_runner, order, reload, wait_synced

M = T0 // 60 * 60


class Rig:
    def __init__(self, sf, monkeypatch):
        self.sf, self.t = sf, T0
        monkeypatch.setattr(runner_mod, "_now", lambda: self.t)

        async def sleep(s):
            self.t += s
            await asyncio.sleep(0)

        monkeypatch.setattr(runner_mod, "_sleep", sleep)
        self.broker, self.ea, self.pm = PaperBroker("AI", sf, FEES), FakeAgent(), FakePM()
        self.r, self.feed, self.notifier, _ = make_runner(sf, ai_broker=self.broker)
        self.r.ai = AIRunner(sf, self.broker, self.ea, self.pm, self.notifier, self.r.hub, FakeMarket(), self.r.env)
        self.r.ai.wait_price, self.r.ai.price_late = partial(self.r.wait_price, "AI"), self.r._late

    def open(self, **kw):
        return self.broker.open(order(**kw), "FIRST", 24, T0 - 600)

    async def price(self, price, t):
        self.t = max(self.t, t)
        await self.r.on_price(price, t)

    async def back(self, price, t, candles):
        """Harga kembali setelah celah."""
        self.feed.candles["Min1"] = candles
        await self.price(price, t)
        await wait_synced(self.r)


@pytest.fixture
def gap(session_factory, monkeypatch):
    return Rig(session_factory, monkeypatch)


def with_low(candles, i, low):
    c = candles[i]
    candles[i] = Candle(c.time, c.open, c.high, low, c.close, 1.0)
    return candles


async def answer_mid_gap(gap, agent, d):
    """Pertanyaan ke AI dikirim sebelum harga putus, jawabannya datang 5 menit kemudian."""
    agent.gate = asyncio.Event()
    task = asyncio.create_task(gap.r.ai.on_hour_close(T0, gap.r.price))
    await until(lambda: agent.calls)
    agent.answers.append(d)
    gap.t = T0 + 300
    agent.gate.set()
    for _ in range(10):
        await asyncio.sleep(0)
    return task


async def test_sl_tightened_by_answer_mid_gap_is_not_hit_by_older_candles(gap):
    t = gap.open(sl=99_300.0, tp=103_000.0)
    await gap.price(100_800.0, T0)
    task = await answer_mid_gap(gap, gap.pm, manage("TIGHTEN_SL", new_stop_loss=100_500.0))
    assert not task.done()
    gap.pm.answers.append(manage("TIGHTEN_SL", new_stop_loss=100_500.0))  # ditanya ulang setelah celah
    await gap.back(100_800.0, T0 + 600, with_low(flat("Min1", M, T0 + 600, 100_800.0), 2, 100_400.0))
    for _ in range(20):
        await asyncio.sleep(0)
    await gap.price(100_800.0, T0 + 601)
    await asyncio.wait_for(task, 1)
    t = reload(gap.sf, t.id)
    assert t.status == "OPEN" and t.sl_current == 100_500.0


async def test_close_answer_mid_gap_does_not_hide_the_sl_hit(gap):
    t = gap.open()
    await gap.price(PRICE, T0)
    task = await answer_mid_gap(gap, gap.pm, manage("CLOSE_NOW"))
    await gap.back(PRICE, T0 + 600, dip(T0, T0 + 600, 99_000.0))
    await asyncio.wait_for(task, 1)
    assert reload(gap.sf, t.id).exit_reason == "SL"
    assert gap.pm.marks[1001] == ("REJECTED", "trade_closed")


@pytest.mark.parametrize("entry", [PRICE, 99_700.0])
async def test_entry_answer_from_before_the_gap_is_dropped(gap, entry):
    await gap.price(PRICE, T0)
    task = await answer_mid_gap(gap, gap.ea, long_entry(entry=entry, sl=entry - 700, tp=entry + 1400))
    await gap.back(PRICE, T0 + 600, flat("Min1", M, T0 + 600))
    await asyncio.wait_for(task, 1)
    assert gap.broker.active_trade() is None and gap.ea.marks[1] == ("REJECTED", "price_gap")


async def test_entry_answer_opens_on_the_next_price(gap):
    await gap.price(PRICE, T0)
    gap.ea.answers.append(long_entry())
    task = asyncio.create_task(gap.r.ai.on_hour_close(T0, PRICE))
    for _ in range(10):
        await asyncio.sleep(0)
    assert gap.broker.active_trade() is None
    await gap.price(PRICE + 5, T0 + 1)
    await asyncio.wait_for(task, 1)
    assert gap.broker.active_trade().filled_ts == T0 + 1


async def test_sl_moved_in_the_gaps_first_minute(gap):
    t = gap.open(sl=99_300.0, tp=103_000.0)
    await gap.price(100_800.0, M + 40)
    gap.broker.set_sl(t.id, 100_300.0, M + 45, "Position Manager")
    await gap.price(100_800.0, M + 50)
    await gap.back(100_800.0, M + 300, with_low(flat("Min1", M, M + 300, 100_800.0), 0, 99_990.0))
    assert reload(gap.sf, t.id).status == "OPEN"


async def test_limit_created_in_the_gaps_first_minute(gap):
    await gap.price(PRICE, M + 40)
    t = gap.broker.open(order(order_type="LIMIT", entry=99_700.0, sl=99_000.0, tp=101_100.0), "FIRST", 24, M + 45)
    await gap.back(PRICE, M + 300, with_low(flat("Min1", M, M + 300), 0, 99_600.0))
    assert reload(gap.sf, t.id).status == "PENDING"


async def test_trailing_waits_for_a_price_after_the_atr_refresh(gap):
    t = gap.open(sl=99_300.0, tp=103_000.0)
    gap.broker.release_tp(t.id, 100_100.0, 101_500.0, T0 - 300)
    await gap.price(101_500.0, T0)
    gate = asyncio.Event()

    async def slow(now):
        await gate.wait()

    gap.r.market.refresh_atr = slow
    step = asyncio.create_task(gap.r._hour_step(T0 + 5))
    await asyncio.sleep(0)
    await gap.price(101_500.0, T0 + 6)
    await step
    gate.set()
    for _ in range(10):
        await asyncio.sleep(0)
    assert gap.broker.active_trade().sl_current == 100_100.0  # harga putus: trailing belum digeser
    await gap.back(101_500.0, T0 + 300, with_low(flat("Min1", M, T0 + 300, 101_500.0), 2, 100_600.0))
    await spin()
    await gap.price(101_500.0, T0 + 301)  # ATR diambil ulang setelah celah, lalu menunggu satu harga lagi
    await until(lambda: gap.pm.calls)
    await spin()
    await gap.price(101_500.0, T0 + 302)  # jawaban Position Manager dijalankan pada harga berikutnya
    await asyncio.wait_for(gap.r._drain_tasks(), 1)
    t = reload(gap.sf, t.id)
    assert t.status == "OPEN" and t.sl_current > 100_100.0


def four_hours(b, high):
    h4 = flat("Hour4", b - 60 * 14400, b)
    h4[-1] = Candle(b - 14400, PRICE, high, PRICE - 10, PRICE + 200, 1.0)
    return h4


async def test_new_t1_level_is_not_hit_by_the_candle_that_made_it(gap):
    b = T0 // 14400 * 14400 + 14400
    await gap.price(PRICE, b - 30)
    gap.t = b + 5
    gap.feed.candles["Hour4"] = four_hours(b, PRICE + 300)
    step = asyncio.create_task(gap.r._four_hour_step(b + 5))
    for _ in range(10):
        await asyncio.sleep(0)
    assert gap.r.t1.armed() is None  # belum ada harga setelah candle 4 jam tutup
    minute = [Candle(b - 60, PRICE, PRICE + 300, PRICE - 5, PRICE + 200, 1.0)] + flat("Min1", b, b + 300, PRICE - 50)
    await gap.back(PRICE - 50, b + 300, minute)
    for _ in range(10):
        await asyncio.sleep(0)  # candle 4 jam diambil dulu, level dipasang pada harga sesudahnya
    await gap.price(PRICE - 50, b + 301)
    await asyncio.wait_for(step, 1)
    assert gap.r.t1.armed() is not None and gap.r.t1_broker.active_trade() is None


async def test_t1_ignores_candles_from_before_its_level(gap):
    b = T0 // 14400 * 14400 + 14400
    gap.r.t1.on_4h_close(four_hours(b, PRICE + 300), b + 5)
    gap.r.t1.replay_candle(Candle(b - 60, PRICE, PRICE + 300, PRICE, PRICE, 1.0))
    assert gap.r.t1_broker.active_trade() is None
    gap.r.t1.replay_candle(Candle(b, PRICE, PRICE + 301, PRICE, PRICE, 1.0))
    assert gap.r.t1_broker.active_trade() is not None


async def test_hanging_rest_does_not_freeze_the_position_for_long(gap, monkeypatch):
    gap.open()
    await gap.price(PRICE, T0)
    monkeypatch.setattr(runner_mod, "FETCH_TIMEOUT_S", 0.001)

    async def hang(*a):
        gap.t += 60
        await asyncio.Event().wait()

    gap.feed.klines = hang
    await gap.price(99_400.0, T0 + 900)
    await asyncio.wait_for(gap.r._gap_task, 2)
    assert gap.t - (T0 + 900) <= runner_mod.GAP_WAIT_S + 60 + runner_mod.RETRY_S
    assert gap.broker.active_trade() is None  # harga live tetap menjaga SL


async def test_funding_due_in_the_gap_is_charged_before_the_exit(gap):
    t = gap.open()
    await gap.price(PRICE, T0)
    gap.r._funding = gap.feed.fund = Funding(0.0001, M + 120)
    await gap.back(PRICE, T0 + 600, with_low(flat("Min1", M, T0 + 600), 5, 99_000.0))
    t = reload(gap.sf, t.id)
    assert t.exit_reason == "SL" and t.funding_usdt == pytest.approx(0.0001 * 0.02 * PRICE)
    with gap.sf() as s:
        assert get_state(s, "funding_settled_ts") == M + 120
    paid = t.funding_usdt
    await gap.r._funding_step(T0 + 601)
    assert reload(gap.sf, t.id).funding_usdt == paid


async def test_exit_message_survives_a_failed_replay(gap):
    gap.open()
    await gap.price(PRICE, T0)
    good, calls = gap.r.t1.replay_candle, []

    def bad(*a):
        calls.append(1)
        if len(calls) == 8:
            raise RuntimeError("db")
        return good(*a)

    gap.r.t1.replay_candle = bad
    await gap.back(PRICE, T0 + 600, dip(T0, T0 + 600, 99_000.0))
    assert sum("kena SL" in m for m in gap.notifier.sent) == 1


async def test_missing_minutes_are_fetched_again_then_reported(gap):
    gap.open()
    await gap.price(PRICE, T0)
    holes = flat("Min1", M, T0 + 600)
    del holes[4]
    await gap.back(PRICE, T0 + 600, holes)
    asked = [q for q in gap.feed.requests if q[0] == "Min1"]
    assert len(asked) == runner_mod.HOLE_TRIES
    assert sum("candle 1 menit" in m for m in gap.notifier.sent) == 1


async def test_stop_during_an_outage_is_quick_and_leaves_no_task(gap, monkeypatch):
    monkeypatch.setattr(runner_mod, "_sleep", asyncio.sleep)
    gap.open()
    await gap.price(PRICE, T0)
    gap.r._spawn(gap.r._four_hour_step(T0 + 100), "4h")
    gap.pm.gate = asyncio.Event()
    gap.r.ai._spawn(gap.r.ai.on_hour_close(T0, PRICE))
    await until(lambda: gap.pm.calls)
    gap.t = T0 + 100
    gap.r.drain_timeout = 0.2
    start = time.monotonic()
    await gap.r.stop()
    await asyncio.sleep(0)
    assert time.monotonic() - start < 1 and not gap.r._tasks and not gap.r.ai._tasks
    with gap.sf() as s:
        assert s.query(Trade).count() == 1


async def spin():
    for _ in range(20):
        await asyncio.sleep(0)


def context_times(gap):
    seen, good = [], gap.r.ai.market.context

    async def context(now):
        seen.append(now)
        return await good(now)

    gap.r.ai.market.context = context
    return seen


def tp_hit(until_ts):
    candles = flat("Min1", M, until_ts)
    c = candles[30]
    candles[30] = Candle(c.time, PRICE, 101_100.0, PRICE, PRICE, 1.0)
    return candles


LONG_GAP = T0 + 3 * 3600


async def test_hour_check_delayed_by_an_outage_uses_the_new_time(gap):
    seen, refreshed = context_times(gap), []
    gap.open()
    await gap.price(PRICE, T0)
    gate = asyncio.Event()

    async def slow(now):
        refreshed.append(now)
        await gate.wait()

    gap.r.market.refresh_atr = slow
    task = asyncio.create_task(gap.r._hour_close(T0 + 5))
    await spin()
    gate.set()
    await spin()
    gap.ea.answers.append(long_entry())
    await gap.back(PRICE, LONG_GAP, tp_hit(LONG_GAP))
    for i in range(1, 4):
        await spin()
        await gap.price(PRICE, LONG_GAP + i)
    await asyncio.wait_for(task, 1)
    assert refreshed[0] == T0 + 5 and refreshed[-1] >= LONG_GAP
    assert seen and min(seen) >= LONG_GAP


async def test_hour_check_queued_behind_an_answer_uses_the_new_time(gap):
    seen = context_times(gap)
    t = gap.open()
    await gap.price(PRICE, T0)
    gap.pm.gate = asyncio.Event()
    first = asyncio.create_task(gap.r.ai._locked(gap.r.ai._manage(t.id, "EMERGENCY_MOVE", PRICE, T0)))
    await until(lambda: gap.pm.calls)
    second = asyncio.create_task(gap.r._hour_close(T0 + 5))
    await spin()
    await gap.price(PRICE, T0 + 6)
    await spin()
    gap.pm.gate.set()
    await spin()
    gap.ea.answers.append(long_entry())
    seen.clear()
    await gap.back(PRICE, LONG_GAP, tp_hit(LONG_GAP))
    for i in range(1, 4):
        await spin()
        await gap.price(PRICE, LONG_GAP + i)
    await asyncio.wait_for(asyncio.gather(first, second), 1)
    assert seen and min(seen) >= LONG_GAP


async def test_position_manager_is_asked_again_after_a_gap(gap):
    t = gap.open()
    await gap.price(PRICE, T0)
    task = await answer_mid_gap(gap, gap.pm, manage("CLOSE_NOW"))
    gap.pm.answers.append(manage("HOLD"))
    await gap.back(PRICE + 400, LONG_GAP, flat("Min1", M, LONG_GAP))
    await spin()
    await gap.price(PRICE + 400, LONG_GAP + 1)
    await asyncio.wait_for(task, 1)
    assert len(gap.pm.calls) == 2 and gap.pm.marks[1001] == ("REJECTED", "price_gap")
    assert reload(gap.sf, t.id).status == "OPEN"


async def test_failed_downloads_do_not_use_up_the_hole_retries(gap):
    gap.open()
    await gap.price(PRICE, T0)
    full = flat("Min1", M, T0 + 600)
    holes = full[:4] + full[5:]
    good, calls = gap.feed.klines, []

    async def klines(interval, start, end):
        calls.append(interval)
        if len(calls) <= 5:
            raise RuntimeError("down")
        gap.feed.candles["Min1"] = holes if len(calls) == 6 else full
        return await good(interval, start, end)

    gap.feed.klines = klines
    await gap.back(PRICE, T0 + 600, full)
    assert not any("candle 1 menit" in m for m in gap.notifier.sent)


# ---- WS putus tetapi harga REST tetap datang: tidak ada celah harga, tetapi sumbu bisa terlewat ----
async def rest_prices(gap, start, end, price=PRICE):
    for t in range(start, end, 5):
        await gap.price(price, t)


async def test_wick_between_rest_prices_is_found(gap):
    t = gap.open()
    await rest_prices(gap, M + 60, M + 100)
    gap.feed.candles["Min1"] = with_low(flat("Min1", M, M + 120), 1, 99_000.0)
    await gap.r.on_blind(M + 60, M + 100)
    await gap.price(PRICE, M + 100)
    await wait_synced(gap.r)
    t = reload(gap.sf, t.id)
    assert t.exit_reason == "SL" and t.closed_ts == M + 100


async def test_failed_check_keeps_live_prices_and_is_tried_again(gap):
    t = gap.open()
    await gap.price(PRICE, M + 60)
    good = gap.feed.klines

    async def bad(*a):
        raise RuntimeError("mexc")

    gap.feed.klines = bad
    await gap.r.on_blind(M + 60, M + 80)
    await gap.price(PRICE, M + 80)
    await wait_synced(gap.r)
    assert gap.r._price_ts == M + 80 and gap.t == M + 80  # tidak menunggu dan tidak menahan harga
    assert reload(gap.sf, t.id).status == "OPEN" and not gap.notifier.sent
    gap.feed.klines = good
    gap.feed.candles["Min1"] = with_low(flat("Min1", M, M + 120), 1, 99_000.0)
    await gap.price(PRICE, M + 81)
    await wait_synced(gap.r)
    assert reload(gap.sf, t.id).status == "OPEN"  # percobaan berikutnya baru 5 detik kemudian
    await gap.price(PRICE, M + 86)
    await wait_synced(gap.r)
    assert reload(gap.sf, t.id).exit_reason == "SL"
    n = len(gap.feed.requests)
    await gap.price(PRICE, M + 95)
    assert len(gap.feed.requests) == n  # selesai, tidak diulang lagi


async def test_missing_newest_minute_is_not_accepted(gap):
    gap.open()
    await gap.price(PRICE, M + 50)
    gap.feed.candles["Min1"] = []
    await gap.r.on_blind(M + 50, M + 55)
    await gap.price(PRICE, M + 55)
    await wait_synced(gap.r)
    assert gap.r._blind_from == M + 45  # 5 detik lebih awal: jam server dan MEXC bisa berbeda
    await gap.price(PRICE, M + 100)
    await wait_synced(gap.r)
    gap.feed.candles["Min1"] = flat("Min1", M, M + 60)  # menit yang baru tutup (M+60) belum ada di jawaban MEXC
    await gap.price(PRICE, M + 121)
    await wait_synced(gap.r)
    assert gap.r._blind_from == M + 45


async def test_wick_from_before_the_sl_moved_does_not_count(gap):
    t = gap.open(sl=99_300.0, tp=103_000.0)
    await gap.price(100_800.0, M + 60)
    gap.broker.set_sl(t.id, 100_300.0, M + 90, "Position Manager")
    gap.feed.candles["Min1"] = with_low(flat("Min1", M, M + 120, 100_800.0), 1, 99_990.0)
    await gap.r.on_blind(M + 60, M + 100)
    await gap.price(100_800.0, M + 100)
    await wait_synced(gap.r)
    assert reload(gap.sf, t.id).status == "OPEN"


async def test_blind_check_does_not_drop_an_entry_in_progress(gap):
    await gap.price(PRICE, T0)
    task = await answer_mid_gap(gap, gap.ea, long_entry())
    gap.t = T0 + 20  # jam kembali ke waktu harganya: harga ini tidak telat
    gap.feed.candles["Min1"] = flat("Min1", M, T0 + 60)
    await gap.r.on_blind(T0, T0 + 20)
    await gap.price(PRICE, T0 + 20)
    await wait_synced(gap.r)
    await asyncio.wait_for(task, 1)
    assert gap.broker.active_trade() is not None


async def test_real_gap_after_a_blind_stretch_covers_both(gap):
    t = gap.open()
    await gap.price(PRICE, M + 60)
    gap.r._blind_from = M + 60
    gap.r._blind_next = M + 105
    await gap.price(PRICE, M + 100)
    gaps = gap.r.ai.gaps
    await gap.back(PRICE, M + 300, with_low(flat("Min1", M, M + 300), 1, 99_000.0))
    assert reload(gap.sf, t.id).exit_reason == "SL" and gap.r.ai.gaps == gaps + 1 and gap.r._blind_from is None


async def test_slow_candles_do_not_hold_live_prices_all_the_time(gap):
    gap.open()
    await gap.price(PRICE, M + 60)
    tries = []

    async def slow(*a):
        tries.append(gap.t)
        gap.t += 10
        raise asyncio.TimeoutError

    gap.feed.klines = slow
    for t in range(M + 65, M + 400, 5):
        await gap.r.on_blind(t - 5, t)
        await gap.price(PRICE, t)
        await wait_synced(gap.r)
    assert [b - a for a, b in zip(tries, tries[1:])][:3] == [15, 25, 40] and len(tries) <= 9
    assert gap.r._blind_from == M + 55
    assert sum("candle" in m for m in gap.notifier.sent) == 0
    for t in range(M + 400, M + 900, 5):
        await gap.price(PRICE, t)
        await wait_synced(gap.r)
    assert sum("candle" in m for m in gap.notifier.sent) == 1  # satu peringatan per gangguan


async def test_restart_does_not_forget_an_unchecked_stretch(gap):
    gap.open()
    await gap.price(PRICE, M + 60)
    gap.feed.candles["Min1"] = []
    for t in range(M + 65, M + 200, 5):
        await gap.r.on_blind(t - 5, t)
        await gap.price(PRICE, t)
        await wait_synced(gap.r)
    with gap.sf() as s:
        assert get_state(s, "last_tick_ts") <= M + 60


async def test_stretch_reported_during_a_check_is_checked_too(gap):
    t = gap.open()
    await gap.price(PRICE, M + 60)
    gate, good = asyncio.Event(), gap.feed.klines

    async def slow(*a):
        got = await good(*a)
        await gate.wait()
        return got

    gap.feed.klines = slow
    gap.feed.candles["Min1"] = flat("Min1", M, M + 120)
    await gap.r.on_blind(M + 60, M + 70)
    await gap.price(PRICE, M + 70)
    await spin()
    await gap.r.on_blind(M + 70, M + 80)
    gap.feed.candles["Min1"] = with_low(flat("Min1", M, M + 120), 1, 99_000.0)
    gate.set()
    await wait_synced(gap.r)
    await gap.price(PRICE, M + 80)
    await wait_synced(gap.r)
    assert reload(gap.sf, t.id).exit_reason == "SL"


async def test_volume_check_waits_for_a_blind_check(gap):
    await gap.price(PRICE, M + 300)
    gate, good, asked = asyncio.Event(), gap.feed.klines, []

    async def slow(*a):
        if a[0] == "Min1":
            await gate.wait()
        return await good(*a)

    async def on_5m_close(c5, now, price):
        asked.append(now)

    gap.feed.klines, gap.r.ai.on_5m_close = slow, on_5m_close
    gap.feed.candles["Min1"] = flat("Min1", M, M + 360)
    await gap.r.on_blind(M + 300, M + 305)
    await gap.price(PRICE, M + 305)
    step = asyncio.create_task(gap.r._five_min_step(M + 305))
    await spin()
    gate.set()
    assert await asyncio.wait_for(step, 1) is not False
    await spin()
    assert len(asked) == 1


async def test_resumed_stream_is_checked_without_waiting_for_the_retry_delay(gap):
    t = gap.open()
    await gap.price(PRICE, M + 60)
    gap.r._blind_from, gap.r._blind_next = M + 60, M + 160
    gap.feed.candles["Min1"] = with_low(flat("Min1", M, M + 120), 1, 99_000.0)
    await gap.r.on_blind(M + 95, M + 100, resumed=True)
    await gap.price(PRICE, M + 100)
    await wait_synced(gap.r)
    assert reload(gap.sf, t.id).exit_reason == "SL"


async def test_volume_check_is_skipped_when_prices_are_dead(gap):
    await gap.price(PRICE, M + 300)
    gap.feed.candles["Min1"] = flat("Min1", M, M + 360)
    await gap.r.on_blind(M + 300, M + 305)
    await gap.price(PRICE, M + 305)
    await wait_synced(gap.r)
    gap.t = M + 600  # harga mati total, tidak ada pemeriksaan yang berjalan
    assert await asyncio.wait_for(gap.r._five_min_step(M + 600), 1) is False
