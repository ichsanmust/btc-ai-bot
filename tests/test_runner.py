import asyncio
import math

import pytest

from bot.broker import FeeConfig, PaperBroker
from bot.config import Env
from bot.engine import runner as runner_mod
from bot.engine.ai_runner import AIRunner
from bot.engine.runner import BotRunner, LiveMarketView
from bot.engine.t1_baseline import T1Baseline
from bot.market.feed import StaleCandles, closed_only
from bot.market.indicators import atr_simple
from bot.market.types import Candle, Funding, Ticker
from bot.models import OISnapshot, Trade
from bot.position_sizer import SizedOrder
from bot.settings_store import get_state, set_state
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


@pytest.fixture
def no_wait(monkeypatch):
    """Candle yang diminta ulang tidak ditunggu sungguhan."""
    monkeypatch.setattr(runner_mod, "RETRY_S", 0)


class FakeFeed:
    """MarketFeed stand-in: no network."""

    def __init__(self):
        self.candles: dict[str, list[Candle]] = {k: [] for k in STEP}
        self.fund = Funding(0.0001, T0 + 3600)
        self.tick = Ticker(PRICE, PRICE, 0.0001, 5000.0, T0)
        self.mmr = 0.005
        self.requests: list[tuple[str, int, int]] = []
        self.settled: list[Funding] | None = []  # riwayat funding; None = gagal diambil

    async def klines(self, interval, start, end):
        self.requests.append((interval, start, end))
        return [c for c in self.candles[interval] if start <= c.time <= end]

    async def ticker(self):
        return self.tick

    async def funding(self):
        return self.fund

    async def funding_history(self, start, end):
        if self.settled is None:
            raise RuntimeError("riwayat funding gagal")
        return [f for f in self.settled if start < f.next_settle_ts <= end]

    async def maintenance_margin_rate(self):
        return self.mmr


class RecAI:
    """AIRunner stand-in recording every call."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.gaps = 0

    async def on_tick(self, price, now):
        self.calls.append(("tick", price, now))

    async def on_hour_close(self, now, price):
        self.calls.append(("hour", now, price))

    async def on_5m_close(self, c5, now, price):
        self.calls.append(("5m", c5, now, price))

    async def drain(self):
        pass

    async def cancel(self):
        pass

    account = "AI"

    def period_started(self, now):
        self.calls.append(("period", now))

    def publish_position(self):
        self.calls.append(("position",))


def make_runner(session_factory, ai=None, ai_broker=None, with_t1l=False, planner=None, planner_broker=None, follow=None,
                follow_broker=None):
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
                  t1l, t1l_broker, planner=planner, planner_broker=planner_broker, follow=follow, follow_broker=follow_broker)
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
    assert any("kedaluwarsa" in m for m in bot_down) and any("batas waktu habis" in m for m in bot_down)
    assert len(bot_down) == 2


async def test_recovery_sl_wins_when_both_touched(session_factory):
    r, feed, notifier, hub = make_runner(session_factory)
    t = r.ai_broker.open(order(), "FIRST", 24, T0)
    set_last_tick(session_factory, T0 + 30)
    feed.candles["Min1"] = flat("Min1", T0, T0 + 300) + [Candle(T0 + 300, PRICE, 101_200, 99_400, PRICE, 1)]
    await r.recover(T0 + 600)
    t = reload(session_factory, t.id)
    assert t.exit_reason == "SL" and t.closed_ts == T0 + 360
    assert any("kena SL" in m and m.endswith("\nTerjadi saat bot mati") for m in notifier.sent)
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
    assert len(notifier.sent) == 1 and notifier.sent[0] == "Error: data harga putus lebih dari 1 menit"
    r.stream.last_tick_ts = T0 + 125
    await r._feed_step(T0 + 126)
    await r._feed_step(T0 + 130)
    assert len(notifier.sent) == 2 and notifier.sent[1] == "Data harga pulih"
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


async def test_plan_context_fetches_closed_15m_candles(session_factory, monkeypatch):
    now = T0 // 86400 * 86400 + 86400 + 8
    feed = FakeFeed()
    context_feed(feed, now)
    feed.candles["Min15"] = flat("Min15", now - 60 * 900 - 8, now)  # yang terakhir masih berjalan
    ctx = await LiveMarketView(feed, session_factory).plan_context(now)
    assert ctx["price"] == PRICE and len(ctx["candles_15m"]) == 48
    assert ctx["candles_15m"][-1][0].endswith("T23:45:00Z")
    feed.candles["Min15"] = feed.candles["Min15"][:-3]
    fake_clock(monkeypatch)
    with pytest.raises(StaleCandles):  # rencana tidak pernah ditulis dari candle 15m yang basi
        await LiveMarketView(feed, session_factory).plan_context(now)


async def test_plan_context_adds_flow_and_the_ai_account_does_not_get_it(session_factory):
    class Flow:
        async def delta_pct(self, now):
            return {"1h": 1.0, "4h": 2.0, "24h": 3.0}

    now = T0 // 86400 * 86400 + 86400 + 8
    feed = FakeFeed()
    context_feed(feed, now)
    feed.candles["Min15"] = flat("Min15", now - 700 * 900 - 8, now)
    view = LiveMarketView(feed, session_factory, Flow())
    ctx = await view.plan_context(now)
    assert ctx["flow"]["volume_vs_7d"] == {"1h": 1.0, "4h": 1.0} and ctx["flow"]["delta_pct"]["24h"] == 3.0
    assert set(ctx["flow"]["dss"]["1h"]) == {"value", "direction"}
    assert "flow" not in await view.context(now)
    assert (await LiveMarketView(feed, session_factory).plan_context(now))["flow"]["delta_pct"] is None


async def test_range_24h_uses_the_candles_of_the_last_load(session_factory, monkeypatch):
    now = T0 // 86400 * 86400 + 86400 + 8
    feed = FakeFeed()
    context_feed(feed, now)
    view = LiveMarketView(feed, session_factory)
    assert view.range_24h(now, PRICE) is None  # belum ada candle
    feed.candles["Min15"] = [Candle(t, PRICE, PRICE + 1000, PRICE - 1000, PRICE, 1.0) for t in range(now - 8 - 6 * 86400, now, 900)]
    await view.load_range(now)
    assert view.range_24h(now, PRICE - 500)["position_pct"] == 25
    assert view.range_24h(now - 95 * 3600, PRICE)["position_pct"] == 50  # entry tertua yang masih mungkin ditunjukkan
    calls = []

    async def fails(*a):
        calls.append(a)
        raise RuntimeError("MEXC mati")
    monkeypatch.setattr(feed, "klines", fails)
    await view.load_range(now + 900)  # rencana tetap jalan tanpa rentang, tanpa menunggu ulang
    assert len(calls) == 1 and view.range_24h(now + 900, PRICE) is None


async def test_plan_context_does_not_wait_for_an_old_missing_candle(session_factory, monkeypatch):
    """The Position Manager of AIP uses it every 15 minutes: only the candles in its prompt matter."""
    now = T0 // 86400 * 86400 + 86400 + 8
    feed = FakeFeed()
    context_feed(feed, now)
    feed.candles["Min15"] = [c for c in flat("Min15", now - 300 * 900 - 8, now) if c.time != now - 8 - 100 * 900]
    slept = []

    async def sleep(s):
        slept.append(s)
    monkeypatch.setattr(runner_mod, "_sleep", sleep)
    assert len((await LiveMarketView(feed, session_factory).plan_context(now))["candles_15m"]) == 48 and slept == []


async def test_health_degraded_when_feed_stale(session_factory, monkeypatch):
    r, *_ = make_runner(session_factory)
    monkeypatch.setattr(runner_mod, "_now", lambda: T0)
    r.loops_ok = True
    r.stream.connected = True
    r.stream.last_tick_ts = T0 - 5
    assert r.health() == {"status": "ok", "db": True, "feed_connected": True, "last_tick_age_s": 5,
                          "feed_late": False, "loops_ok": True}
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
    r, feed, *_ = make_runner(session_factory, ai=ai, ai_broker=ai_broker)
    hour_candles(feed, T0 + 5)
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
    r.drain_timeout = 0.05  # cek jam yang menunggu harga pertama tidak ditunggu
    await r.start()
    try:
        assert r.market.atr1h() == pytest.approx(atr_simple(closed, 14)[-1])
        assert r.market.mmr == feed.mmr and r.loops_ok
    finally:
        await r.stop()


async def test_hour_step_refreshes_atr_before_hour_close(session_factory, no_wait):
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


def spike_feed(feed, at, close):
    feed.candles["Min15"] = flat("Min15", at - 100 * 900, at + 900)  # termasuk candle yang masih berjalan
    feed.candles["Min15"][-2] = Candle(at - 900, PRICE, max(PRICE, close), min(PRICE, close), close, 1.0)
    feed.candles["Min60"] = [Candle(t, PRICE, PRICE + 200, PRICE - 200, PRICE, 1.0)
                             for t in range(at - 30 * 3600, at, 3600)]


async def test_market_view_remembers_the_spike_for_four_hours(session_factory, no_wait):
    feed = FakeFeed()
    view, at = LiveMarketView(feed, session_factory), T0 // 3600 * 3600
    assert view.spike(at) is None
    spike_feed(feed, at, PRICE + 1500)
    feed.candles["Min15"] = flat("Min15", at - 130 * 900, at - 100 * 900) + feed.candles["Min15"]
    feed.candles["Min60"] = [Candle(t, PRICE, PRICE + 200, PRICE - 200, PRICE, 1.0)
                             for t in range(at - 40 * 3600, at, 3600)]
    await view.load_spike(at + 8)
    assert (view.spike(at + 8).side, view.spike(at + 8).ts) == ("UP", at)
    feed.candles["Min15"] = []  # MEXC gagal: yang terakhir diketahui tetap dipakai sampai waktunya habis
    await view.load_spike(at + 908)
    assert view.spike(at + 4 * 3600 - 1) is not None and view.spike(at + 4 * 3600) is None


async def test_market_view_knows_the_breakout_of_the_last_close_only(session_factory, no_wait):
    feed = FakeFeed()
    view, at = LiveMarketView(feed, session_factory), T0 // 3600 * 3600
    spike_feed(feed, at, PRICE + 250)  # di luar rentang, tetapi bukan lonjakan
    feed.candles["Min15"] = flat("Min15", at - 700 * 900, at - 100 * 900) + feed.candles["Min15"]
    await view.load_spike(at + 8)
    b = view.breakout(at + 8)
    assert (b.followed_side, b.ts) == ("LONG", at) and view.spike(at + 8) is None
    assert view.breakout(at + 900) is None
    feed.candles["Min15"] = []
    await view.load_spike(at + 20)
    assert view.breakout(at + 20) == b  # candle yang sama, sudah diketahui


async def test_an_old_hole_stops_the_breakout_but_not_the_spike(session_factory, caplog):
    feed = FakeFeed()
    view, at = LiveMarketView(feed, session_factory), T0 // 3600 * 3600
    spike_feed(feed, at, PRICE + 1500)
    feed.candles["Min15"] = flat("Min15", at - 700 * 900, at - 400 * 900) + flat("Min15", at - 390 * 900, at - 100 * 900) \
        + feed.candles["Min15"]
    await view.load_spike(at + 8)
    assert view.breakout(at + 8) is None and view.spike(at + 8) is not None


async def test_spike_check_does_not_wait_for_a_hole(session_factory, monkeypatch, caplog):
    slept = []

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr(runner_mod, "_sleep", fake_sleep)
    feed = FakeFeed()
    view, at = LiveMarketView(feed, session_factory), T0 // 3600 * 3600
    spike_feed(feed, at, PRICE + 1500)
    feed.candles["Min15"].pop(40)
    await view.load_spike(at + 8)
    assert slept == [] and view.spike(at + 8) is None and "lonjakan tidak bisa dicek" in caplog.text


async def test_spike_notifies_once_per_side_without_trading(session_factory):
    r, feed, notifier, hub = make_runner(session_factory)
    at = T0 // 3600 * 3600
    spike_feed(feed, at, PRICE + 1500)
    await r._spike_step(at + 10)
    assert len(notifier.sent) == 1 and "naik 3.8× ATR" in notifier.sent[0]
    assert "sekarang 101,500\n" in notifier.sent[0] and "hanya info" in notifier.sent[0]
    r2, feed2, notifier2, _ = make_runner(session_factory)  # setelah restart, jeda tetap diingat
    spike_feed(feed2, at + 900, PRICE + 1500)
    await r2._spike_step(at + 910)
    assert notifier2.sent == []
    spike_feed(feed2, at + 1800, PRICE - 1500)              # arah lain tetap dikirim
    await r2._spike_step(at + 1810)
    assert len(notifier2.sent) == 1 and "turun" in notifier2.sent[0]
    spike_feed(feed2, at + 4 * 3600, PRICE + 1500)
    await r2._spike_step(at + 4 * 3600 + 10)                # jeda 4 jam lewat
    assert len(notifier2.sent) == 2
    with session_factory() as s:
        assert s.query(Trade).count() == 0
    assert r.ai.calls == [] and r2.ai.calls == []


async def test_spike_quiet_market_sends_nothing(session_factory):
    r, feed, notifier, _ = make_runner(session_factory)
    at = T0 // 3600 * 3600
    spike_feed(feed, at, PRICE + 100)
    await r._spike_step(at + 10)
    assert notifier.sent == []


# ---- pencatat proses (halaman Proses) ----------------------------------------------------------
def fake_clock(monkeypatch):
    clock = {"t": T0}

    async def fake_sleep(s):
        clock["t"] += s
        await asyncio.sleep(0)

    monkeypatch.setattr(runner_mod, "_now", lambda: clock["t"])
    monkeypatch.setattr(runner_mod, "_sleep", fake_sleep)


async def test_jobs_recorded(session_factory, monkeypatch):
    r, *_ = make_runner(session_factory)
    fake_clock(monkeypatch)
    results = [None, RuntimeError("boom"), False, None]
    seen = []

    async def step(now):
        seen.append(r.trace.snapshot()["jobs"].get("equity", {}).get("ok"))
        res = results.pop(0) if results else None
        if isinstance(res, Exception):
            raise res
        return res

    task = asyncio.create_task(r._every("equity", 3600, step))
    await until(lambda: len(seen) >= 5)
    task.cancel()
    assert seen[:5] == [None, True, False, False, True]
    texts = [e["text"] for e in r.trace.snapshot()["events"]]
    assert "Catat saldo selesai" in texts and "Catat saldo gagal" in texts


async def test_quiet_jobs_only_log_failures(session_factory):
    r, *_ = make_runner(session_factory)
    r._job_done("feed", True)
    assert r.trace.snapshot()["events"] == [] and r.trace.snapshot()["jobs"]["feed"]["ok"] is True
    r._job_done("feed", False)
    assert r.trace.snapshot()["events"][0]["text"] == "Pantau data harga gagal"


@pytest.mark.parametrize("fails", [True, False])
async def test_hour_job_recorded_when_decision_ends(session_factory, monkeypatch, fails):
    gate = asyncio.Event()

    class SlowAI(RecAI):
        async def on_hour_close(self, now, price):
            self.calls.append("mulai")
            await gate.wait()
            if fails:
                raise RuntimeError("x")

    ai = SlowAI()
    r, feed, *_ = make_runner(session_factory, ai=ai)
    hour_candles(feed, T0 + 3605)
    r.price = PRICE
    clock = {"t": T0}
    sleeps = []

    async def one_round(s):
        sleeps.append(s)
        if len(sleeps) > 1:
            await asyncio.Event().wait()
        clock["t"] += s

    monkeypatch.setattr(runner_mod, "_now", lambda: clock["t"])
    monkeypatch.setattr(runner_mod, "_sleep", one_round)
    loop = asyncio.create_task(r._every("1h", 3600, r._hour_step))
    await until(lambda: ai.calls and len(sleeps) == 2)
    assert "1h" not in r.trace.snapshot()["jobs"]  # AI masih menjawab: belum selesai
    gate.set()
    await until(lambda: "1h" in r.trace.snapshot()["jobs"])
    loop.cancel()
    assert r.trace.snapshot()["jobs"]["1h"]["ok"] is not fails
    assert len(r.trace.snapshot()["events"]) == 1


async def test_hour_job_without_price_is_not_a_success(session_factory):
    r, *_ = make_runner(session_factory)
    assert await r._hour_step(T0) is False and await r._five_min_step(T0) is False


async def test_job_list_matches_steps_and_schedule(session_factory):
    r, *_ = make_runner(session_factory)
    assert [(j.name, j.every, j.delay) for j in runner_mod.JOBS] == [
        ("1h", 3600, 5), ("4h", 14400, 5), ("5m", 300, 5), ("15m", 900, 8), ("spike", 900, 10), ("funding", 60, 1), ("feed", 5, 0),
        ("oi", 300, 5), ("equity", 3600, 10), ("counterfactual", 3600, 60), ("report", 3600, 150)]
    assert all(callable(getattr(r, j.step)) and j.label and j.info for j in runner_mod.JOBS)


async def test_t1_engines_share_the_trace(session_factory):
    r, *_ = make_runner(session_factory, with_t1l=True)
    assert r.t1.trace is r.trace and r.t1l.trace is r.trace


async def test_equity_step_without_price_is_not_success(session_factory):
    r, *_ = make_runner(session_factory)
    r.price = None
    assert await r._equity_step(NOW) is False


# ---- celah harga saat proses tetap hidup ---------------------------------------------------------
def dip(start, end, low):
    """Candle 1m tenang dari start sampai end, dengan satu candle di tengah yang menyentuh `low`."""
    out = flat("Min1", start // 60 * 60, end)
    mid = len(out) // 2
    out[mid] = Candle(out[mid].time, PRICE, PRICE + 10, low, PRICE, 1.0)
    return out


async def wait_synced(r):
    await until(lambda: r._gap_task is None)


def clock_at(monkeypatch, t):
    monkeypatch.setattr(runner_mod, "_now", lambda: t)


async def test_price_gap_replays_missed_sl(session_factory, monkeypatch):
    clock_at(monkeypatch, T0 + 900)
    r, feed, notifier, hub = make_runner(session_factory)
    t = r.ai_broker.open(order(), "FIRST", 24, T0)
    await r.on_price(PRICE, T0)
    feed.candles["Min1"] = dip(T0, T0 + 900, 99_000.0)
    await r.on_price(PRICE, T0 + 900)  # 15 menit tanpa harga, sekarang sudah kembali di atas SL
    await wait_synced(r)
    t = reload(session_factory, t.id)
    assert t.status == "CLOSED" and t.exit_reason == "SL"
    assert any("kena SL" in m and m.endswith("\nTerjadi saat data harga putus") for m in notifier.sent)
    assert [c for c in r.ai.calls if c[0] == "tick"] == [("tick", PRICE, T0), ("tick", PRICE, T0 + 900)]


async def test_price_gap_covers_the_running_minute(session_factory, monkeypatch):
    clock_at(monkeypatch, T0 // 60 * 60 + 640)
    r, feed, *_ = make_runner(session_factory)
    t = r.ai_broker.open(order(), "FIRST", 24, T0)
    await r.on_price(PRICE, T0)
    back = T0 // 60 * 60 + 640  # 40 detik di dalam menit yang belum tutup
    feed.candles["Min1"] = flat("Min1", T0 // 60 * 60, back)
    feed.candles["Min1"][-1] = Candle(back // 60 * 60, PRICE, PRICE, 99_000.0, PRICE, 1.0)
    await r.on_price(PRICE, back)
    await wait_synced(r)
    t = reload(session_factory, t.id)
    assert t.exit_reason == "SL" and t.closed_ts <= back


async def test_short_silence_is_not_a_gap(session_factory, monkeypatch):
    clock_at(monkeypatch, T0 + 60)
    r, feed, *_ = make_runner(session_factory)
    await r.on_price(PRICE, T0)
    await r.on_price(PRICE, T0 + 60)
    assert r.synced() and feed.requests == []


async def test_gap_recovery_retries_and_holds_prices_meanwhile(session_factory, monkeypatch):
    r, feed, notifier, _ = make_runner(session_factory)
    fake_clock(monkeypatch)
    t = r.ai_broker.open(order(), "FIRST", 24, T0)
    await r.on_price(PRICE, T0)
    good, tries, gate = feed.klines, [], asyncio.Event()

    async def flaky(interval, start, end):
        tries.append(1)
        if len(tries) == 1:
            raise RuntimeError("MEXC down")
        await gate.wait()
        return await good(interval, start, end)

    feed.klines = flaky
    feed.candles["Min1"] = dip(T0, T0 + 900, 99_000.0)
    await r.on_price(PRICE, T0 + 900)
    await until(lambda: len(tries) == 2)
    await r.on_price(PRICE + 5, T0 + 901)  # belum boleh menyentuh broker: urutannya harus celah dulu
    assert [c[2] for c in r.ai.calls] == [T0] and not r.synced() and r.price == PRICE + 5
    with session_factory() as s:
        assert get_state(s, "last_tick_ts") == T0  # restart di tengah pemulihan tetap mencakup celahnya
    gate.set()
    await wait_synced(r)
    assert reload(session_factory, t.id).exit_reason == "SL"
    assert [c[2] for c in r.ai.calls if c[0] == "tick"] == [T0, T0 + 900, T0 + 901]


async def test_gap_candles_not_ready_are_retried(session_factory, monkeypatch):
    r, feed, *_ = make_runner(session_factory)
    fake_clock(monkeypatch)
    t = r.ai_broker.open(order(), "FIRST", 24, T0)
    await r.on_price(PRICE, T0)
    full, good, tries = dip(T0, T0 + 900, 99_000.0), feed.klines, []

    async def late(interval, start, end):
        tries.append(1)
        feed.candles["Min1"] = full[:5] if len(tries) == 1 else full
        return await good(interval, start, end)

    feed.klines = late
    await r.on_price(PRICE, T0 + 900)
    await wait_synced(r)
    assert len(tries) == 2 and reload(session_factory, t.id).exit_reason == "SL"


async def test_gap_recovery_gives_up_loudly_and_still_guards_position(session_factory, monkeypatch):
    r, feed, notifier, _ = make_runner(session_factory)
    fake_clock(monkeypatch)
    t = r.ai_broker.open(order(), "FIRST", 24, T0)
    await r.on_price(PRICE, T0)

    async def down(*a):
        raise RuntimeError("MEXC down")

    feed.klines = down
    await r.on_price(99_400.0, T0 + 900)  # SL tersentuh oleh harga live
    await wait_synced(r)
    assert sum("celah harga" in m for m in notifier.sent) == 1
    assert ("tick", 99_400.0, T0 + 900) in r.ai.calls


async def test_failed_startup_recovery_is_retried(session_factory, monkeypatch):
    r, feed, notifier, _ = make_runner(session_factory)
    now = T0 + 900
    clock = {"t": now}

    async def fake_sleep(s):
        clock["t"] += s
        await asyncio.sleep(0)

    monkeypatch.setattr(runner_mod, "_now", lambda: clock["t"])
    monkeypatch.setattr(runner_mod, "_sleep", fake_sleep)
    monkeypatch.setattr(runner_mod, "JOBS", ())
    t = r.ai_broker.open(order(), "FIRST", 24, T0)
    set_last_tick(session_factory, T0)
    feed.candles["Min1"] = dip(T0, now + 120, 99_000.0)
    good, tries = feed.klines, []

    async def flaky(interval, start, end):
        if interval == "Min1":
            tries.append(1)
            if len(tries) == 1:
                raise RuntimeError("MEXC down")
        return await good(interval, start, end)

    async def no_stream():
        await asyncio.Event().wait()

    feed.klines, r.stream.run = flaky, no_stream
    await r.start()
    try:
        await wait_synced(r)
        assert reload(session_factory, t.id).exit_reason == "SL"
    finally:
        await r.stop()


async def test_timed_steps_wait_while_price_is_stale(session_factory, monkeypatch):
    """Level T1 baru tidak boleh dipasang, dan AI tidak boleh ditanya, sebelum celah harga diperiksa."""
    r, feed, *_ = make_runner(session_factory)
    clock = {"t": T0}
    monkeypatch.setattr(runner_mod, "_now", lambda: clock["t"])
    await r.on_price(PRICE, T0)
    clock["t"] = T0 + 900
    feed.candles["Hour4"] = [Candle(NOW - (60 - i) * 14400, PRICE, PRICE + 100, PRICE - 100, PRICE, 1)
                             for i in range(60)]
    feed.candles["Min1"] = flat("Min1", T0 // 60 * 60, T0 + 900)
    hour_candles(feed, T0 + 900)
    step = asyncio.create_task(r._four_hour_step(T0 + 900))
    hour = asyncio.create_task(r._hour_step(T0 + 900))
    for _ in range(5):
        await asyncio.sleep(0)
    assert r.t1.armed() is None and not step.done() and not hour.done()
    for i in range(5):  # celah diperiksa, lalu tiap langkah menunggu satu harga baru
        await r.on_price(PRICE, T0 + 900 + i)
        await wait_synced(r)
        await asyncio.sleep(0)
    await asyncio.wait_for(asyncio.gather(step, hour, r._drain_tasks()), 2)
    assert r.t1.armed() is not None and any(c[0] == "hour" for c in r.ai.calls)


async def test_clock_skew_does_not_stop_the_bot(session_factory, monkeypatch):
    """Jam server 2 menit lebih cepat dari MEXC: harga tetap dianggap segar dan celah tetap bisa diperiksa."""
    r, feed, *_ = make_runner(session_factory)
    clock_at(monkeypatch, T0 + 120)
    t = r.ai_broker.open(order(), "FIRST", 24, T0)
    await r.on_price(PRICE, T0)
    assert r.synced()
    clock_at(monkeypatch, T0 + 900 + 120)
    feed.candles["Min1"] = dip(T0, T0 + 900, 99_000.0)
    await r.on_price(PRICE, T0 + 900)
    await wait_synced(r)
    assert r.synced() and reload(session_factory, t.id).exit_reason == "SL"


# ---- umur candle ---------------------------------------------------------------------------------
def context_feed(feed, now):
    for iv, n in (("Min60", 260), ("Hour4", 260), ("Day1", 30)):
        step = STEP[iv]
        feed.candles[iv] = flat(iv, now // step * step - n * step, now)


async def test_context_refetches_when_newest_candle_is_missing(session_factory, monkeypatch):
    feed = FakeFeed()
    fake_clock(monkeypatch)
    now = T0 // 14400 * 14400 + 14400 + 5
    context_feed(feed, now)
    full, good, tries = feed.candles["Hour4"], feed.klines, []

    async def late(interval, start, end):
        if interval == "Hour4":
            tries.append(1)
            feed.candles["Hour4"] = full[:-2] if len(tries) == 1 else full  # -1 masih berjalan, -2 terbaru
        return await good(interval, start, end)

    feed.klines = late
    seen = {}
    monkeypatch.setattr(runner_mod, "build_market_context", lambda *a: seen.update(args=a) or {})
    await LiveMarketView(feed, session_factory).context(now)
    assert len(tries) == 2 and seen["args"][1][-1].time == now // 14400 * 14400 - 14400


@pytest.mark.parametrize("interval", ["Min60", "Hour4", "Day1"])
async def test_context_refuses_stale_candles(session_factory, monkeypatch, interval):
    feed = FakeFeed()
    fake_clock(monkeypatch)
    now = T0 // 86400 * 86400 + 86400 + 5
    context_feed(feed, now)
    step = STEP[interval]
    feed.candles[interval] = [c for c in feed.candles[interval] if c.time < now // step * step - step]
    with pytest.raises(StaleCandles):
        await LiveMarketView(feed, session_factory).context(now)


async def test_t1_arm_is_not_built_from_stale_candles(session_factory, monkeypatch):
    r, feed, notifier, _ = make_runner(session_factory)
    fake_clock(monkeypatch)
    now = T0 // 14400 * 14400 + 14400 + 5
    feed.candles["Hour4"] = flat("Hour4", now // 14400 * 14400 - 100 * 14400, now // 14400 * 14400 - 14400)
    with pytest.raises(StaleCandles):
        await r._four_hour_step(now)
    assert r.t1.armed() is None
    assert sum("level T1" in m for m in notifier.sent) == 1


async def test_stop_closes_notifier(session_factory):
    r, _, notifier, _ = make_runner(session_factory)
    await r.stop()
    assert notifier.closed


async def test_funding_missed_while_down_is_charged_with_the_settled_rates(session_factory):
    r, feed, _, _ = make_runner(session_factory)
    t = r.ai_broker.open(order(), "FIRST", 72, T0)
    set_last_tick(session_factory, T0 + 60)
    s1, s2 = T0 + 3600, T0 + 3600 + 8 * 3600
    now = s2 + 600
    feed.settled = [Funding(0.0003, s1), Funding(-0.0001, s2)]
    feed.candles["Min1"] = flat("Min1", T0, now)
    await r.recover(now)
    assert reload(session_factory, t.id).funding_usdt == pytest.approx(0.02 * PRICE * (0.0003 - 0.0001))
    await r.recover(now)  # diulang: tidak dobel
    assert reload(session_factory, t.id).funding_usdt == pytest.approx(0.02 * PRICE * (0.0003 - 0.0001))


async def test_recovery_goes_on_without_the_funding_history(session_factory):
    r, feed, notifier, _ = make_runner(session_factory)
    t = r.ai_broker.open(order(), "FIRST", 72, T0)
    set_last_tick(session_factory, T0 + 60)
    feed.settled = None
    feed.candles["Min1"] = flat("Min1", T0, T0 + 600) + [Candle(T0 + 600, PRICE, PRICE, 99_000, PRICE, 1)]
    await r.recover(T0 + 700)
    assert reload(session_factory, t.id).exit_reason == "SL"
    assert sum("riwayat funding" in m for m in notifier.sent) == 1


async def test_funding_rate_is_refreshed_until_the_settlement(session_factory):
    r, feed, _, _ = make_runner(session_factory)
    t = r.ai_broker.open(order(), "FIRST", 24, T0)
    r.price = PRICE
    await r._funding_step(T0 + 10)
    feed.fund = Funding(0.0004, T0 + 3600)
    await r._funding_step(T0 + 3550)
    feed.fund = Funding(0.0009, T0 + 3600 + 8 * 3600)
    await r._funding_step(T0 + 3601)
    assert reload(session_factory, t.id).funding_usdt == pytest.approx(0.0004 * 0.02 * PRICE)


async def test_failed_funding_refresh_keeps_the_last_rate(session_factory):
    r, feed, _, _ = make_runner(session_factory)
    t = r.ai_broker.open(order(), "FIRST", 24, T0)
    r.price = PRICE
    await r._funding_step(T0 + 10)

    async def down():
        raise RuntimeError("putus")

    feed.funding = down
    await r._funding_step(T0 + 3550)
    with pytest.raises(RuntimeError):
        await r._funding_step(T0 + 3601)
    assert reload(session_factory, t.id).funding_usdt == pytest.approx(0.0001 * 0.02 * PRICE)


async def test_missed_funding_is_asked_even_when_the_next_schedule_is_already_loaded(session_factory):
    r, feed, _, _ = make_runner(session_factory)
    t = r.ai_broker.open(order(), "FIRST", 72, T0)
    set_last_tick(session_factory, T0 + 60)
    settle = T0 + 3600
    r._funding = Funding(0.0002, settle + 8 * 3600)  # dimuat sebelum pemulihan berhasil
    feed.settled = [Funding(0.0003, settle)]
    feed.candles["Min1"] = flat("Min1", T0, settle + 600)
    await r.recover(settle + 600)
    assert reload(session_factory, t.id).funding_usdt == pytest.approx(0.0003 * 0.02 * PRICE)


async def test_funding_settled_after_the_newest_candle_is_still_charged(session_factory):
    r, feed, _, _ = make_runner(session_factory)
    t = r.ai_broker.open(order(), "FIRST", 72, T0)
    settle = (T0 // 3600 + 1) * 3600
    set_last_tick(session_factory, settle - 120)
    feed.settled = [Funding(0.0003, settle)]
    feed.candles["Min1"] = flat("Min1", settle - 120, settle)  # candle yang sedang berjalan belum ada
    await r.recover(settle + 5)
    assert reload(session_factory, t.id).funding_usdt == pytest.approx(0.0003 * 0.02 * PRICE)


async def test_slow_refresh_across_the_settlement_keeps_the_unsettled_rate(session_factory, monkeypatch):
    r, feed, _, _ = make_runner(session_factory)
    t = r.ai_broker.open(order(), "FIRST", 72, T0)
    r.price = PRICE
    await r._funding_step(T0 + 10)
    feed.fund = Funding(0.0009, T0 + 3600 + 8 * 3600)
    monkeypatch.setattr(runner_mod, "_now", lambda: T0 + 3605)
    await r._funding_step(T0 + 3590)
    await r._funding_step(T0 + 3650)
    assert reload(session_factory, t.id).funding_usdt == pytest.approx(0.0001 * 0.02 * PRICE)


async def test_start_loads_the_funding_schedule_first(session_factory, monkeypatch):
    r, feed, _, _ = make_runner(session_factory)
    monkeypatch.setattr(runner_mod, "_now", lambda: T0)
    seen = []

    async def recover(*a, **kw):
        seen.append(r._funding)

    monkeypatch.setattr(r, "recover", recover)
    monkeypatch.setattr(r.stream, "run", lambda: asyncio.sleep(0))
    r.drain_timeout = 0.05
    await r.start()
    await r.stop()
    assert seen == [feed.fund]


@pytest.mark.parametrize("missing,requests", [(700, 1), (100, 2)])
async def test_only_recent_holes_are_asked_again(monkeypatch, missing, requests):
    async def no_sleep(_):
        pass
    monkeypatch.setattr("bot.engine.runner._sleep", no_sleep)
    step = 4 * 3600
    now = NOW // step * step + 5
    calls = []

    class Feed:
        async def klines(self, interval, start, end):
            calls.append(start)
            last = now // step * step
            return [Candle(t, 1, 1, 1, 1, 1) for t in range(last - 799 * step, last, step) if t != last - missing * step]
    await runner_mod.fetch_closed(Feed(), "Hour4", 800, now, 2)
    assert len(calls) == requests


async def test_stop_does_not_spin_on_a_task_that_just_finished(session_factory):
    r, *_ = make_runner(session_factory)

    async def nothing():
        return None

    task = asyncio.create_task(nothing())
    await asyncio.sleep(0)
    assert task.done()
    r._tasks.add(task)
    asyncio.get_running_loop().call_soon(r._tasks.discard, task)  # seperti done callback yang belum sempat jalan
    drain = r._drain_tasks()
    drain.send(None)  # memberi giliran ke event loop, bukan berputar terus
    drain.close()
