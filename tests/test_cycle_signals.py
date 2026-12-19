from datetime import datetime, timezone

from bot.cycle.detect import cycle_state, detect_dcl, phase_at
from bot.cycle.signals import FEE_PCT, replay_dcl, signal_stats, swing_signals, warning_zones
from tests.test_cycle_detect import EVEN, TROUGHS, _poke, _random_walk, day, series

BEAR = lambda ts: "bear"   # noqa: E731
BULL = lambda ts: "bull"   # noqa: E731


def _longs(daily, phase_of=BEAR):
    return [s for s in swing_signals(daily, replay_dcl(daily), phase_of) if s["side"] == "long"]


def _shorts(daily, phase_of=BEAR):
    return [s for s in swing_signals(daily, replay_dcl(daily), phase_of) if s["side"] == "short"]


def _ts(y, m, d):
    return int(datetime(y, m, d, tzinfo=timezone.utc).timestamp())


def test_phase_at_from_four_year_lows():
    assert phase_at(_ts(2017, 6, 1)) == "bull"     # 29 months after 2015-01-14
    assert phase_at(_ts(2018, 6, 1)) == "bear"     # 40 months
    assert phase_at(_ts(2019, 6, 1)) == "bull"     # after the 2018-12-15 low
    assert phase_at(_ts(2026, 12, 19)) == "bear"   # 48 months after 2022-11-21
    assert phase_at(_ts(2027, 3, 1)) is None       # past the 4-year window (month 51): new low not entered yet


def test_short_on_any_breakdown_in_bear():
    daily = _poke(series(EVEN, TROUGHS), 75, low=93.0, close=93.5)   # day 15 of the DCL at day 60
    s = next(x for x in _shorts(daily) if day(x["entry_ts"]) == 75)
    assert day(s["dcl_ts"]) == 60 and s["entry"] == 93.5 and abs(s["sl"] - 94.8 * 1.05) < 1e-9


def test_no_short_outside_bear():
    daily = _poke(series(EVEN, TROUGHS), 105, low=93.0, close=93.5)
    assert _shorts(daily, BULL) == []
    assert _shorts(daily, lambda ts: None) == []
    assert _longs(daily, BULL) == _longs(daily, BEAR)              # longs ignore the phase


def test_replay_matches_dcl_points():
    for daily in [series(EVEN, TROUGHS)] + [_random_walk(seed) for seed in range(10)]:
        rep = replay_dcl(daily)
        got = [(daily[m].time, daily[c].time if c is not None else None) for m, c in rep.pts]
        assert got == [(x.low_ts, x.confirm_ts) for x in detect_dcl(daily)]


def test_long_entry_stop_exit_day_40():
    daily = series(EVEN, TROUGHS)
    dcl = next(x for x in detect_dcl(daily) if day(x.low_ts) == 60)
    s = next(x for x in _longs(daily) if x["dcl_ts"] == dcl.low_ts)
    ci = day(dcl.confirm_ts)
    assert s["entry_ts"] == dcl.confirm_ts and s["entry"] == daily[ci].close
    assert s["sl"] == dcl.low == 94.8
    assert s["reason"] == "hari ke-40" and day(s["exit_ts"]) == 100 and s["open"] is False
    assert s["exit"] == daily[100].close
    assert abs(s["r"] - (daily[100].close - s["entry"]) / (s["entry"] - s["sl"])) < 1e-9
    assert s["best"] == max(c.high for c in daily[ci + 1:101])


def test_long_stopped_when_dcl_moves():
    daily = _poke(series(EVEN, TROUGHS), 75, low=93.0, close=93.5)
    longs = _longs(daily)
    s = next(x for x in longs if day(x["dcl_ts"]) == 60)   # shown at the time, moved later
    assert s["reason"] == "stop" and s["r"] == -1.0 and day(s["exit_ts"]) <= 75
    assert any(day(x["dcl_ts"]) == 75 for x in longs)


def test_short_on_failure_exits_at_next_confirm_or_stop():
    daily = _poke(series(EVEN, TROUGHS), 105, low=93.0, close=93.5)
    s = next(x for x in _shorts(daily) if day(x["entry_ts"]) == 105)
    assert day(s["dcl_ts"]) == 60 and s["entry"] == 93.5
    assert abs(s["sl"] - 94.8 * 1.05) < 1e-9
    assert s["reason"] in ("DCL berikutnya", "stop") and s["open"] is False
    if s["reason"] == "stop":
        assert s["r"] == -1.0
    else:
        nxt = min(x.confirm_ts for x in detect_dcl(daily) if x.confirm_ts and x.confirm_ts > s["entry_ts"])
        assert s["exit_ts"] == nxt


def test_short_only_once_per_dcl():
    daily = _random_walk(7)
    shorts = _shorts(daily)
    assert shorts and len({s["dcl_ts"] for s in shorts}) == len(shorts)


def test_open_long_signal():
    full = series(EVEN, TROUGHS)
    last = detect_dcl(full)[-1]
    daily = full[:day(last.confirm_ts) + 5]
    s = _longs(daily)[-1]
    assert s["dcl_ts"] == last.low_ts and s["open"] is True and s["exit_ts"] is None
    assert s["reason"] == "berjalan"
    assert abs(s["r"] - (daily[-1].close - s["entry"]) / (s["entry"] - s["sl"])) < 1e-9


def test_zone_from_day_40_until_next_confirm():
    daily = series(EVEN, TROUGHS)
    dcls = detect_dcl(daily)
    z = next(z for z in warning_zones(daily, replay_dcl(daily), None) if day(z["start"]) == 100)
    nxt = next(x for x in dcls if day(x.low_ts) == 120)
    assert z["kind"] == "hari ke-40" and z["end"] == nxt.confirm_ts


def test_wcl_window_zone_only_once_started():
    daily = series(EVEN, TROUGHS)
    rep = replay_dcl(daily)
    last = daily[-1].time
    started = {"start": last - 5 * 86400, "end": last + 20 * 86400, "late_days": 0}
    future = {"start": last + 5 * 86400, "end": last + 30 * 86400, "late_days": 0}
    assert any(z["kind"] == "jendela WCL" for z in warning_zones(daily, rep, started))
    assert not any(z["kind"] == "jendela WCL" for z in warning_zones(daily, rep, future))


def test_stats_pf_and_win():
    sig = [{"side": "long", "entry": 100.0, "sl": 90.0, "r": r, "open": False} for r in (2.0, -1.0, -1.0)]
    sig.append({"side": "long", "entry": 100.0, "sl": 90.0, "r": 5.0, "open": True})   # open: ignored
    st = signal_stats(sig)["long"]
    fee = FEE_PCT / 100 * 100.0 / 10.0
    assert st["n"] == 3 and st["win_pct"] == 33
    assert abs(st["pf"] - (2 - fee) / (2 + 2 * fee)) < 1e-9
    assert abs(st["avg_r"] - (0.0 - 3 * fee) / 3) < 1e-9
    assert signal_stats([])["short"]["n"] == 0


def test_state_has_signals():
    daily = series(EVEN, TROUGHS)
    st = cycle_state(daily, daily[-1].time)
    assert st["signals"] and {"long", "short"} == set(st["signal_stats"])
    assert isinstance(st["zones"], list)


def test_short_only_on_first_breakdown_even_if_phase_turns_bear():
    daily = _poke(series(EVEN, TROUGHS), 105, low=93.0, close=93.5)   # day 45: the DCL failed
    daily = _poke(daily, 107, low=92.0, close=92.5)                     # broken again 2 days later
    turn = daily[106].time
    phase = lambda ts: "bear" if ts >= turn else "bull"            # noqa: E731
    assert not [s for s in _shorts(daily, phase) if s["dcl_ts"] == daily[60].time]


def test_phase_at_exact_boundaries():
    assert phase_at(_ts(2025, 11, 20)) == "bull" and phase_at(_ts(2025, 11, 21)) == "bear"   # month 36
    assert phase_at(_ts(2027, 2, 20)) == "bear" and phase_at(_ts(2027, 2, 21)) is None       # month 51
