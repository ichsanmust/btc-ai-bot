"""Market Context: snapshot ringkas multi-timeframe untuk prompt Entry Agent / Position Manager.
Level pasar memakai hari UTC (bukan WIB)."""
import math
from datetime import datetime, timezone

from bot.market.indicators import adx, atr_simple, dss, ema, rsi
from bot.market.trend import trend_filter
from bot.market.types import Candle, Funding

H = 3600
DAY = 86400
SESSIONS = {"asia": (0, 8), "london": (8, 16), "ny": (13, 21)}  # jam UTC [mulai, akhir)
ROUND_STEP = 1000.0
PLAN_15M = 48  # candle 15m tambahan untuk AI Perencana
RANGE_15M = 96  # rentang 24 jam
RANGE_EDGE_PCT = 25  # bagian terbawah dan teratas rentang yang disebut ujung
VOLUME_AVG_BARS = 672  # candle 15m untuk rata-rata volume 7 hari
DSS_PERIOD, DSS_SMOOTH = 13, 8  # DSS Bressert, hanya info untuk AI Perencana
N_EMA = 800  # candle 1h dan 4h yang diambil: dengan 260, EMA200 masih meleset sampai 3,7%


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _r(v: float | None, nd: int) -> float | None:
    return None if v is None else round(v, nd)


def _rows(candles: list[Candle], n: int) -> list[list]:
    return [[_iso(c.time), _r(c.open, 1), _r(c.high, 1), _r(c.low, 1), _r(c.close, 1), _r(c.volume, 2)]
            for c in candles[-n:]]


def _last(series: list[float | None]) -> float | None:
    return _r(series[-1], 2) if series else None


def _range(candles: list[Candle]) -> dict | None:
    if not candles:
        return None
    return {"high": _r(max(c.high for c in candles), 1), "low": _r(min(c.low for c in candles), 1)}


def _oi_change_pct(oi: list[tuple[int, float]], now: int, window: int) -> float | None:
    if not oi:
        return None
    latest = oi[-1][1]
    past = [v for t, v in oi if t <= now - window]
    if not past or past[-1] == 0:
        return None
    return round((latest - past[-1]) / past[-1] * 100.0, 2)


def build_market_context(c1h: list[Candle], c4h: list[Candle], c1d: list[Candle], price: float, now: int,
                         funding: Funding, oi: list[tuple[int, float]]) -> dict:
    oi = sorted(oi)
    closes_1h = [c.close for c in c1h]
    closes_4h = [c.close for c in c4h]
    ind = {
        "ema20_1h": _last(ema(closes_1h, 20)), "ema50_1h": _last(ema(closes_1h, 50)),
        "ema200_1h": _last(ema(closes_1h, 200)),
        "ema20_4h": _last(ema(closes_4h, 20)), "ema50_4h": _last(ema(closes_4h, 50)),
        "ema200_4h": _last(ema(closes_4h, 200)),
        "atr14_1h": _last(atr_simple(c1h, 14)), "atr14_4h": _last(atr_simple(c4h, 14)),
        "rsi14_1h": _last(rsi(closes_1h, 14)), "adx14_1h": _last(adx(c1h, 14)),
    }

    today = now // DAY * DAY
    prev_day = next((c for c in c1d if c.time == today - DAY), None)
    today_1h = [c for c in c1h if c.time >= today]
    week_start = today - ((today // DAY + 3) % 7) * DAY  # 1970-01-01 = Kamis; Senin = 0
    week_open = next((c.open for c in c1h if c.time == week_start), None)  # candle harian Senin baru tutup Selasa
    if week_open is None:
        week_open = next((c.open for c in c1d if c.time == week_start), None)
    if week_open is None and c1h and c1h[-1].time == week_start - H:  # jam pertama minggu ini belum tutup
        week_open = c1h[-1].close
    sessions = {
        name: _range([c for c in today_1h if a * H <= c.time - today < b * H])
        for name, (a, b) in SESSIONS.items()
    }
    a, b = SESSIONS["ny"]
    sessions["ny_yesterday"] = _range([c for c in c1h if a * H <= c.time - (today - DAY) < b * H])
    levels = {
        "prev_day_high": _r(prev_day.high, 1) if prev_day else None,
        "prev_day_low": _r(prev_day.low, 1) if prev_day else None,
        "today_high": _r(max(c.high for c in today_1h), 1) if today_1h else None,
        "today_low": _r(min(c.low for c in today_1h), 1) if today_1h else None,
        "sessions": sessions,
        "week_open": _r(week_open, 1),
        "round_above": (math.floor(price / ROUND_STEP) + 1) * ROUND_STEP,
        "round_below": (math.ceil(price / ROUND_STEP) - 1) * ROUND_STEP,
    }
    return {
        "price": _r(price, 1),
        "time_utc": _iso(now),
        "candles_1h": _rows(c1h, 48),
        "candles_4h": _rows(c4h, 30),
        "candles_1d": _rows(c1d, 14),
        "indicators": ind,
        "trend_filter": trend_filter(price, ind["ema20_4h"], ind["ema50_4h"], c1d),
        "levels": levels,
        "funding": {"rate": funding.rate, "next_settle_utc": _iso(funding.next_settle_ts)},
        "open_interest": {"change_1h_pct": _oi_change_pct(oi, now, H),
                          "change_4h_pct": _oi_change_pct(oi, now, 4 * H)},
    }


def rel_volume(c15: list[Candle], n: int) -> float | None:
    """Volume of the last `n` 15m candles against the average of seven days, as a multiple. None when those days are
    not complete."""
    bars = c15[-VOLUME_AVG_BARS:]
    if len(bars) < VOLUME_AVG_BARS or any(b.time - a.time != 900 for a, b in zip(bars, bars[1:])):
        return None
    total = sum(c.volume for c in bars)
    return sum(c.volume for c in bars[-n:]) / n / (total / len(bars)) if total > 0 else None


def range_24h(c15: list[Candle], price: float, ts: int) -> dict | None:
    """Where `price` was in the 24 hours of 15m candles closed at `ts`: 0 at the low, 100 at the high, outside when the
    range is broken. None when those candles are not complete."""
    end = ts // 900 * 900
    bars = [c for c in c15 if end - RANGE_15M * 900 <= c.time < end]
    if len(bars) != RANGE_15M:
        return None
    hi, lo = max(c.high for c in bars), min(c.low for c in bars)
    if hi <= lo:
        return None
    edge = (hi - lo) * RANGE_EDGE_PCT / 100
    return {"high": _r(hi, 1), "low": _r(lo, 1), "position_pct": round(100 * (price - lo) / (hi - lo)),
            "edge_low": _r(lo + edge, 1), "edge_high": _r(hi - edge, 1)}


def _dss(candles: list[Candle]) -> dict | None:
    if len(candles) < 2 * (DSS_PERIOD + DSS_SMOOTH):
        return None
    before, last = dss(candles, DSS_PERIOD, DSS_SMOOTH)[-2:]
    return {"value": round(last), "direction": "up" if last > before else "down" if last < before else "flat"}


def flow_summary(c15: list[Candle], c1h: list[Candle], c4h: list[Candle], delta: dict | None) -> dict:
    """Volume, delta, and DSS in a few numbers for AI Perencana; what cannot be computed is None."""
    return {"volume_vs_7d": {"1h": _r(rel_volume(c15, 4), 2), "4h": _r(rel_volume(c15, 16), 2)},
            "delta_pct": delta, "dss": {"1h": _dss(c1h), "4h": _dss(c4h)}}


def with_15m(context: dict, c15: list[Candle]) -> dict:
    """Market Context of the AI Perencana account: the same snapshot plus closed 15m candles."""
    return context | {"candles_15m": _rows(c15, PLAN_15M)}
