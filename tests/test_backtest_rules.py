from datetime import datetime, timezone

import pytest

from bot.backtest.data import Bars, Data
from bot.backtest.rules import (R1_DEFAULT, Params, build_proposal, find_level, in_ny_window, manage, trend_1d,
                                trend_4h)
from bot.backtest.sim import SimTrade

H = 3600
DAY = 86400
T0 = 1_700_006_400  # 2023-11-15 00:00 UTC (awal hari UTC)


def utc(y, m, d, h, mi=0):
    return int(datetime(y, m, d, h, mi, tzinfo=timezone.utc).timestamp())


def row(t, o, h, low, c):
    return {"time": t, "open": o, "high": h, "low": low, "close": c, "volume": 1.0}


def flat(t0, n, period, p=100.0):
    return [row(t0 + i * period, p, p + 1, p - 1, p) for i in range(n)]


def mk(c1h=None, c4h=None, c1d=None):
    b = lambda rows, per: Bars.from_rows(rows or [], per)  # noqa: E731
    return Data.from_bars(b([], 300), b([], 900), b(c1h, H), b(c4h, 4 * H), b(c1d, DAY), [])


def test_ny_window_follows_dst():
    assert in_ny_window(utc(2024, 3, 8, 13, 30), (8, 12))       # EST: 08:30 NY
    assert not in_ny_window(utc(2024, 3, 8, 12, 30), (8, 12))   # 07:30 NY
    assert in_ny_window(utc(2024, 3, 11, 12, 30), (8, 12))      # EDT: 08:30 NY
    assert not in_ny_window(utc(2024, 3, 11, 16, 30), (8, 12))  # 12:30 NY


def test_trend_4h_long_short_none():
    d = mk(c4h=flat(T0 - 10 * 4 * H, 10, 4 * H))
    k = len(d.c4h.time) - 1
    now = T0
    d.ind.ema20_4h[k], d.ind.ema50_4h[k] = 105.0, 100.0
    assert trend_4h(d, now, 110.0) == "LONG"
    assert trend_4h(d, now, 103.0) is None
    d.ind.ema20_4h[k], d.ind.ema50_4h[k] = 95.0, 100.0
    assert trend_4h(d, now, 90.0) == "SHORT"
    assert trend_4h(d, now, 96.0) is None


def test_trend_4h_ignores_unclosed_candle():
    d = mk(c4h=flat(T0 - 10 * 4 * H, 10, 4 * H))
    d.ind.ema20_4h[-1], d.ind.ema50_4h[-1] = 105.0, 100.0  # candle terakhir tutup di T0
    assert trend_4h(d, T0 - 1, 110.0) is None  # belum tutup, indeks sebelumnya None


def _days(highs_lows):
    return [row(T0 - (len(highs_lows) - i) * DAY, 100, h, lo, 100) for i, (h, lo) in enumerate(highs_lows)]


def test_trend_1d_needs_both_high_and_low():
    up = mk(c1d=_days([(100, 90), (101, 91), (102, 92), (110, 95), (111, 96), (112, 97)]))
    assert trend_1d(up, T0, 3) == "LONG"
    down = mk(c1d=_days([(110, 95), (111, 96), (112, 97), (100, 90), (101, 91), (102, 92)]))
    assert trend_1d(down, T0, 3) == "SHORT"
    mixed = mk(c1d=_days([(100, 90), (101, 91), (102, 92), (110, 85), (111, 86), (112, 87)]))
    assert trend_1d(mixed, T0, 3) is None
    assert trend_1d(up, T0, 5) is None  # data kurang


def _level_data(prev_low, swing_low=None):
    """Hari sebelumnya (1D) dengan low prev_low; 1h hari ini datar di 1000 (sesi low 999)."""
    c1d = [row(T0 - DAY, 1000, 1100, prev_low, 1000)]
    c1h = flat(T0 - 48 * H, 48, H, 1000.0) + flat(T0, 10, H, 1000.0)
    if swing_low is not None:
        i = 48 + 4  # 04:00 UTC hari ini
        c1h[i] = row(c1h[i]["time"], 1000, 1001, swing_low, 1000)
    d = mk(c1h=c1h, c1d=c1d)
    for k in range(len(d.c1h.time)):
        d.ind.ema20_1h[k] = d.ind.ema50_1h[k] = None
    return d


def test_find_level_picks_nearest_in_band():
    atr = 100.0
    now = T0 + 10 * H
    # sesi low 999 (0.01 ATR, terlalu dekat), swing 920 (0.8 ATR), prev day 850 (1.5 ATR)
    d = _level_data(850.0, swing_low=920.0)
    assert find_level(d, now, "LONG", 1000.0, atr, 3) == 920.0
    d = _level_data(850.0)
    assert find_level(d, now, "LONG", 1000.0, atr, 3) == 850.0
    d = _level_data(500.0)  # 5 ATR: di luar rentang
    assert find_level(d, now, "LONG", 1000.0, atr, 3) is None


def _proposal_data(level, atr, side="LONG", price=None):
    price = price if price is not None else level + 1.5 * atr
    c1h = flat(T0 - 30 * H, 30, H, price)
    c4h = flat(T0 - 10 * 4 * H, 10, 4 * H, price)
    c1d = _days([(100, 90), (101, 91), (102, 92), (110, 95), (111, 96), (112, 97)])
    d = mk(c1h=c1h, c4h=c4h, c1d=c1d)
    d.ind.atr14_1h[-1] = atr
    d.ind.ema20_4h[-1], d.ind.ema50_4h[-1] = price - 10, price - 20
    d.ind.ema20_1h[-1] = level
    d.ind.ema50_1h[-1] = None
    return d, price


def test_sl_moves_below_round_number():
    d, price = _proposal_data(43050.0, 200.0)
    p = build_proposal(d, T0, price, Params(sl_buffer_atr=0.2, tp_r=2.0))
    assert p.side == "LONG" and p.entry == price
    assert p.stop_loss == pytest.approx(42960.0)  # 43000 - 0.2*200
    assert p.take_profit == pytest.approx(price + 2.0 * (price - 42960.0))


def test_sl_plain_buffer_without_round_number():
    d, price = _proposal_data(43500.0, 200.0)
    p = build_proposal(d, T0, price, Params(sl_buffer_atr=0.2))
    assert p.stop_loss == pytest.approx(43460.0)


def test_proposal_rejected_outside_atr_band():
    # level 0.55 ATR di bawah harga + buffer + angka bulat -> jarak > 3 ATR? tidak; pakai buffer besar
    d, price = _proposal_data(43500.0, 200.0, price=43500.0 + 0.6 * 200)
    assert build_proposal(d, T0, price, Params(sl_buffer_atr=3.0)) is None


def test_proposal_none_when_trends_disagree():
    d, price = _proposal_data(43500.0, 200.0)
    d.ind.ema20_4h[-1], d.ind.ema50_4h[-1] = price + 10, price + 20  # 4h turun, 1D naik
    assert build_proposal(d, T0, price, R1_DEFAULT) is None


def trade(side="LONG", fill=100_000.0, sl=99_000.0):
    return SimTrade("R1", side, fill, sl, sl, fill + 2 * abs(fill - sl), 0.01, 10.0, 0.0 if side == "LONG" else 1e9,
                    0, 24 * H)


def test_manage_lock_then_release_then_trail():
    t = trade()
    assert manage(t, 100_900, 300.0, R1_DEFAULT) is None             # +0.9R
    act, sl = manage(t, 101_000, 300.0, R1_DEFAULT)                  # +1.0R
    assert act == "LOCK" and sl == pytest.approx(100_510.0)
    t.sl_current, t.lock_done = sl, True
    assert manage(t, 101_200, 300.0, R1_DEFAULT) is None
    act, sl = manage(t, 101_500, 300.0, R1_DEFAULT)                  # +1.5R
    assert act == "RELEASE" and sl == pytest.approx(101_000.0)
    t.sl_current, t.trail_active, t.trail_best, t.tp = sl, True, 102_000.0, None
    act, sl = manage(t, 101_900, 300.0, R1_DEFAULT)
    assert act == "TRAIL" and sl == pytest.approx(102_000 - 1.5 * 300)
    t.sl_current, t.trail_best = sl, 102_000.0
    assert manage(t, 101_700, 600.0, R1_DEFAULT) is None             # ATR naik: tidak melebar


def test_manage_release_off_never_releases():
    t = trade()
    t.lock_done, t.sl_current = True, 100_510.0
    assert manage(t, 101_800, 300.0, Params(release_tp=False)) is None


def test_manage_lock_respects_guard_min_distance():
    t = trade()
    # +1.0R tapi ATR besar: fill+0.51R=100510 > harga - 0.31*ATR = 101000-310*... -> tidak ada SL valid
    assert manage(t, 101_000, 2000.0, R1_DEFAULT) is None


def test_manage_short_mirror():
    t = trade("SHORT", 100_000.0, 101_000.0)
    act, sl = manage(t, 99_000, 300.0, R1_DEFAULT)
    assert act == "LOCK" and sl == pytest.approx(99_490.0)
