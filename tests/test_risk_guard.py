import pytest

from bot.risk_guard import (
    EntryProposal,
    check_entry,
    check_release_tp,
    check_tighten_sl,
    release_lock_sl,
)
from bot.settings_store import BotSettings

S = BotSettings()


def test_market_entry_sized_at_one_percent():
    r = check_entry(EntryProposal("LONG", 100_020, 99_500, 101_400), 100_000, 500, 1000, S, 0.004, 0.2)
    assert r.ok and r.order.order_type == "MARKET"
    assert r.order.entry == 100_000
    assert r.order.risk_usdt == pytest.approx(10.0) and r.order.qty == pytest.approx(10.0 / 500)


def test_limit_when_entry_far():
    r = check_entry(EntryProposal("LONG", 99_800, 99_300, 100_800), 100_000, 500, 1000, S, 0.004, 0.2)
    assert r.ok and r.order.order_type == "LIMIT" and r.order.entry == 99_800


def test_rejects_sl_wrong_side():
    assert check_entry(EntryProposal("LONG", 100_000, 100_400, 101_000), 100_000, 500, 1000, S, 0.004, 0.2).reason == "sl_wrong_side"


def test_rejects_tp_wrong_side():
    assert check_entry(EntryProposal("SHORT", 100_000, 100_500, 100_200), 100_000, 500, 1000, S, 0.004, 0.2).reason == "tp_wrong_side"


def test_rejects_limit_wrong_side():
    r = check_entry(EntryProposal("LONG", 100_800, 100_300, 102_000), 100_000, 500, 1000, S, 0.004, 0.2)
    assert r.reason == "limit_wrong_side"


@pytest.mark.parametrize("sl,reason", [(99_800, "sl_too_close"), (98_000, "sl_too_far")])
def test_sl_distance_bounds(sl, reason):
    assert check_entry(EntryProposal("LONG", 100_000, sl, 104_000), 100_000, 500, 1000, S, 0.004, 0.2).reason == reason


def test_rr_too_low():
    assert check_entry(EntryProposal("LONG", 100_000, 99_500, 100_600), 100_000, 500, 1000, S, 0.004, 0.2).reason == "rr_too_low"


@pytest.mark.parametrize("entry,sl,tp", [(46795.1, 47184.26, 46211.36), (46719.0, 47110.0, 46133.0)])
def test_rr_at_limit_passes_despite_rounding(entry, sl, tp):
    # real SHORT signals rejected on 15 Dec: R:R 1.4999999 and 1.4987 against min 1.5
    assert check_entry(EntryProposal("SHORT", entry, sl, tp), entry, 300, 1000, S, 0.004, 0.2).ok


def test_rr_clearly_below_limit_still_rejected():
    r = check_entry(EntryProposal("SHORT", 46719.0, 47110.0, 46150.0), 46719.0, 300, 1000, S, 0.004, 0.2)
    assert r.reason == "rr_too_low"


def test_leverage_impossible_reason():
    s = BotSettings(max_leverage=1)
    r = check_entry(EntryProposal("LONG", 100_000, 99_500, 101_400), 100_000, 500, 1000, s, 0.004, 0.2)
    assert r.reason == "leverage_impossible"


def test_tighten_rules():
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, 98_500, 100_500, 500, False) == "not_tighter"
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, 100_100, 101_500, 500, False) == "bep_zone"
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, 100_100, 101_500, 500, True) is None
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, 100_400, 101_500, 500, False) is None
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, 101_400, 101_500, 500, True) == "too_close_to_price"


def test_tighten_wrong_side_and_short():
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, 101_600, 101_500, 500, True) == "wrong_side"
    assert check_tighten_sl("SHORT", 100_000, 101_000, 101_000, 101_500, 99_000, 500, False) == "not_tighter"
    assert check_tighten_sl("SHORT", 100_000, 101_000, 101_000, 99_600, 98_500, 500, False) is None


def test_release_tp_rules():
    assert check_release_tp("LONG", 100_000, 99_000, 101_400, False) == "not_enough_profit"
    assert check_release_tp("LONG", 100_000, 99_000, 101_600, False) is None
    assert check_release_tp("LONG", 100_000, 99_000, 101_600, True) == "already_released"
    assert release_lock_sl("LONG", 100_000, 99_000, 99_000) == 101_000
    assert release_lock_sl("SHORT", 100_000, 101_000, 99_500) == 99_000


NAN, INF = float("nan"), float("inf")


@pytest.mark.parametrize("entry,sl,tp", [
    (NAN, 99_500, 101_400), (100_000, NAN, 101_400), (100_000, 99_500, NAN),
    (INF, 99_500, 101_400), (100_000, -INF, 101_400), (100_000, 99_500, INF),
])
def test_entry_rejects_non_finite(entry, sl, tp):
    r = check_entry(EntryProposal("LONG", entry, sl, tp), 100_000, 500, 1000, S, 0.004, 0.2)
    assert not r.ok and r.reason == "invalid_number"


@pytest.mark.parametrize("price,atr", [(NAN, 500), (100_000, NAN), (INF, 500)])
def test_entry_rejects_non_finite_market(price, atr):
    r = check_entry(EntryProposal("LONG", 100_000, 99_500, 101_400), price, atr, 1000, S, 0.004, 0.2)
    assert not r.ok and r.reason == "invalid_number"


@pytest.mark.parametrize("new_sl", [NAN, INF, -INF])
def test_tighten_rejects_non_finite(new_sl):
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, new_sl, 101_500, 500, True) == "invalid_number"
    assert check_tighten_sl("SHORT", 100_000, 101_000, 101_000, new_sl, 98_500, 500, True) == "invalid_number"


@pytest.mark.parametrize("price", [NAN, INF])
def test_release_tp_rejects_non_finite(price):
    assert check_release_tp("LONG", 100_000, 99_000, price, False) == "invalid_number"
