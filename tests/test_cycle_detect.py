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
