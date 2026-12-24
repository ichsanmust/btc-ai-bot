import pytest
from pydantic import ValidationError

from bot.ai.schemas import EntryDecision, ManageDecision


def test_numeric_strings_with_commas():
    d = EntryDecision.model_validate({"action": "LONG", "entry": "101,250.5", "stop_loss": "100,000",
                                      "take_profit": "103,000", "reason": "x"})
    assert d.entry == 101250.5 and d.stop_loss == 100000.0 and d.take_profit == 103000.0


def test_entry_requires_levels_unless_no_trade():
    assert EntryDecision.model_validate({"action": "NO_TRADE", "reason": "x"}).entry is None
    with pytest.raises(ValidationError):
        EntryDecision.model_validate({"action": "SHORT", "entry": 1, "stop_loss": 2, "reason": "x"})


def test_reverse_only_with_close_now():
    rev = {"action": "SHORT", "entry": 100, "stop_loss": 101, "take_profit": 98, "reason": "r"}
    ok = ManageDecision.model_validate({"action": "CLOSE_NOW", "reverse": rev, "reason": "x"})
    assert ok.reverse and ok.reverse.action == "SHORT"
    with pytest.raises(ValidationError):
        ManageDecision.model_validate({"action": "HOLD", "reverse": rev, "reason": "x"})
    no = {"action": "NO_TRADE", "reason": "r"}
    assert ManageDecision.model_validate({"action": "CLOSE_NOW", "reverse": no, "reason": "x"}).reverse is None


def test_tighten_requires_new_sl():
    with pytest.raises(ValidationError):
        ManageDecision.model_validate({"action": "TIGHTEN_SL", "reason": "x"})
    d = ManageDecision.model_validate({"action": "TIGHTEN_SL", "new_stop_loss": "99,500", "reason": "x"})
    assert d.new_stop_loss == 99500.0


def test_release_tp_action_parses():
    assert ManageDecision.model_validate({"action": "RELEASE_TP", "reason": "x"}).action == "RELEASE_TP"


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), "NaN", "Infinity"])
@pytest.mark.parametrize("field", ["entry", "stop_loss", "take_profit"])
def test_entry_rejects_non_finite(field, bad):
    data = {"action": "LONG", "entry": 100_000, "stop_loss": 99_500, "take_profit": 101_500, "reason": "x"}
    data[field] = bad
    with pytest.raises(ValidationError):
        EntryDecision.model_validate(data)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), "NaN", "Infinity"])
def test_manage_rejects_non_finite_new_sl(bad):
    with pytest.raises(ValidationError):
        ManageDecision.model_validate({"action": "TIGHTEN_SL", "new_stop_loss": bad, "reason": "x"})


def test_manage_rejects_non_finite_in_reverse():
    rev = {"action": "SHORT", "entry": 100, "stop_loss": float("nan"), "take_profit": 98, "reason": "r"}
    with pytest.raises(ValidationError):
        ManageDecision.model_validate({"action": "CLOSE_NOW", "reverse": rev, "reason": "x"})


def test_sl_level_cleaned_and_optional():
    base = {"action": "LONG", "entry": 100, "stop_loss": 90, "take_profit": 120}
    assert EntryDecision.model_validate(base).sl_level is None  # ditolak dan dicatat kode, bukan gagal parse
    d = EntryDecision.model_validate(base | {"sl_level": " Asia_Low ", "sl_level_price": "46,883.6"})
    assert (d.sl_level, d.sl_level_price) == ("asia_low", 46883.6)


@pytest.mark.parametrize("junk", ["-", "N/A", "46883.6 (asia)", float("nan"), ["x"], {}])
def test_junk_sl_level_never_fails_the_answer(junk):
    bad = {"sl_level": 1, "sl_level_price": junk}
    d = EntryDecision.model_validate({"action": "NO_TRADE"} | bad)
    assert (d.sl_level, d.sl_level_price) == (None, None)
    rev = {"action": "SHORT", "entry": 100, "stop_loss": 101, "take_profit": 98} | bad
    assert EntryDecision.model_validate(rev).sl_level_price is None
    m = ManageDecision.model_validate({"action": "CLOSE_NOW", "reverse": rev, "reason": "x"})
    assert m.action == "CLOSE_NOW" and m.reverse.action == "SHORT"
