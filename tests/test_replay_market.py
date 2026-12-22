import math

from bot.market.indicators import atr_simple
from bot.market.types import Candle
from bot.replay.data import Series
from bot.replay.market import ReplayMarketView

H = 3600
T0 = 1_900_000_000 // 86400 * 86400  # awal hari


def mk(step, n, start=T0):
    return [Candle(
        start + i * step, 100 + i, 102 + i, 98 + i, 101 + i, 1.0) for i in range(n)]


def view(funding=None):
    s = Series(c5m=mk(300, 600), c1h=mk(H, 100), c4h=mk(4 * H, 20), c1d=mk(86400, 5),
               funding=funding if funding is not None else [])
    v = ReplayMarketView(s, 0.004)
    v.price = 150.0
    return v


async def test_context_uses_only_closed_candles():
    v = view()
    ctx = await v.context(T0 + 10 * H + 5)
    last = ctx["candles_1h"][-1]
    assert len(v.closed("1h", T0 + 10 * H + 5, 260)) == 10
    assert v.closed("1h", T0 + 10 * H + 5, 260)[-1].time == T0 + 9 * H
    assert last is not None
    assert ctx["price"] == 150.0


def test_closed_excludes_candle_that_ends_after_now():
    v = view()
    assert v.closed("5m", T0 + 600 - 1, 5)[-1].time == T0 + 0
    assert v.closed("5m", T0 + 600, 5)[-1].time == T0 + 300
    assert len(v.closed("1h", T0 + 30 * H, 3)) == 3
    assert v.closed("1h", T0 + 1, 3) == []


async def test_funding_is_last_settled_rate_and_next_settle():
    f = [(T0, 0.0001), (T0 + 8 * H, 0.0002), (T0 + 16 * H, 0.0003)]
    v = view(f)
    fu = v._funding(T0 + 9 * H)
    assert fu.rate == 0.0002 and fu.next_settle_ts == T0 + 16 * H
    ctx = await v.context(T0 + 9 * H)
    assert ctx["funding"]["rate"] == 0.0002


def test_atr_nan_until_refresh_then_matches_atr_simple():
    v = view()
    assert math.isnan(v.atr1h())
    now = T0 + 50 * H
    v.refresh_atr(now)
    expected = atr_simple(v.closed("1h", now, 30), 14)[-1]
    assert v.atr1h() == expected and expected > 0


async def test_open_interest_fields_are_none():
    ctx = await view().context(T0 + 50 * H)
    assert ctx["open_interest"] == {"change_1h_pct": None, "change_4h_pct": None}


def test_closed_15m_is_aggregated_from_5m():
    v = view()
    now = T0 + 1800
    a, b = v.closed("15m", now, 10)
    assert (a.time, b.time) == (T0, T0 + 900)
    assert (b.open, b.high, b.low, b.close, b.volume) == (103, 107, 101, 106, 3.0)  # candle 5m ke-3..5
    assert [c.time for c in v.closed("15m", now - 1, 10)] == [T0]
    assert len(v.closed("15m", T0 + 100 * H // 2, 3)) == 3


def test_15m_group_with_missing_5m_is_dropped():
    s = Series(c5m=[c for c in mk(300, 9) if c.time != T0 + 1200], c1h=[], c4h=[], c1d=[], funding=[])
    assert [c.time for c in ReplayMarketView(s, 0.004).closed("15m", T0 + 2700, 10)] == [T0, T0 + 1800]
