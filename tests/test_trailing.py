import pytest

from bot.broker import FeeConfig, PaperBroker
from bot.position_sizer import SizedOrder
from bot.trailing import apply_trailing, trail_sl

NOW = 1_797_000_000
FEES = FeeConfig(taker_pct=0.02, maker_pct=0.0, slippage_pct=0.02)


def order(side="LONG", sl=99_500.0, tp=101_000.0, liq=50_400.0):
    return SizedOrder(side, "MARKET", 100_000.0, sl, tp, 0.02, 2, liq, 10.0)


@pytest.fixture
def broker(session_factory):
    return PaperBroker("AI", session_factory, FEES)


def test_trail_never_loosens():
    assert trail_sl("LONG", 100_500, 101_000, 400) == 100_500  # 101000-600 < current
    assert trail_sl("LONG", 100_500, 102_000, 400) == 101_400
    assert trail_sl("SHORT", 99_500, 99_000, 400) == 99_500  # 99000+600 > current
    assert trail_sl("SHORT", 99_500, 98_000, 400) == 98_600


def test_trail_short_mirror():
    assert trail_sl("SHORT", 100_500, 99_000, 400, mult=2.0) == 99_800
    assert trail_sl("LONG", 99_500, 101_000, 400, mult=2.0) == 100_200


def test_apply_trailing_moves_sl_and_logs_actor(broker, session_factory):
    t = broker.open(order(), "FIRST", 24, NOW)
    broker.release_tp(t.id, 100_020, 100_100, NOW + 60)
    broker.on_tick(102_000, NOW + 120)
    ev = apply_trailing(broker, 400, NOW + 3600)
    assert ev is not None and ev.kind == "SL_MOVED" and ev.actor == "Trailing Stop"
    assert ev.price == pytest.approx(101_400)
    assert broker.active_trade().sl_current == pytest.approx(101_400)
    assert apply_trailing(broker, 400, NOW + 7200) is None  # already tight, no change


def test_apply_trailing_ignores_non_trailing_trade(broker):
    assert apply_trailing(broker, 400, NOW) is None  # no trade
    broker.open(order(), "FIRST", 24, NOW)
    broker.on_tick(100_500, NOW + 10)
    assert apply_trailing(broker, 400, NOW + 3600) is None
    assert broker.active_trade().sl_current == 99_500
