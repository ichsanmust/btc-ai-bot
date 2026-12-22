"""Sinyal lonjakan 15m (spec 2026-12-23 §4)."""
import pytest

from bot.engine.breakout import breakout_signal
from bot.market.types import Candle

NOW = 1_797_000_000 // 3600 * 3600
P = 100_000.0


def quarters(close=P, n=100, now=NOW):
    """n candle 15m datar yang berakhir di `now`; candle terakhir ditutup di `close`."""
    out = [Candle(now - (n - i) * 900, P, P + 50, P - 50, P, 1.0) for i in range(n)]
    out[-1] = Candle(now - 900, P, max(P + 50, close), min(P - 50, close), close, 1.0)
    return out


def hours(n=30, now=NOW, last_range=400.0):
    out = [Candle(now - (n - i) * 3600, P, P + 200, P - 200, P, 1.0) for i in range(n)]
    out[-1] = Candle(now - 3600, P, P + last_range / 2, P - last_range / 2, P, 1.0)
    return out


def test_long_spike():
    b = breakout_signal(quarters(101_300.0), hours(), NOW)
    assert (b.side, b.level, b.close) == ("LONG", 100_050.0, 101_300.0)
    assert b.move_atr == pytest.approx((101_300 - 99_950) / 400)


def test_short_spike():
    b = breakout_signal(quarters(98_700.0), hours(), NOW)
    assert (b.side, b.level) == ("SHORT", 99_950.0)
    assert b.move_atr == pytest.approx((100_050 - 98_700) / 400)


def test_move_too_small():
    assert breakout_signal(quarters(101_100.0), hours(), NOW) is None
    assert breakout_signal(quarters(98_900.0), hours(), NOW) is None


def test_needs_24h_break():
    up, dn = quarters(101_300.0), quarters(98_700.0)
    up[10] = Candle(up[10].time, P, 101_400.0, P - 50, P, 1.0)
    dn[10] = Candle(dn[10].time, P, P + 50, 98_600.0, P, 1.0)
    assert breakout_signal(up, hours(), NOW) is None
    assert breakout_signal(dn, hours(), NOW) is None


def test_atr_excludes_last_hour():
    assert breakout_signal(quarters(101_300.0), hours(last_range=4000.0), NOW) is not None


def test_stale_or_gap():
    c15 = quarters(101_300.0)
    assert breakout_signal(c15, hours(), NOW + 899) is not None
    assert breakout_signal(c15, hours(), NOW + 900) is None
    longer = quarters(101_300.0, n=101)
    del longer[50]
    assert breakout_signal(longer, hours(), NOW) is None


def test_not_enough_data():
    assert breakout_signal(quarters(101_300.0, n=99), hours(), NOW) is None
    assert breakout_signal(quarters(101_300.0), hours(n=15), NOW) is None  # 14 candle setelah jam terakhir dibuang
    assert breakout_signal([], [], NOW) is None
