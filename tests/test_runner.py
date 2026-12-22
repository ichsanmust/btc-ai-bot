import asyncio
import math

import pytest

from bot.broker import FeeConfig, PaperBroker
from bot.config import Env
from bot.engine import runner as runner_mod
from bot.engine.ai_runner import AIRunner
from bot.engine.runner import BotRunner, LiveMarketView
from bot.engine.t1_baseline import T1Baseline
from bot.market.feed import closed_only
from bot.market.indicators import atr_simple
from bot.market.types import Candle, Funding, Ticker
from bot.models import OISnapshot, Trade
from bot.position_sizer import SizedOrder
from bot.settings_store import get_state, set_state, save_settings
from tests.conftest import NOW
from tests.test_ai_runner import FakeAgent, FakeMarket, FakePM, RecHub, RecNotifier, until

T0 = NOW + 3600
PRICE = 100_000.0
FEES = FeeConfig(0.02, 0.0, 0.02)
STEP = {"Min1": 60, "Min5": 300, "Min15": 900, "Min60": 3600, "Hour4": 14400, "Day1": 86400}


def order(side="LONG", order_type="MARKET", entry=PRICE, sl=99_500.0, tp=101_000.0):
    return SizedOrder(side, order_type, entry, sl, tp, 0.02, 2, 50_400.0 if side == "LONG" else 149_000.0, 10.0)


def flat(interval, start, end, price=PRICE, vol=1.0):
    step = STEP[interval]
    return [Candle(t, price, price + 10, price - 10, price, vol) for t in range(start, end, step)]


class FakeFeed:
    """MarketFeed stand-in: no network."""

    def __init__(self):
        self.candles: dict[str, list[Candle]] = {k: [] for k in STEP}
        self.fund = Funding(0.0001, T0 + 3600)
        self.tick = Ticker(PRICE, PRICE, 0.0001, 5000.0, T0)
        self.mmr = 0.005
        self.requests: list[tuple[str, int, int]] = []

    async def klines(self, interval, start, end):
        self.requests.append((interval, start, end))
        return [c for c in self.candles[interval] if start <= c.time <= end]

    async def ticker(self):
        return self.tick

    async def funding(self):
        return self.fund

    async def maintenance_margin_rate(self):
        return self.mmr


class RecAI:
    """AIRunner stand-in recording every call."""

    def __init__(self):
        self.calls: list[tuple] = []

    async def on_tick(self, price, now):
        self.calls.append(("tick", price, now))

    async def on_hour_close(self, now, price):
        self.calls.append(("hour", now, price))

    async def on_5m_close(self, c5, now, price):
        self.calls.append(("5m", c5, now, price))

    async def on_15m_close(self, c15, c1h, now, price):
        self.calls.append(("15m", c15, c1h, now, price))

    async def drain(self):
        pass


def make_runner(session_factory, ai=None, ai_broker=None, with_t1l=False):
    env = Env(_env_file=None, liq_buffer_pct=0.2, mmr_fallback=0.004)
    feed, notifier, hub = FakeFeed(), RecNotifier(), RecHub()
    market = LiveMarketView(feed, session_factory)
    ai_broker = ai_broker or PaperBroker("AI", session_factory, FEES)
    t1_broker = PaperBroker("T1", session_factory, FEES)
    t1 = T1Baseline(session_factory, t1_broker, notifier, hub, lambda: market.mmr, env)
    t1l = t1l_broker = None
    if with_t1l:
        t1l_broker = PaperBroker("T1L", session_factory, FEES)
        t1l = T1Baseline(session_factory, t1l_broker, notifier, hub, lambda: market.mmr, env, long_only=True)
    r = BotRunner(env, session_factory, feed, market, ai or RecAI(), t1, ai_broker, t1_broker, notifier, hub,
                  t1l, t1l_broker)
    return r, feed, notifier, hub


def reload(session_factory, trade_id):
    with session_factory() as s:
        return s.get(Trade, trade_id)


def set_last_tick(session_factory, ts):
    with session_factory() as s:
        set_state(s, "last_tick_ts", ts)


async def test_recovery_expires_limit_and_applies_time_stop(session_factory):
    r, feed, notifier, _ = make_runner(session_factory)
    limit = r.ai_broker.open(order(order_type="LIMIT", entry=99_000.0, sl=98_500.0, tp=100_000.0), "FIRST", 24, T0)
    t1 = r.t1_broker.open(order(), "T1", 1, T0)  # 1h max hold
    set_last_tick(session_factory, T0)
    now = T0 + 5 * 3600
    feed.candles["Min1"] = flat("Min1", T0, now)  # never touches 99,000, SL or TP
    await r.recover(now)
    lim, t = reload(session_factory, limit.id), reload(session_factory, t1.id)
    assert lim.status == "EXPIRED" and lim.closed_ts == T0 + 4 * 3600
    assert t.status == "CLOSED" and t.exit_reason == "TIME" and t.closed_ts == T0 + 3600
    assert feed.requests[0][0] == "Min1" and feed.requests[0][1] <= T0
    bot_down = [m for m in notifier.sent if "saat bot mati" in m]
    assert any("kedaluwarsa" in m for m in bot_down) and any("TIME" in m for m in bot_down)
    assert len(bot_down) == 2


async def test_recovery_sl_wins_when_both_touched(session_factory):
    r, feed, notifier, hub = make_runner(session_factory)
    t = r.ai_broker.open(order(), "FIRST", 24, T0)
    set_last_tick(session_factory, T0 + 30)
    feed.candles["Min1"] = flat("Min1", T0, T0 + 300) + [Candle(T0 + 300, PRICE, 101_200, 99_400, PRICE, 1)]
    await r.recover(T0 + 600)
    t = reload(session_factory, t.id)
    assert t.exit_reason == "SL" and t.closed_ts == T0 + 360
    assert any("SL" in m and "saat bot mati" in m for m in notifier.sent)
    assert any(ty == "activity" and "saat bot mati" in d["text"] for ty, d in hub.msgs)


async def test_recovery_t1_fill_during_downtime(session_factory):
    r, feed, _, _ = make_runner(session_factory)
    c4 = [Candle(NOW - (60 - i) * 14400, PRICE, PRICE + 100, PRICE - 100, PRICE, 1) for i in range(60)]
    r.t1.on_4h_close(c4, T0)
    arm = r.t1.armed()
    set_last_tick(session_factory, T0)
    feed.candles["Min1"] = flat("Min1", T0, T0 + 600) + [
        Candle(T0 + 600, PRICE, arm.hi + 20, PRICE - 5, arm.hi + 10, 1)]
    await r.recover(T0 + 900)
    t = r.t1_broker.active_trade()
    assert t is not None and t.status == "OPEN" and t.side == "LONG" and t.fill_price == pytest.approx(
        arm.hi * 1.0002)
    assert r.ai.calls == []  # AI triggers are not replayed


async def test_recovery_skipped_without_last_tick(session_factory):
    r, feed, notifier, _ = make_runner(session_factory)
    await r.recover(T0)
    assert feed.requests == [] and notifier.sent == []


async def test_funding_applied_once_per_settlement(session_factory):
    r, feed, _, _ = make_runner(session_factory)
    long = r.ai_broker.open(order(), "FIRST", 24, T0)
    short = r.t1_broker.open(order("SHORT", sl=100_500.0, tp=99_000.0), "T1", 168, T0)
    r.price = 101_000.0
    await r._funding_step(T0 + 10)  # loads the schedule, nothing due
    assert reload(session_factory, long.id).funding_usdt == 0.0
    await r._funding_step(T0 + 3600)  # due: both accounts pay/receive
    await r._funding_step(T0 + 3660)  # feed still reports the same settlement
    expected = 0.0001 * 0.02 * 101_000.0
    assert reload(session_factory, long.id).funding_usdt == pytest.approx(expected)
    assert reload(session_factory, short.id).funding_usdt == pytest.approx(-expected)
    feed.fund = Funding(0.0002, T0 + 3600 + 8 * 3600)
    await r._funding_step(T0 + 3720)  # picks up the next settlement
    await r._funding_step(T0 + 3600 + 8 * 3600)
    assert reload(session_factory, long.id).funding_usdt == pytest.approx(expected + 0.0002 * 0.02 * 101_000.0)


async def test_feed_down_notifies_once_and_on_recovery(session_factory):
    r, _, notifier, hub = make_runner(session_factory)
    r.started_at = T0
    r.stream.last_tick_ts = T0
    await r._feed_step(T0 + 30)
    assert notifier.sent == []
    await r._feed_step(T0 + 61)
    await r._feed_step(T0 + 120)
    assert len(notifier.sent) == 1 and "[PAPER] Error" in notifier.sent[0]
    r.stream.last_tick_ts = T0 + 125
    await r._feed_step(T0 + 126)
    await r._feed_step(T0 + 130)
    assert len(notifier.sent) == 2 and "Data feed pulih" in notifier.sent[1]
    assert [ty for ty, _ in hub.msgs].count("status") == 2


async def test_live_market_view_uses_closed_candles_and_oi(session_factory, monkeypatch):
    feed = FakeFeed()
    now = T0 + 1800  # half way through an hour
    feed.candles["Min60"] = flat("Min60", now // 3600 * 3600 - 300 * 3600, now)
    for i, c in enumerate(feed.candles["Min60"]):  # varied ranges -> non-trivial ATR
        feed.candles["Min60"][i] = Candle(c.time, c.open, c.high + i % 7, c.low, c.close, 1)
    feed.candles["Hour4"] = flat("Hour4", now // 14400 * 14400 - 300 * 14400, now)
    feed.candles["Day1"] = flat("Day1", now // 86400 * 86400 - 40 * 86400, now)
    with session_factory() as s:
        for ts in (now - 5 * 3600, now - 4 * 3600, now - 3600, now - 300):
            s.add(OISnapshot(ts=ts, hold_vol=float(ts % 1000), price=PRICE))
        s.commit()
    seen = {}
    monkeypatch.setattr(runner_mod, "build_market_context", lambda *a: seen.update(args=a) or {"ok": 1})
    view = LiveMarketView(feed, session_factory)
    assert not math.isfinite(view.atr1h()) or view.atr1h() <= 0
    assert await view.context(now) == {"ok": 1}
    c1h, c4h, c1d, price, at, funding, oi = seen["args"]
    assert len(c1h) >= 250 and len(c4h) >= 250 and len(c1d) >= 20
    assert all(c.time + 3600 <= now for c in c1h) and c1h[-1].time == now // 3600 * 3600 - 3600
    assert all(c.time + 14400 <= now for c in c4h) and all(c.time + 86400 <= now for c in c1d)
    assert price == PRICE and at == now and funding == feed.fund
    assert [t for t, _ in oi] == [now - 4 * 3600, now - 3600, now - 300]
    assert view.atr1h() == pytest.approx(atr_simple(c1h, 14)[-1])


async def test_health_degraded_when_feed_stale(session_factory, monkeypatch):
    r, *_ = make_runner(session_factory)
    monkeypatch.setattr(runner_mod, "_now", lambda: T0)
    r.loops_ok = True
    r.stream.connected = True
    r.stream.last_tick_ts = T0 - 5
    assert r.health() == {"status": "ok", "db": True, "feed_connected": True, "last_tick_age_s": 5,
                          "loops_ok": True}
    r.stream.last_tick_ts = T0 - 90
    h = r.health()
    assert h["status"] == "degraded" and h["last_tick_age_s"] == 90
    r.stream.last_tick_ts = T0 - 5
    r.loops_ok = False
    assert r.health()["status"] == "degraded"


async def test_on_price_publishes_and_throttles(session_factory):
    r, _, _, hub = make_runner(session_factory)
    await r.on_price(PRICE, T0)
    await r.on_price(PRICE + 1, T0)  # same second: no second tick message, but still traded
    await r.on_price(PRICE + 2, T0 + 1)
    assert [d for ty, d in hub.msgs if ty == "tick"] == [{"price": PRICE, "ts": T0},
                                                       {"price": PRICE + 2, "ts": T0 + 1}]
    assert [c[2] for c in r.ai.calls] == [T0, T0, T0 + 1] and r.price == PRICE + 2
    with session_factory() as s:
        assert get_state(s, "last_tick_ts") == T0
    await r.on_price(PRICE, T0 + 10)
    with session_factory() as s:
        assert get_state(s, "last_tick_ts") == T0 + 10


async def test_five_minute_close_gets_closed_candles_only(session_factory):
    r, feed, _, _ = make_runner(session_factory)
    now = T0 + 305
    feed.candles["Min5"] = flat("Min5", T0 - 30 * 300, T0 + 600)  # includes the forming candle
    r.price = PRICE
    await r._five_min_step(now)
    await r._drain_tasks()
    (_, c5, at, price), = [c for c in r.ai.calls if c[0] == "5m"]
    assert c5 and all(c.time + 300 <= now for c in c5) and c5[-1].time == T0
    assert at == now and price == PRICE


async def test_loop_survives_exceptions(session_factory, monkeypatch):
    r, *_ = make_runner(session_factory)
    clock = {"t": T0}
    sleeps = []

    async def fake_sleep(s):
        sleeps.append(s)
        clock["t"] += s
        await asyncio.sleep(0)

    monkeypatch.setattr(runner_mod, "_now", lambda: clock["t"])
    monkeypatch.setattr(runner_mod, "_sleep", fake_sleep)
    calls = []

    async def boom(now):
        calls.append(now)
        if len(calls) < 3:
            raise RuntimeError("boom")

    task = asyncio.create_task(r._every("test", 3600, boom))
    await until(lambda: len(calls) >= 3)
    task.cancel()
    assert calls[:3] == [T0 // 3600 * 3600 + 3605, T0 // 3600 * 3600 + 7205, T0 // 3600 * 3600 + 10805]


async def test_slow_hour_close_does_not_block_ticks(session_factory):
    ai_broker = PaperBroker("AI", session_factory, FEES)
    pm = FakePM()
    env = Env(_env_file=None, liq_buffer_pct=0.2)
    ai = AIRunner(session_factory, ai_broker, FakeAgent(), pm, RecNotifier(), RecHub(), FakeMarket(), env)
    r, *_ = make_runner(session_factory, ai=ai, ai_broker=ai_broker)
    t = ai_broker.open(order(), "FIRST", 24, T0)
    pm.gate = asyncio.Event()  # the Position Manager's LLM call hangs
    r.price = PRICE
    await asyncio.wait_for(r._hour_step(T0 + 5), 1)
    await until(lambda: len(pm.calls) == 1)
    await asyncio.wait_for(r.on_price(99_400.0, T0 + 6), 1)  # SL tick still reaches the Paper Broker
    assert reload(session_factory, t.id).exit_reason == "SL"
    r.drain_timeout = 0.05  # the hung decision is cancelled on shutdown
    await asyncio.wait_for(r.stop(), 2)
    assert not r._tasks


def hour_candles(feed, now):
    feed.candles["Min60"] = [Candle(t, PRICE, PRICE + 100 + (t // 3600) % 5, PRICE - 100, PRICE, 1)
                             for t in range(now // 3600 * 3600 - 40 * 3600, now, 3600)]
    return closed_only(feed.candles["Min60"], 3600, now)


async def test_start_warms_atr_before_loops(session_factory, monkeypatch):
    r, feed, *_ = make_runner(session_factory)
    now = T0 + 1800
    closed = hour_candles(feed, now)
    monkeypatch.setattr(runner_mod, "_now", lambda: now)

    async def no_stream():
        await asyncio.Event().wait()

    r.stream.run = no_stream
    await r.start()
    try:
        assert r.market.atr1h() == pytest.approx(atr_simple(closed, 14)[-1])
        assert r.market.mmr == feed.mmr and r.loops_ok
    finally:
        await r.stop()


async def test_hour_step_refreshes_atr_before_hour_close(session_factory):
    r, feed, *_ = make_runner(session_factory)
    seen = []

    async def on_hour_close(now, price):
        seen.append(r.market.atr1h())

    r.ai.on_hour_close = on_hour_close
    r.price = PRICE
    now = T0 // 3600 * 3600 + 5
    closed = hour_candles(feed, now)
    await r._hour_step(now)
    await r._drain_tasks()
    assert seen == [pytest.approx(atr_simple(closed, 14)[-1])]

    async def broken(*a):
        raise RuntimeError("MEXC down")

    feed.klines = broken
    await r._hour_step(now + 3600)
    await r._drain_tasks()
    assert len(seen) == 2  # the decision still runs, with the previous ATR


async def test_recovery_skips_candles_before_fill(session_factory):
    r, feed, notifier, _ = make_runner(session_factory)
    t = r.ai_broker.open(order(), "FIRST", 24, T0 + 182)  # filled after the stale last tick
    set_last_tick(session_factory, T0 + 175)
    feed.candles["Min1"] = [Candle(T0 + 120, PRICE, 101_500, 99_000, PRICE, 1)] + flat("Min1", T0 + 180, T0 + 600)
    await r.recover(T0 + 600)
    t = reload(session_factory, t.id)
    assert t.status == "OPEN" and t.trail_best is None and notifier.sent == []


async def test_tick_reaches_brokers_when_state_write_fails(session_factory, monkeypatch):
    r, *_ = make_runner(session_factory)
    t1 = r.t1_broker.open(order(), "T1", 168, T0)

    def fail(*a):
        raise RuntimeError("db gone")

    monkeypatch.setattr(runner_mod, "set_state", fail)
    await r.on_price(99_400.0, T0 + 20)
    assert r.ai.calls == [("tick", 99_400.0, T0 + 20)]
    assert reload(session_factory, t1.id).exit_reason == "SL"


async def test_t1_long_account_runs_beside_t1(session_factory):
    r, feed, _, _ = make_runner(session_factory, with_t1l=True)
    c4 = [Candle(NOW - (60 - i) * 14400, PRICE, PRICE + 100, PRICE - 100, PRICE, 1) for i in range(60)]
    feed.candles["Hour4"] = c4
    await r._four_hour_step(T0)
    assert r.t1.armed() == r.t1l.armed() is not None
    lo = r.t1.armed().lo
    await r.on_price(lo - 10, T0 + 1)  # tembus bawah: T1 short, T1-LONG diam
    assert r.t1_broker.active_trade().side == "SHORT"
    assert r.t1l_broker.active_trade() is None and r.t1l.armed() is not None


async def test_quarter_step_calls_ai_with_closed_candles(session_factory):
    r, feed, _, _ = make_runner(session_factory)
    with session_factory() as s:
        save_settings(s, {"breakout_enabled": True})
    b = T0 // 900 * 900
    now = b + 8
    feed.candles["Min15"] = flat("Min15", b - 150 * 900, b + 1800)  # termasuk candle yang masih berjalan
    feed.candles["Min60"] = flat("Min60", b // 3600 * 3600 - 40 * 3600, b + 7200)
    await r._quarter_step(now)  # harga belum ada: dilewati
    assert feed.requests == []
    r.price = PRICE
    await r._quarter_step(now)
    await r._drain_tasks()
    (_, c15, c1h, at, price), = [c for c in r.ai.calls if c[0] == "15m"]
    assert len(c15) >= 100 and c15[-1].time == b - 900
    assert len(c1h) >= 16 and all(c.time + 3600 <= now for c in c1h)
    assert (at, price) == (now, PRICE)


async def test_quarter_step_disabled_fetches_nothing(session_factory):
    r, feed, _, _ = make_runner(session_factory)
    r.price = PRICE
    await r._quarter_step(T0)
    assert feed.requests == [] and r.ai.calls == []


async def test_quarter_loop_scheduled_after_hour_loop(session_factory, monkeypatch):
    r, *_ = make_runner(session_factory)
    specs = {}

    async def every(name, step, fn, delay=5):
        specs[name] = (step, fn, delay)

    async def no_stream():
        return None

    monkeypatch.setattr(r, "_every", every)
    monkeypatch.setattr(r.stream, "run", no_stream)
    await r.start()
    await asyncio.sleep(0)
    await r.stop()
    assert specs["15m"] == (900, r._quarter_step, 8) and specs["15m"][2] > specs["1h"][2]


async def test_quarter_step_feed_error_keeps_loop_alive(session_factory, monkeypatch):
    r, feed, _, _ = make_runner(session_factory)
    with session_factory() as s:
        save_settings(s, {"breakout_enabled": True})
    r.price = PRICE
    clock, calls = {"t": T0}, []

    async def fake_sleep(s):
        clock["t"] += s
        await asyncio.sleep(0)

    async def broken(interval, start, end):
        calls.append(interval)
        raise RuntimeError("MEXC down")

    monkeypatch.setattr(runner_mod, "_now", lambda: clock["t"])
    monkeypatch.setattr(runner_mod, "_sleep", fake_sleep)
    monkeypatch.setattr(feed, "klines", broken)
    task = asyncio.create_task(r._every("15m", 900, r._quarter_step, 8))
    await until(lambda: len(calls) >= 2)
    task.cancel()
    assert r.ai.calls == []
