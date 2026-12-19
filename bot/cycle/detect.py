"""DCL / WCL / 4-year cycle detection on closed daily candles (spec 2026-12-19-menu-cycle §5-6).

Pure functions, no I/O. A DCL appears only once confirmed (daily close crosses above SMA10), and a
confirmed DCL never moves when more data arrives: detect_dcl(daily[:k]) is a prefix of detect_dcl(daily).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from bot.market.types import Candle

DAY = 86400
WEEK = 7 * DAY
DCL_MIN_DAYS = 40      # search for the next low starts this many days after the previous DCL
SMA_LEN = 10
FIRST_DCL_DAYS = 75    # first DCL = lowest low in the first 75 days of data
TRANSLATION_DAY = 30   # top before day 30 = left translation
WCL_MIN_WEEKS = 22
WCL_MAX_WEEKS = 40
DCL_WINDOW = (55, 75)  # days after the last DCL
WCL_WINDOW = (28, 32)  # weeks after the last confirmed WCL
FOUR_YEAR_MONTHS = 48
FOUR_YEAR_SPREAD = 3   # months either side
BULL_MONTHS = 36       # theory: ~3 years from the 4-year low to the cycle top, then ~1 year down
MIN_DAILY = 120        # fewer closed daily candles than this: state not ready

# Known 4-year cycle lows (date UTC, low). 2015 is before Binance data and is shown in the card only.
FOUR_YEAR_LOWS: list[tuple[str, float]] = [
    ("2015-01-14", 152.4),
    ("2018-12-15", 3156.26),
    ("2022-11-21", 15476.0),
]


@dataclass(frozen=True)
class DCL:
    low_ts: int
    low: float
    confirm_ts: int | None
    gap_days: int | None
    failed: bool
    top_ts: int | None          # highest high until the next DCL (closed cycles only)
    translation: str | None     # "kiri" | "kanan" (closed cycles only)


@dataclass(frozen=True)
class WCL:
    low_ts: int
    low: float
    gap_weeks: float | None
    confirmed: bool
    failed: bool = False        # a daily close below the WCL low before the next WCL


def _sma(closes: list[float]) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    run = 0.0
    for i, c in enumerate(closes):
        run += c
        if i >= SMA_LEN:
            run -= closes[i - SMA_LEN]
        if i >= SMA_LEN - 1:
            out[i] = run / SMA_LEN
    return out


def _argmin(lows: list[float], a: int, b: int) -> int:
    """First index of the lowest low in [a, b]."""
    best = a
    for k in range(a + 1, b + 1):
        if lows[k] < lows[best]:
            best = k
    return best


def _argmax(highs: list[float], a: int, b: int) -> int:
    best = a
    for k in range(a + 1, b + 1):
        if highs[k] > highs[best]:
            best = k
    return best


def _cross_up(closes, sma, i) -> bool:
    return (i >= 1 and sma[i] is not None and sma[i - 1] is not None
            and closes[i] > sma[i] and closes[i - 1] <= sma[i - 1])


def _dcl_points(daily: list[Candle]) -> list[tuple[int, int | None]]:
    """(low index, confirm index) per DCL; the first DCL's confirm is the first cross after it."""
    n = len(daily)
    if n < FIRST_DCL_DAYS:
        return []
    lows = [c.low for c in daily]
    closes = [c.close for c in daily]
    sma = _sma(closes)
    first = _argmin(lows, 0, FIRST_DCL_DAYS - 1)
    first_conf = next((i for i in range(first + 1, n) if _cross_up(closes, sma, i)), None)
    if first_conf is None:
        return [(first, None)]
    pts: list[tuple[int, int | None]] = [(first, first_conf)]
    starts = [0]                     # candidate-window start each DCL was found from
    ws = first + DCL_MIN_DAYS        # candidate window for the next DCL starts here
    i = first + 1                    # scan only moves forward; the window may start before i
    while i < n:
        m0, c0 = pts[-1] if pts else (None, None)
        if m0 is not None and c0 < i < m0 + DCL_MIN_DAYS and closes[i] < lows[m0]:
            # a daily close under the last DCL low within 40 days of it: that low was not the cycle
            # low. The DCL moves: drop it and search again from where it was found.
            pts.pop()
            ws = starts.pop()
        if i >= ws:
            m = _argmin(lows, ws, i)     # lowest low since ws, known at day i
            if m < i and _cross_up(closes, sma, i):
                pts.append((m, i))
                starts.append(ws)
                ws = m + DCL_MIN_DAYS
        i += 1
    return pts


def detect_dcl(daily: list[Candle]) -> list[DCL]:
    pts = _dcl_points(daily)
    lows = [c.low for c in daily]
    highs = [c.high for c in daily]
    closes = [c.close for c in daily]
    n = len(daily)
    out = []
    for k, (m, c) in enumerate(pts):
        nxt = pts[k + 1] if k + 1 < len(pts) else None
        # failed: a later daily CLOSE below this DCL's low, from day 40 after the low up to the next
        # confirmation (an earlier close below moves the DCL instead, see _dcl_points). A wick under
        # the low that closes back above (a retest) does not count.
        start = max((c if c is not None else m) + 1, m + DCL_MIN_DAYS)
        stop = nxt[1] if nxt is not None and nxt[1] is not None else n - 1
        failed = any(closes[j] < lows[m] for j in range(start, stop + 1))
        top_ts = translation = None
        if nxt is not None:
            top = _argmax(highs, m, nxt[0])
            top_ts = daily[top].time
            translation = "kiri" if (top_ts - daily[m].time) // DAY < TRANSLATION_DAY else "kanan"
        gap = None if k == 0 else (daily[m].time - daily[pts[k - 1][0]].time) // DAY
        out.append(DCL(daily[m].time, lows[m], daily[c].time if c is not None else None, gap, failed,
                       top_ts, translation))
    return out


def detect_wcl(dcls: list[DCL], last_ts: int, daily: list[Candle] | None = None) -> list[WCL]:
    """WCL = lowest DCL in 22-40 weeks after the previous WCL, fixed at the first later DCL that is
    higher (or once a DCL lies beyond the window), so a confirmed WCL never moves. The first window
    runs 40 weeks from the first DCL. `last_ts` is kept for API symmetry."""
    out = _wcl_points(dcls, last_ts)
    if daily:
        weeks = weekly_closes(daily)
        out = [_with_failed(w, out[k + 1].low_ts if k + 1 < len(out) else None, dcls, weeks)
               for k, w in enumerate(out)]
    return out


def weekly_closes(daily: list[Candle]) -> list[tuple[int, float]]:
    """(time of the week's last day, close) for each complete Monday-Sunday UTC week, as Binance 1w."""
    out = []
    for c in daily:
        if (c.time // DAY + 3) % 7 == 6:   # 1970-01-01 was a Thursday: index 6 = Sunday
            out.append((c.time, c.close))
    return out


def _with_failed(w: WCL, next_low_ts: int | None, dcls: list[DCL], weeks: list[tuple[int, float]]) -> WCL:
    """Failed when a WEEKLY close falls below the WCL low after its DCL confirmed, up to the next WCL
    low. A daily close or a wick below the low that the week closes back above does not count."""
    dcl = next((x for x in dcls if x.low_ts == w.low_ts), None)
    start = dcl.confirm_ts if dcl is not None and dcl.confirm_ts is not None else w.low_ts
    stop = next_low_ts if next_low_ts is not None else weeks[-1][0] if weeks else start
    failed = any(close < w.low for t, close in weeks if start < t <= stop + 6 * DAY)
    return WCL(w.low_ts, w.low, w.gap_weeks, w.confirmed, failed)


def _wcl_points(dcls: list[DCL], last_ts: int) -> list[WCL]:
    out: list[WCL] = []
    if not dcls:
        return out
    def locked(x: DCL) -> bool:
        # a DCL can still move until 40 days after its low (see _dcl_points); only a locked DCL
        # may confirm a WCL, so a confirmed WCL never moves
        return x.low_ts + DCL_MIN_DAYS * DAY <= last_ts

    prev: DCL | None = None
    lo_ts, hi_ts = dcls[0].low_ts, dcls[0].low_ts + WCL_MAX_WEEKS * WEEK
    while True:
        cand = [x for x in dcls if lo_ts <= x.low_ts <= hi_ts]
        if not cand:
            after = [x for x in dcls if x.low_ts > hi_ts]
            if not after:
                return out          # no DCL in the window yet
            cand = after[:1]        # window had no DCL: take the first one after it
        best, confirmed, waiting = None, False, False
        for x in cand:
            if best is not None and x.low > best.low:
                confirmed = locked(x)
                waiting = not confirmed      # a higher DCL that can still move: wait for it
                break
            if best is None or x.low < best.low:
                best = x
        if not confirmed and not waiting:
            # A DCL's low can sit inside the window while its confirmation comes later, so "40 weeks
            # passed" is not enough: the window is closed only once a confirmed DCL lies beyond it.
            later = [x for x in dcls if x.low_ts > best.low_ts]
            confirmed = (any(x.low_ts > hi_ts and locked(x) for x in dcls)
                         or (bool(later) and later[0].low > best.low and locked(later[0])))
        gap = None if prev is None else (best.low_ts - prev.low_ts) / WEEK
        out.append(WCL(best.low_ts, best.low, gap, confirmed))
        if not confirmed:
            return out
        prev = best
        lo_ts, hi_ts = best.low_ts + WCL_MIN_WEEKS * WEEK, best.low_ts + WCL_MAX_WEEKS * WEEK


def _utc(date: str) -> int:
    return int(datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp())


def _add_months(ts: int, months: int) -> int:
    d = datetime.fromtimestamp(ts, timezone.utc)
    y, m = divmod(d.month - 1 + months, 12)
    return int(d.replace(year=d.year + y, month=m + 1).timestamp())  # cycle-low days are <= 28


def _months_between(a: int, b: int) -> int:
    x, y = datetime.fromtimestamp(a, timezone.utc), datetime.fromtimestamp(b, timezone.utc)
    return (y.year - x.year) * 12 + y.month - x.month - (1 if y.day < x.day else 0)


def _window(start: int, end: int, now: int) -> dict:
    return {"start": start, "end": end, "late_days": max(0, (now - end) // DAY)}


def four_year_cycles(daily: list[Candle], lows: list[tuple[int, float]], now: int) -> list[dict]:
    """One entry per 4-year low: the cycle top is the highest daily high from that low up to the next
    4-year low (final) or up to now for the last cycle (can still move). top is None without data."""
    out = []
    for k, (low_ts, low) in enumerate(lows):
        end_ts = lows[k + 1][0] if k + 1 < len(lows) else None
        stop = end_ts if end_ts is not None else now
        span = [c for c in daily if low_ts <= c.time < stop]
        top = max(span, key=lambda c: c.high) if span else None
        out.append({"low_ts": low_ts, "low": low, "end_ts": end_ts, "final": end_ts is not None,
                    "top_ts": top.time if top else None, "top": top.high if top else None})
    return out


def cycle_state(daily: list[Candle], now: int) -> dict:
    four = [{"date": d, "ts": _utc(d), "low": low,
             "in_data": bool(daily) and _utc(d) >= daily[0].time} for d, low in FOUR_YEAR_LOWS]
    f_ts = four[-1]["ts"]
    f_win = _window(_add_months(f_ts, FOUR_YEAR_MONTHS - FOUR_YEAR_SPREAD),
                    _add_months(f_ts, FOUR_YEAR_MONTHS + FOUR_YEAR_SPREAD), now)
    t_win = _window(_add_months(f_ts, BULL_MONTHS - FOUR_YEAR_SPREAD),
                    _add_months(f_ts, BULL_MONTHS + FOUR_YEAR_SPREAD), now)
    month = _months_between(f_ts, now)
    state = {"ready": len(daily) >= MIN_DAILY, "dcl": [], "wcl": [], "four_year": four,
             "cycles": four_year_cycles(daily, [(f["ts"], f["low"]) for f in four], now),
             "windows": {"dcl": None, "wcl": None, "four_year": f_win, "top": t_win},
             "now": {"dcl_day": None, "wcl_week": None, "four_year_month": month,
                     "phase": "bull" if month < BULL_MONTHS else "bear",
                     "failed": None, "translation_so_far": None}}
    if not state["ready"]:
        return state
    dcls = detect_dcl(daily)
    wcls = detect_wcl(dcls, daily[-1].time, daily)
    state["dcl"] = [asdict(x) for x in dcls]
    state["wcl"] = [asdict(x) for x in wcls]
    if dcls:
        last = dcls[-1]
        state["windows"]["dcl"] = _window(last.low_ts + DCL_WINDOW[0] * DAY, last.low_ts + DCL_WINDOW[1] * DAY, now)
        dcl_day = (now - last.low_ts) // DAY
        since = [c for c in daily if c.time >= last.low_ts]
        top = max(since, key=lambda c: c.high)
        top_day = (top.time - last.low_ts) // DAY
        so_far = "kanan" if top_day >= TRANSLATION_DAY else ("kiri" if dcl_day >= TRANSLATION_DAY else None)
        state["now"].update(dcl_day=dcl_day, failed=last.failed, translation_so_far=so_far)
    done = [w for w in wcls if w.confirmed]
    if done:
        w = done[-1]
        state["windows"]["wcl"] = _window(w.low_ts + WCL_WINDOW[0] * WEEK, w.low_ts + WCL_WINDOW[1] * WEEK, now)
        state["now"]["wcl_week"] = (now - w.low_ts) // WEEK
    return state
