"""Sinyal lonjakan 15m untuk notifikasi Telegram."""
import pytest

from bot.engine.spike import BLOCK_S, RecentSpike, against_spike, recent_spike, spike_signal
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


def test_spike_up():
    b = spike_signal(quarters(101_300.0), hours(), NOW)
    assert (b.side, b.level, b.close) == ("UP", 100_050.0, 101_300.0)
    assert b.move_atr == pytest.approx((101_300 - 99_950) / 400)


def test_spike_down():
    b = spike_signal(quarters(98_700.0), hours(), NOW)
    assert (b.side, b.level) == ("DOWN", 99_950.0)
    assert b.move_atr == pytest.approx((100_050 - 98_700) / 400)


def test_move_too_small():
    assert spike_signal(quarters(101_100.0), hours(), NOW) is None
    assert spike_signal(quarters(98_900.0), hours(), NOW) is None


def test_needs_24h_break():
    up, dn = quarters(101_300.0), quarters(98_700.0)
    up[10] = Candle(up[10].time, P, 101_400.0, P - 50, P, 1.0)
    dn[10] = Candle(dn[10].time, P, P + 50, 98_600.0, P, 1.0)
    assert spike_signal(up, hours(), NOW) is None
    assert spike_signal(dn, hours(), NOW) is None


def test_atr_excludes_last_hour():
    assert spike_signal(quarters(101_300.0), hours(last_range=4000.0), NOW) is not None


def test_stale_or_gap():
    c15 = quarters(101_300.0)
    assert spike_signal(c15, hours(), NOW + 899) is not None
    assert spike_signal(c15, hours(), NOW + 900) is None
    longer = quarters(101_300.0, n=101)
    del longer[50]
    assert spike_signal(longer, hours(), NOW) is None


def test_not_enough_data():
    assert spike_signal(quarters(101_300.0, n=99), hours(), NOW) is None
    assert spike_signal(quarters(101_300.0), hours(n=15), NOW) is None  # 14 candle setelah jam terakhir dibuang
    assert spike_signal([], [], NOW) is None


def after_spike(n_after, close=101_300.0, back=None):
    """The spike candle closed `n_after` quarters before NOW; the price then stays there, or goes to `back`."""
    then = NOW - n_after * 900
    rest = back or close
    return quarters(close, now=then) + [Candle(then + i * 900, rest, rest + 10, rest - 10, rest, 1.0)
                                        for i in range(n_after)]


@pytest.mark.parametrize("n_after", [0, 1, 8, 15])
def test_recent_spike_is_found_again_from_candles(n_after):
    assert recent_spike(after_spike(n_after, back=101_000.0), hours(40), NOW) == RecentSpike("UP", NOW - n_after * 900)


def test_recent_spike_older_than_the_block_is_gone():
    assert BLOCK_S == 16 * 900
    assert recent_spike(after_spike(16, back=101_000.0), hours(40), NOW) is None


def test_recent_spike_is_the_newest_one():
    c = after_spike(8)
    c[-3] = Candle(c[-3].time, 101_300.0, 101_310.0, 98_000.0, 98_000.0, 1.0)  # turun menembus low 24 jam
    c[-2], c[-1] = (Candle(x.time, 98_500.0, 98_510.0, 98_490.0, 98_500.0, 1.0) for x in c[-2:])
    assert recent_spike(c, hours(40), NOW).side == "DOWN"


def test_against_spike():
    up = RecentSpike("UP", NOW - 2700)
    assert against_spike("SHORT", up, NOW) == ("against_spike", {"spike": "UP", "minutes_ago": 45, "block_h": 4})
    assert against_spike("LONG", up, NOW) is None and against_spike("SHORT", None, NOW) is None
    assert against_spike("LONG", RecentSpike("DOWN", NOW), NOW)[0] == "against_spike"
