import pytest
from pydantic import ValidationError

from bot.ai.schemas import EntryDecision, ManageDecision, PlanDecision, PlannerManageDecision


def test_numeric_strings_with_commas():
    d = EntryDecision.model_validate({"action": "LONG", "entry": "101,250.5", "stop_loss": "100,000",
                                      "take_profit": "103,000", "reason": "x"})
    assert d.entry == 101250.5 and d.stop_loss == 100000.0 and d.take_profit == 103000.0


def test_entry_requires_levels_unless_no_trade():
    assert EntryDecision.model_validate({"action": "NO_TRADE", "reason": "x"}).entry is None
    with pytest.raises(ValidationError):
        EntryDecision.model_validate({"action": "SHORT", "entry": 1, "stop_loss": 2, "reason": "x"})


@pytest.mark.parametrize("reverse", [{}, "SHORT", {"action": "SHORT", "entry": None},
                                     {"action": "SHORT", "entry": 100, "stop_loss": float("nan"), "take_profit": 98},
                                     {"action": "SHORT", "entry": 100, "stop_loss": 101, "take_profit": 98}])
@pytest.mark.parametrize("action", ["CLOSE_NOW", "HOLD"])
def test_reverse_never_blocks_a_decision(action, reverse):
    """FLIP mati sejak 26 Des: isi `reverse`, rusak atau tidak, tidak boleh membatalkan perintah tutup."""
    d = ManageDecision.model_validate({"action": action, "reverse": reverse, "reason": "x"})
    assert d.action == action and "reverse" not in d.model_dump()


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


SC = {"side": "long", "zone_low": "99,000", "zone_high": 99_500, "confirm_price": 99_700, "stop_loss": 98_500,
      "take_profit": 102_000, "invalid_price": 98_700, "reason": "x"}


@pytest.mark.parametrize("n,ok", [(0, False), (1, True), (2, True), (3, False)])
def test_replace_needs_one_or_two_scenarios(n, ok):
    data = {"action": " replace ", "scenarios": [SC] * n, "reason": "x"}
    if ok:
        d = PlanDecision.model_validate(data)
        assert d.action == "REPLACE" and len(d.scenarios) == n
        assert (d.scenarios[0].side, d.scenarios[0].zone_low) == ("LONG", 99_000.0)
    else:
        with pytest.raises(ValidationError):
            PlanDecision.model_validate(data)


@pytest.mark.parametrize("action", ["KEEP", "NONE"])
@pytest.mark.parametrize("scenarios", [None, [], [SC], [{"side": "LONG"}], "rusak"])
def test_keep_and_none_ignore_the_list(action, scenarios):
    assert PlanDecision.model_validate({"action": action, "scenarios": scenarios, "reason": "x"}).scenarios == []
    assert PlanDecision.model_validate({"action": action}).scenarios == []


@pytest.mark.parametrize("bad", [{"zone_low": None}, {"stop_loss": 0}, {"take_profit": float("nan")}, {"side": "BOTH"}])
def test_replace_with_a_broken_scenario_is_invalid(bad):
    with pytest.raises(ValidationError):
        PlanDecision.model_validate({"action": "REPLACE", "scenarios": [SC | bad]})


def test_only_the_planner_may_add():
    assert PlannerManageDecision.model_validate({"action": "add", "reason": "x"}).action == "ADD"
    with pytest.raises(ValidationError):
        ManageDecision.model_validate({"action": "ADD", "reason": "x"})
    with pytest.raises(ValidationError):  # aturan lama tetap berlaku
        PlannerManageDecision.model_validate({"action": "TIGHTEN_SL"})
