from datetime import datetime, timezone

from bot.market.context import build_market_context
from bot.market.types import Candle, Funding

H = 3600
D = 86400


def ts(y, m, d, h=0):
    return int(datetime(y, m, d, h, tzinfo=timezone.utc).timestamp())


def series(start, step, n, base=100_000.0):
    out = []
    for i in range(n):
        p = base + i * 10 + (i % 5) * 3
        out.append(Candle(start + i * step, p, p + 50, p - 50, p + 5, 10.0 + i))
    return out


NOW = ts(2026, 12, 16, 10) + 120  # Wednesday 10:02 UTC
FUND = Funding(rate=0.0001, next_settle_ts=ts(2026, 12, 16, 16))


def build(oi=None, c1h=None, c1d=None, price=101_250.0):
    h_end = ts(2026, 12, 16, 10)
    c1h = c1h if c1h is not None else series(h_end - 239 * H, H, 240)
    c4h = series(ts(2026, 12, 16, 8) - 249 * 4 * H, 4 * H, 250)
    d_end = ts(2026, 12, 16)
    c1d = c1d if c1d is not None else series(d_end - 29 * D, D, 30)
    return build_market_context(c1h, c4h, c1d, price, NOW, FUND, oi or [])


def test_context_keys_and_lengths():
    ctx = build()
    assert ctx["price"] == 101_250.0
    assert ctx["time_utc"] == "2026-12-16T10:02:00Z"
    assert len(ctx["candles_1h"]) == 48
    assert len(ctx["candles_4h"]) == 30
    assert len(ctx["candles_1d"]) == 14
    first = ctx["candles_1h"][0]
    assert len(first) == 6 and first[0].endswith("Z")
    assert set(ctx["indicators"]) == {
        "ema20_1h", "ema50_1h", "ema200_1h", "ema20_4h", "ema50_4h", "ema200_4h",
        "atr14_1h", "atr14_4h", "rsi14_1h", "adx14_1h",
    }
    assert all(v is not None for v in ctx["indicators"].values())
    assert ctx["funding"] == {"rate": 0.0001, "next_settle_utc": "2026-12-16T16:00:00Z"}
    assert set(ctx["levels"]) == {
        "prev_day_high", "prev_day_low", "today_high", "today_low",
        "sessions", "week_open", "round_above", "round_below",
    }
    assert set(ctx["open_interest"]) == {"change_1h_pct", "change_4h_pct"}


def test_levels_prev_day_and_sessions():
    d15, d16 = ts(2026, 12, 15), ts(2026, 12, 16)
    c1h = []
    for t in range(d15, d16 + 11 * H, H):  # through 10:00 on the 16th
        hr = (t - d16) // H
        c1h.append(Candle(t, 100, 100 + (hr % 24) + (1000 if t < d16 else 0), 90, 100, 1))
    c1d = [Candle(d15, 100, 105_000, 98_000, 100, 1), Candle(d16, 100, 106_000, 97_000, 100, 1)]
    ctx = build(c1h=c1h, c1d=c1d)
    lv = ctx["levels"]
    assert lv["prev_day_high"] == 105_000.0 and lv["prev_day_low"] == 98_000.0
    assert lv["today_high"] == 100 + 10 and lv["today_low"] == 90.0  # only 16th candles, max hour 10
    assert lv["sessions"]["asia"] == {"high": 100 + 7, "low": 90.0}
    assert lv["sessions"]["london"] == {"high": 100 + 10, "low": 90.0}  # 08:00-10:00 so far
    assert lv["sessions"]["ny"] is None  # 13:00 UTC not reached yet


def test_round_numbers():
    ctx = build(price=101_250.0)
    assert ctx["levels"]["round_above"] == 102_000.0
    assert ctx["levels"]["round_below"] == 101_000.0
    ctx = build(price=101_000.0)
    assert ctx["levels"]["round_above"] == 102_000.0
    assert ctx["levels"]["round_below"] == 100_000.0


def test_oi_change_none_when_missing():
    ctx = build(oi=[])
    assert ctx["open_interest"] == {"change_1h_pct": None, "change_4h_pct": None}
    ctx = build(oi=[(NOW - 600, 1000.0), (NOW - 60, 1010.0)])  # not enough history
    assert ctx["open_interest"] == {"change_1h_pct": None, "change_4h_pct": None}


def test_oi_change_computed():
    oi = [(NOW - 4 * H - 30, 800.0), (NOW - H - 30, 900.0), (NOW - 60, 990.0)]
    ctx = build(oi=oi)
    assert ctx["open_interest"] == {"change_1h_pct": 10.0, "change_4h_pct": 23.75}


def test_week_open_is_monday_utc():
    ctx = build()
    d = ts(2026, 12, 14)  # Monday
    c1h = series(ts(2026, 12, 16, 10) - 239 * H, H, 240)
    expected = next(c.open for c in c1h if c.time == d)
    assert ctx["levels"]["week_open"] == round(expected, 1)


def test_context_has_trend_filter():
    tf = build()["trend_filter"]
    assert set(tf) == {"trend_4h", "trend_1d", "allowed"}
    assert tf["trend_4h"] in ("UP", "DOWN", "FLAT")
    assert tf["allowed"] in ("LONG", "SHORT", None)


def test_week_open_all_through_monday():
    mon = ts(2026, 12, 14)
    c1d = series(mon - 20 * D, D, 20)  # candle harian Senin belum tutup
    c1h = series(mon - 200 * H, H, 203)
    lv = build_market_context(c1h, series(mon - 249 * 4 * H, 4 * H, 249), c1d, 100_000.0, mon + 3 * H + 5, FUND, [])["levels"]
    assert lv["week_open"] == round(next(c.open for c in c1h if c.time == mon), 1)
    lv = build_market_context(c1h[:-3], series(mon - 249 * 4 * H, 4 * H, 249), c1d, 100_000.0, mon + 5, FUND, [])["levels"]
    assert lv["week_open"] == round(c1h[-4].close, 1)  # belum ada candle 1 jam minggu ini


def test_yesterdays_ny_session_is_always_there():
    d16 = ts(2026, 12, 16)
    c1h = [Candle(t, 100, 100 + (t // H) % 24, 90 - (t // H) % 24, 100, 1) for t in range(d16 - 48 * H, d16, H)]
    lv = build_market_context(c1h, series(d16 - 249 * 4 * H, 4 * H, 249), series(d16 - 20 * D, D, 20), 100.0, d16 + 5,
                              FUND, [])["levels"]
    assert lv["sessions"] == {"asia": None, "london": None, "ny": None, "ny_yesterday": {"high": 120.0, "low": 70.0}}


def test_plan_context_only_adds_15m_candles():
    from bot.market.context import with_15m
    ctx = build()
    plan = with_15m(ctx, series(NOW // 900 * 900 - 60 * 900, 900, 60))
    assert "candles_15m" not in ctx and {k: v for k, v in plan.items() if k != "candles_15m"} == ctx
    assert len(plan["candles_15m"]) == 48 and plan["candles_15m"][-1][0] == "2026-12-16T09:45:00Z"


# ---- letak harga di rentang 24 jam -------------------------------------------------------------
def c15_range(end, n=96, low=100.0, high=200.0):
    """n closed 15m candles up to `end`, with the low and the high somewhere inside."""
    out = [Candle(end - (n - i) * 900, 150, 151, 149, 150, 1) for i in range(n)]
    out[-50] = Candle(out[-50].time, 150, high, 149, 150, 1)
    out[-3] = Candle(out[-3].time, 150, 151, low, 150, 1)
    return out


def test_range_24h_tells_where_the_price_is():
    from bot.market.context import range_24h
    end = NOW // 900 * 900
    c = c15_range(end)
    assert range_24h(c, 125.0, end + 8) == {"high": 200.0, "low": 100.0, "position_pct": 25, "edge_low": 125.0,
                                            "edge_high": 175.0}
    assert range_24h(c, 90.0, end + 8)["position_pct"] == -10 and range_24h(c, 215.0, end + 8)["position_pct"] == 115
    old = [Candle(end - 200 * 900 + i * 900, 150, 999, 1, 150, 1) for i in range(104)]  # lebih tua dari 24 jam
    assert range_24h(old + c, 125.0, end + 8)["high"] == 200.0


def test_range_24h_never_looks_ahead():
    from bot.market.context import range_24h
    end = NOW // 900 * 900
    c = c15_range(end) + [Candle(end + i * 900, 150, 900, 10, 150, 1) for i in range(5)]
    assert range_24h(c, 125.0, end + 899) == range_24h(c15_range(end), 125.0, end)


def test_range_24h_unknown_without_24_full_hours():
    from bot.market.context import range_24h
    end = NOW // 900 * 900
    c = c15_range(end)
    assert range_24h(c[1:], 125.0, end + 8) is None
    assert range_24h(c15_range(end, 97)[:40] + c15_range(end, 97)[41:], 125.0, end + 8) is None  # bolong
    assert range_24h(c, 125.0, end + 900) is None  # candle terbaru belum ada
    assert range_24h([Candle(x.time, 5, 5, 5, 5, 1) for x in c], 5.0, end) is None and range_24h([], 1.0, end) is None
