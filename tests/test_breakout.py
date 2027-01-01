import pytest

from bot.engine.breakout import VOLUME_MIN, breakout
from bot.market.context import rel_volume
from bot.market.types import Candle

Q, H = 900, 3600
NOW = 2_000_000_000 // H * H


def market(close=100.0, last_volume=1.0, n=680, now=NOW):
    """Flat 15m candles between 99 and 101, volume 1; the last hour's volume and the last close are set."""
    c15 = [Candle(now - (n - i) * Q, 100.0, 101.0, 99.0, 100.0, last_volume if i >= n - 4 else 1.0) for i in range(n)]
    last = c15[-1]
    c15[-1] = Candle(last.time, 100.0, max(101.0, close), min(99.0, close), close, last.volume)
    c1h = [Candle(now - (30 - i) * H, 100.0, 101.0, 99.0, 100.0, 4.0) for i in range(30)]
    return c15, c1h


def test_rel_volume_compares_with_the_hourly_average_of_seven_days():
    c15, _ = market(last_volume=3.0)
    assert rel_volume(c15, 4) == pytest.approx(3 / ((668 + 12) / 672))
    assert rel_volume(c15[-671:], 4) is None
    assert rel_volume(c15[:-300] + c15[-299:], 4) is None  # berlubang
    assert rel_volume([Candle(c.time, c.open, c.high, c.low, c.close, 0.0) for c in c15], 4) is None


@pytest.mark.parametrize("close,side,level", [(102.0, "LONG", 101.0), (98.0, "SHORT", 99.0)])
def test_close_outside_the_24h_range(close, side, level):
    b = breakout(*market(close, 3.0), NOW + 8)
    assert (b.followed_side, b.level, b.ts, b.strong) == (side, level, NOW, True)
    assert b.atr == pytest.approx(2.0)
    assert not breakout(*market(close, 1.0), NOW + 8).strong


def test_nothing_inside_the_range_stale_or_with_holes():
    assert breakout(*market(101.0, 9.0), NOW + 8) is None  # menyentuh, bukan menembus
    c15, c1h = market(102.0, 9.0)
    assert breakout(c15, c1h, NOW + Q) is None
    assert breakout(c15[:-50] + c15[-49:], c1h, NOW + 8) is None
    assert breakout([], c1h, NOW + 8) is None


def test_atr_leaves_the_last_hour_out():
    c15, c1h = market(102.0, 9.0)
    c1h[-1] = Candle(c1h[-1].time, 100.0, 500.0, 50.0, 100.0, 4.0)
    assert breakout(c15, c1h, NOW + 8).atr == pytest.approx(2.0)
    assert breakout(c15, [], NOW + 8).atr == 0.0  # tetap bisa menolak skenario, tidak bisa membuka posisi


def test_strong_starts_exactly_at_the_limit():
    from dataclasses import replace
    b = breakout(*market(102.0, 3.0), NOW + 8)
    assert replace(b, volume=VOLUME_MIN).strong and not replace(b, volume=VOLUME_MIN - 0.01).strong
