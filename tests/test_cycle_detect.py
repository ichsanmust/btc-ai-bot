from datetime import datetime, timezone

from bot.cycle.detect import cycle_state, detect_dcl, detect_wcl
from bot.market.types import Candle

D = 86400
T0 = 1_577_836_800  # 2020-01-01 UTC


def series(cycles, troughs, tail=10, peak_gain=20.0):
    """Daily candles: each cycle rises `u` days from its trough then falls `d` days to the next trough."""
    p = [troughs[0]]
    for k, (u, d) in enumerate(cycles):
        lo, nxt = troughs[k], troughs[k + 1]
        hi = lo + peak_gain
        p += [lo + (hi - lo) * (j + 1) / u for j in range(u)]
        p += [hi + (nxt - hi) * (j + 1) / d for j in range(d)]
    last = troughs[len(cycles)]
    p += [last + 0.5 * (j + 1) for j in range(tail)]
    out = []
    for i, c in enumerate(p):
        o = p[i - 1] if i else c
        out.append(Candle(T0 + i * D, o, max(o, c) + 0.2, min(o, c) - 0.2, c, 1.0))
    return out


TROUGHS = [90, 95, 97, 92, 88, 93, 96, 99, 100]
EVEN = [(30, 30)] * 8


def day(ts):
    return (ts - T0) // D


def test_dcl_found_every_60_days():
    dcls = detect_dcl(series(EVEN, TROUGHS))
    assert [day(x.low_ts) for x in dcls] == [0, 60, 120, 180, 240, 300, 360, 420, 480]
    assert [x.gap_days for x in dcls] == [None] + [60] * 8


def test_dcl_confirmed_only_after_sma_cross():
    daily = series(EVEN, TROUGHS)
    closes = [c.close for c in daily]
    for x in detect_dcl(daily)[1:]:
        i = day(x.confirm_ts)
        sma = lambda k: sum(closes[k - 9:k + 1]) / 10
        assert x.confirm_ts > x.low_ts
        assert closes[i] > sma(i) and closes[i - 1] <= sma(i - 1)


def test_no_lookahead():
    daily = series(EVEN, TROUGHS)
    full = detect_dcl(daily)
    for k in range(80, len(daily) + 1, 5):
        part = detect_dcl(daily[:k])
        n = len(part)
        assert part[:n - 1] == full[:n - 1]
        if n:
            a, b = part[-1], full[n - 1]
            assert (a.low_ts, a.low, a.confirm_ts, a.gap_days) == (b.low_ts, b.low, b.confirm_ts, b.gap_days)


def test_failed_when_low_broken():
    dcls = detect_dcl(series(EVEN, TROUGHS))
    by_day = {day(x.low_ts): x.failed for x in dcls}
    assert by_day[120] is True   # next trough 92 < 97
    assert by_day[180] is True   # next trough 88 < 92
    assert by_day[60] is False   # next trough 97 > 95


def test_translation_left_right():
    dcls = detect_dcl(series([(20, 40), (40, 20), (30, 30)], [90, 95, 97, 99]))
    assert [x.translation for x in dcls] == ["kiri", "kanan", "kanan", None]
    assert day(dcls[0].top_ts) == 20


def test_wcl_lowest_dcl_in_22_40_weeks():
    daily = series(EVEN, TROUGHS)
    wcls = detect_wcl(detect_dcl(daily), daily[-1].time)
    assert [day(w.low_ts) for w in wcls[:2]] == [0, 240]
    assert wcls[0].confirmed and wcls[1].confirmed
    assert round(wcls[1].gap_weeks, 1) == 34.3


def test_windows_formula():
    daily = series(EVEN, TROUGHS)
    now = daily[-1].time + D
    st = cycle_state(daily, now)
    last = st["dcl"][-1]["low_ts"]
    assert (st["windows"]["dcl"]["start"], st["windows"]["dcl"]["end"]) == (last + 55 * D, last + 75 * D)
    w = [x for x in st["wcl"] if x["confirmed"]][-1]["low_ts"]
    assert (st["windows"]["wcl"]["start"], st["windows"]["wcl"]["end"]) == (w + 28 * 7 * D, w + 32 * 7 * D)
    utc = lambda s: int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())
    assert st["windows"]["four_year"]["start"] == utc("2026-08-21")
    assert st["windows"]["four_year"]["end"] == utc("2027-02-21")
    assert st["now"]["dcl_day"] == (now - last) // D


def test_window_late_days():
    daily = series(EVEN, TROUGHS)
    st0 = cycle_state(daily, daily[-1].time + D)
    end = st0["windows"]["dcl"]["end"]
    assert cycle_state(daily, end + 10 * D)["windows"]["dcl"]["late_days"] == 10
    assert st0["windows"]["dcl"]["late_days"] == 0


def test_state_not_ready_with_little_data():
    daily = series(EVEN, TROUGHS)[:100]
    st = cycle_state(daily, daily[-1].time + D)
    assert st["ready"] is False
    assert cycle_state([], T0)["ready"] is False


def _random_walk(seed, n=900):
    import random
    rng = random.Random(seed)
    p, out = 1000.0, []
    for i in range(n):
        o = p
        p = max(50.0, p * (1 + rng.gauss(0, 0.03)))
        out.append(Candle(T0 + i * D, o, max(o, p) * 1.01, min(o, p) * 0.99, p, 1.0))
    return out


def test_confirmed_wcl_never_moves():
    for seed in range(40):
        daily = _random_walk(seed)
        full = detect_wcl(detect_dcl(daily), daily[-1].time)
        for k in range(150, len(daily), 3):
            part = detect_wcl(detect_dcl(daily[:k]), daily[k - 1].time)
            done = [w for w in part if w.confirmed]
            assert done == full[:len(done)], f"seed {seed} k {k}"


def _poke(daily, i, low, close):
    c = daily[i]
    daily[i] = Candle(c.time, c.open, max(c.high, close), low, close, c.volume)
    return daily


def test_dcl_wick_below_but_close_above_is_not_failed():
    daily = _poke(series(EVEN, TROUGHS), 80, low=94.0, close=100.0)   # DCL day 60 low 94.8
    by_day = {day(x.low_ts): x.failed for x in detect_dcl(daily)}
    assert by_day[60] is False


def test_wcl_failed_on_close_below_only():
    daily = series(EVEN, TROUGHS)
    wcls = detect_wcl(detect_dcl(daily), daily[-1].time, daily)
    by_day = {day(w.low_ts): w.failed for w in wcls}
    assert by_day[0] is True     # trough 88 at day 240 closes below WCL low 89.8
    assert by_day[240] is False
    poked = _poke(series(EVEN, TROUGHS), 300, low=87.0, close=95.0)   # wick under WCL 240 (87.8)
    by_day = {day(w.low_ts): w.failed for w in detect_wcl(detect_dcl(poked), poked[-1].time, poked)}
    assert by_day[240] is False


def test_wcl_daily_close_below_but_weekly_close_above_is_not_failed():
    # day 300 (Tue 2020-10-27) closes under WCL 240 (low 87.8), but its week (Sunday = day 305) closes above
    poked = _poke(series(EVEN, TROUGHS), 300, low=87.0, close=87.5)
    by_day = {day(w.low_ts): w.failed for w in detect_wcl(detect_dcl(poked), poked[-1].time, poked)}
    assert by_day[240] is False


def test_wcl_weekly_close_below_is_failed():
    poked = _poke(series(EVEN, TROUGHS), 305, low=87.0, close=87.5)   # Sunday: the weekly close
    by_day = {day(w.low_ts): w.failed for w in detect_wcl(detect_dcl(poked), poked[-1].time, poked)}
    assert by_day[240] is True


def _flat(n, price=100.0):
    return [Candle(T0 + i * D, price, price + 1, price - 1, price, 1.0) for i in range(n)]


def _spike(daily, i, high):
    c = daily[i]
    daily[i] = Candle(c.time, c.open, high, c.low, c.close, c.volume)
    return daily


def test_four_year_cycles_top_between_lows_and_phase():
    from bot.cycle.detect import four_year_cycles
    daily = _spike(_spike(_flat(900), 200, 150.0), 700, 180.0)
    lows = [(T0 + 10 * D, 99.0), (T0 + 500 * D, 98.0)]
    cyc = four_year_cycles(daily, lows, now=T0 + 899 * D)
    assert [(day(c["low_ts"]), day(c["top_ts"]), c["top"], c["final"]) for c in cyc] == [
        (10, 200, 150.0, True),     # top = highest high between the two lows
        (500, 700, 180.0, False),   # last cycle: highest high since the low, can still move
    ]
    assert day(cyc[0]["end_ts"]) == 500 and cyc[1]["end_ts"] is None


def test_four_year_cycles_low_before_data_uses_data_from_start():
    from bot.cycle.detect import four_year_cycles
    daily = _spike(_flat(300), 50, 160.0)
    cyc = four_year_cycles(daily, [(T0 - 400 * D, 90.0), (T0 + 200 * D, 95.0)], now=T0 + 299 * D)
    assert day(cyc[0]["top_ts"]) == 50 and cyc[0]["top"] == 160.0


def test_state_has_top_window_and_phase():
    daily = series(EVEN, TROUGHS)
    st = cycle_state(daily, daily[-1].time)
    last_low = st["four_year"][-1]["ts"]
    w = st["windows"]["top"]
    assert datetime.fromtimestamp(w["start"], timezone.utc).strftime("%Y-%m-%d") == "2025-08-21"
    assert datetime.fromtimestamp(w["end"], timezone.utc).strftime("%Y-%m-%d") == "2026-02-21"
    assert last_low == st["cycles"][-1]["low_ts"]
    assert st["now"]["phase"] in ("bull", "bear")


def test_dcl_close_break_before_day_40_moves_the_dcl():
    # DCL day 60 (low 94.8); day 75 closes below it, only 15 days in: the low was not in yet
    daily = _poke(series(EVEN, TROUGHS), 75, low=93.0, close=93.5)
    dcls = detect_dcl(daily)
    days = [day(x.low_ts) for x in dcls]
    assert 60 not in days and 75 in days
    moved = next(x for x in dcls if day(x.low_ts) == 75)
    assert moved.low == 93.0 and moved.failed is False and moved.confirm_ts > moved.low_ts
    assert moved.gap_days == 75   # gap from the DCL before (day 0)


def test_dcl_close_break_from_day_40_is_failed():
    daily = _poke(series(EVEN, TROUGHS), 105, low=93.0, close=93.5)   # 45 days after DCL 60
    by_day = {day(x.low_ts): x.failed for x in detect_dcl(daily)}
    assert by_day[60] is True


def test_now_phase_unknown_past_four_year_window():
    """Past month 51 without a new 4-year low entered, the page must not claim bear (shorts are off)."""
    daily = series(EVEN, TROUGHS)
    late = int(datetime(2027, 3, 1, tzinfo=timezone.utc).timestamp())
    assert cycle_state(daily, late)["now"]["phase"] is None
    mid = int(datetime(2026, 12, 19, tzinfo=timezone.utc).timestamp())
    assert cycle_state(daily, mid)["now"]["phase"] == "bear"
