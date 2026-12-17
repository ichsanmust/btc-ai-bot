from bot.market.trend import trend_1d, trend_4h, trend_filter
from bot.market.types import Candle

D = 86400


def day(i, high, low):
    return Candle(i * D, (high + low) / 2, high, low, (high + low) / 2, 1.0)


def days(*hl):
    return [day(i, h, l) for i, (h, l) in enumerate(hl)]


def test_trend_4h_up_down_flat():
    assert trend_4h(100, 90, 80) == "UP"
    assert trend_4h(70, 80, 90) == "DOWN"
    assert trend_4h(85, 90, 80) == "FLAT"
    assert trend_4h(100, None, 80) == "FLAT"
    assert trend_4h(100, 90, None) == "FLAT"


def test_trend_1d_rules():
    assert trend_1d(days((100, 90), (105, 92), (110, 95))) == "UP"
    assert trend_1d(days((110, 95), (105, 92), (100, 90))) == "DOWN"
    assert trend_1d(days((100, 90), (105, 92), (110, 85))) == "FLAT"
    assert trend_1d(days((100, 90), (110, 95))) == "FLAT"
    assert trend_1d([]) == "FLAT"
    # d[-1] vs d[-3]: middle day is ignored
    assert trend_1d(days((100, 90), (120, 99), (110, 95))) == "UP"
    assert trend_1d(days((80, 70), (100, 90), (50, 40), (110, 95))) == "UP"


def test_trend_filter_allowed():
    up_days = days((100, 90), (105, 92), (110, 95))
    down_days = days((110, 95), (105, 92), (100, 90))
    flat_days = days((100, 90), (105, 92), (110, 85))
    assert trend_filter(100, 90, 80, up_days) == {"trend_4h": "UP", "trend_1d": "UP", "allowed": "LONG"}
    assert trend_filter(70, 80, 90, down_days) == {"trend_4h": "DOWN", "trend_1d": "DOWN", "allowed": "SHORT"}
    assert trend_filter(100, 90, 80, flat_days)["allowed"] is None
    assert trend_filter(100, 90, 80, down_days)["allowed"] is None
