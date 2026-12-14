import pytest

from bot.position_sizer import choose_leverage, liquidation_price, size_order


def test_liquidation_price_formulas():
    assert liquidation_price("LONG", 100_000, 10, 0.004) == pytest.approx(100_000 * (1 - 0.1 + 0.004))
    assert liquidation_price("SHORT", 100_000, 10, 0.004) == pytest.approx(100_000 * (1 + 0.1 - 0.004))


def test_leverage_lowest_and_liq_behind_sl():
    lev, liq = choose_leverage("LONG", 100_000, 99_000, 2_500, 1000, 20, 0.004, 0.2)
    assert lev == 3 and liq < 99_000 * 0.998


def test_leverage_impossible():
    assert choose_leverage("LONG", 100_000, 99_900, 60_000, 1000, 20, 0.004, 0.2) is None


def test_leverage_floor_is_one():
    lev, _ = choose_leverage("SHORT", 100_000, 101_000, 100, 1000, 20, 0.004, 0.2)
    assert lev == 1


def test_size_order_short():
    o = size_order("SHORT", "MARKET", 100_000, 100_500, 99_000, 1000, 1.0, 20, 0.004, 0.2)
    assert o.risk_usdt == pytest.approx(10.0) and o.qty == pytest.approx(0.02)
    assert o.leverage == 2 and o.liq_price > 100_500 * 1.002


def test_size_order_none_when_leverage_impossible():
    assert size_order("LONG", "MARKET", 100_000, 99_990, 101_000, 1000, 1.0, 20, 0.004, 0.2) is None
