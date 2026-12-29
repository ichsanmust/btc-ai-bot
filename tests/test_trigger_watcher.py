from bot.engine.trigger_watcher import (
    EMERGENCY_MOVE, EMERGENCY_NEAR_SL, EMERGENCY_VOLUME, HOUR_CLOSE, STOP_HUNT,
    adverse_move, emergency_allowed, near_sl, stop_hunt, volume_spike,
)
from bot.market.types import Candle


def c5(i, vol):
    return Candle(time=1_700_000_000 + i * 300, open=1, high=1, low=1, close=1, volume=vol)


def test_constants_distinct():
    assert len({HOUR_CLOSE, EMERGENCY_MOVE, EMERGENCY_VOLUME, EMERGENCY_NEAR_SL, STOP_HUNT}) == 5


def test_adverse_move_long():
    recent = [(0, 100.0), (300, 105.0), (600, 103.0)]
    assert adverse_move("LONG", recent, 94.0, 10.0)       # 11 > 10
    assert not adverse_move("LONG", recent, 95.0, 10.0)   # exactly 1x ATR
    assert not adverse_move("LONG", recent, 110.0, 10.0)  # favorable


def test_adverse_move_short():
    recent = [(0, 100.0), (300, 95.0)]
    assert adverse_move("SHORT", recent, 106.0, 10.0)
    assert not adverse_move("SHORT", recent, 105.0, 10.0)
    assert not adverse_move("SHORT", recent, 90.0, 10.0)


def test_adverse_move_empty_or_bad_atr():
    assert not adverse_move("LONG", [], 50.0, 10.0)
    assert not adverse_move("LONG", [(0, 100.0)], 50.0, 0.0)


def test_volume_spike():
    base = [c5(i, 10.0) for i in range(20)]
    assert volume_spike(base + [c5(20, 31.0)])
    assert not volume_spike(base + [c5(20, 30.0)])  # boundary: not >
    assert not volume_spike(base + [c5(20, 5.0)])


def test_volume_spike_needs_21_and_uses_last_20_prior():
    assert not volume_spike([c5(i, 10.0) for i in range(19)] + [c5(19, 1000.0)])
    old = [c5(0, 1000.0)] + [c5(i, 10.0) for i in range(1, 21)]
    assert volume_spike(old + [c5(21, 31.0)])  # the 1000 is outside prior 20


def test_near_sl_long():
    # entry 100, sl 90 -> zone is price <= 92
    assert near_sl("LONG", 100.0, 90.0, 92.0)
    assert near_sl("LONG", 100.0, 90.0, 89.0)      # beyond SL still true
    assert not near_sl("LONG", 100.0, 90.0, 92.1)
    assert not near_sl("LONG", 100.0, 100.0, 99.0)  # SL at entry
    assert not near_sl("LONG", 100.0, 105.0, 104.0)  # SL on profit side


def test_near_sl_short():
    assert near_sl("SHORT", 100.0, 110.0, 108.0)
    assert not near_sl("SHORT", 100.0, 110.0, 107.9)
    assert not near_sl("SHORT", 100.0, 95.0, 96.0)


def test_emergency_allowed():
    assert emergency_allowed(None, 1000)
    assert not emergency_allowed(1000, 1899)
    assert emergency_allowed(1000, 1900)
    assert emergency_allowed(1000, 1500, min_gap=500)


def test_stop_hunt_long():
    assert stop_hunt("LONG", 100.0, 1000, 100.5, 1000 + 7200, 120)
    assert not stop_hunt("LONG", 100.0, 1000, 100.5, 1000 + 7201, 120)  # window over
    assert not stop_hunt("LONG", 100.0, 1000, 100.0, 1100, 120)         # not past level
    assert not stop_hunt("LONG", 100.0, 1000, 99.0, 1100, 120)


def test_stop_hunt_short():
    assert stop_hunt("SHORT", 100.0, 1000, 99.5, 1100, 120)
    assert not stop_hunt("SHORT", 100.0, 1000, 100.5, 1100, 120)


def test_volume_against():
    from bot.engine.trigger_watcher import volume_against
    up, down, flat = (Candle(0, 100, 101, 99, c, 1.0) for c in (101, 99, 100))
    assert [volume_against("LONG", c) for c in (up, down, flat)] == [False, True, True]
    assert [volume_against("SHORT", c) for c in (up, down, flat)] == [True, False, True]


def test_stop_hunt_ignores_the_bounce_right_after_the_sl():
    """Dengan harga tiap transaksi, pantulan sepersekian detik setelah SL menghabiskan re-entry sekali pakai."""
    assert not stop_hunt("LONG", 100.0, 1000, 100.1, 1000, 120)
    assert not stop_hunt("LONG", 100.0, 1000, 100.1, 1002, 120)
    assert stop_hunt("LONG", 100.0, 1000, 100.1, 1003, 120)
