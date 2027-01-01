"""Batas risiko gabungan AI Perencana dan Lonjakan: hitungannya saja."""
import pytest

from bot.models import Trade
from bot.risk_guard import entry_risk_pct, open_risk_pct


def trade(side="LONG", entry=100.0, sl=98.0, qty=5.0, **kw):
    return Trade(side=side, status="OPEN", fill_price=entry, sl_initial=sl, sl_current=kw.pop("now", sl), qty=qty,
                 qty_open=kw.pop("left", qty), **kw)


@pytest.mark.parametrize("t, want", [
    (None, 0.0),
    (trade(), 1.0),
    (trade("SHORT", sl=102.0), 1.0),
    (trade(now=99.0), 0.5),
    (trade(now=100.0), 0.0),
    (trade(now=101.0), 0.0),
    (trade("SHORT", sl=102.0, now=99.0), 0.0),
    (trade(left=2.5), 0.5),
    (trade(now=101.0, left=7.5, base_price=99.0), 0.0),
])
def test_open_risk_is_the_loss_at_the_current_stop(t, want):
    assert open_risk_pct(t, 1000.0) == pytest.approx(want)


def test_open_risk_of_an_order_that_is_not_filled_uses_its_entry():
    t = trade()
    t.status, t.fill_price, t.entry_price = "PENDING", None, 100.0
    assert open_risk_pct(t, 1000.0) == pytest.approx(1.0)


def test_an_empty_balance_leaves_no_room():
    assert open_risk_pct(trade(), 0.0) == float("inf")


@pytest.mark.parametrize("own, other, limit, want", [
    (1.0, 0.0, 1.5, 1.0), (1.0, 0.5, 1.5, 1.0), (1.0, 1.0, 1.5, 0.5), (1.0, 1.4, 1.5, 0.1), (1.0, 1.41, 1.5, None),
    (1.0, 1.5, 1.5, None), (1.0, 3.0, 1.5, None), (0.3, 1.0, 1.5, 0.3), (3.0, 0.0, 1.5, 1.5), (1.0, 0.2, 0.3, 0.1),
])
def test_a_new_entry_takes_what_is_left(own, other, limit, want):
    assert entry_risk_pct(own, other, limit) == (None if want is None else pytest.approx(want))
