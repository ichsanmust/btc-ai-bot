import pytest

from bot.market.indicators import adx, atr_simple, ema, rsi
from bot.market.types import Candle


def _c(i, o, h, l, c):
    return Candle(time=i * 60, open=o, high=h, low=l, close=c, volume=1.0)


def test_ema_constant_series_equals_value():
    out = ema([5.0] * 20, 10)
    assert out[:9] == [None] * 9
    assert all(v == pytest.approx(5.0) for v in out[9:])


def test_ema_seed_is_sma_then_recursive():
    out = ema([1, 2, 3, 4], 3)
    assert out[2] == pytest.approx(2.0)
    assert out[3] == pytest.approx(3.0)  # k=0.5: 4*0.5 + 2*0.5


def test_atr_simple_matches_manual():
    candles = [_c(i, 10, 11 + i * 0.1, 9, 10) for i in range(20)]
    out = atr_simple(candles, 14)
    assert out[:14] == [None] * 14
    # Tiap TR = high-low karena close sebelumnya 10 ada di dalam range
    expected = sum((11 + i * 0.1) - 9 for i in range(1, 15)) / 14
    assert out[14] == pytest.approx(expected)
    expected19 = sum((11 + i * 0.1) - 9 for i in range(6, 20)) / 14
    assert out[19] == pytest.approx(expected19)


def test_atr_simple_uses_gap_from_prev_close():
    candles = [_c(i, 10, 10.5, 9.5, 10) for i in range(3)]
    candles.append(_c(3, 20, 20.5, 19.5, 20))  # TR = |20.5-10| = 10.5
    out = atr_simple(candles, 3)
    assert out[3] == pytest.approx((1.0 + 1.0 + 10.5) / 3)


def test_rsi_all_up_is_100():
    out = rsi([float(i) for i in range(1, 30)], 14)
    assert out[:14] == [None] * 14
    assert out[14] == pytest.approx(100.0)
    assert out[-1] == pytest.approx(100.0)


def test_rsi_all_down_is_0_and_flat_is_50():
    assert rsi([float(30 - i) for i in range(30)], 14)[-1] == pytest.approx(0.0)
    assert rsi([5.0] * 30, 14)[-1] == pytest.approx(50.0)


def test_adx_high_in_trend_low_in_chop():
    trend = [_c(i, 100 + i, 101 + i, 99 + i, 100.5 + i) for i in range(40)]
    assert adx(trend, 14)[-1] > 40
    chop = []
    for i in range(40):
        base = 100 + (1 if i % 2 else -1)
        chop.append(_c(i, base, base + 1, base - 1, base))
    assert adx(chop, 14)[-1] < 20


def test_adx_none_until_enough_data():
    candles = [_c(i, 100 + i, 101 + i, 99 + i, 100.5 + i) for i in range(20)]
    assert adx(candles, 14) == [None] * 20
