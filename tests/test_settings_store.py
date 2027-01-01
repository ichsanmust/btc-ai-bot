import pytest

from bot.models import Account, Setting, Trade
from bot.settings_store import (
    PeriodBlocked, current_period, get_state, load_settings, save_settings,
    set_state, start_new_period,
)


def _trade(period_id, account, status):
    return Trade(period_id=period_id, account=account, category="T1", side="LONG",
                 order_type="MARKET", status=status, entry_price=100.0, sl_initial=99.0,
                 sl_current=99.0, tp_initial=102.0, qty=1.0, qty_open=1.0, leverage=5,
                 liq_price=80.0, risk_usdt=10.0, max_hold_hours=24, created_ts=1, ai_reason="")


def test_defaults(session):
    s = load_settings(session)
    assert (s.risk_per_trade_pct, s.max_entries_per_day, s.max_losing_streak, s.max_daily_loss_pct) == (1.0, 5, 3, 5.0)
    assert (s.min_rr, s.max_hold_hours, s.sl_cooldown_minutes, s.reentry_window_minutes, s.max_leverage) == (1.5, 24, 120, 120, 20)


def test_save_reload_and_validation(session):
    assert (load_settings(session).planner_risk_pct, load_settings(session).planner_max_entries, load_settings(session).planner_max_losing_streak) == (1.0, 4, 3)
    save_settings(session, {"max_entries_per_day": 7})
    assert load_settings(session).max_entries_per_day == 7
    with pytest.raises(ValueError, match="risk_per_trade_pct"):
        save_settings(session, {"risk_per_trade_pct": 10})
    with pytest.raises(ValueError):
        save_settings(session, {"foo": 1})
    assert load_settings(session).max_entries_per_day == 7


def test_save_validates_types(session):
    with pytest.raises(ValueError, match="bot_enabled"):
        save_settings(session, {"bot_enabled": "yes"})
    with pytest.raises(ValueError, match="llm_model"):
        save_settings(session, {"llm_model": "x" * 101})
    save_settings(session, {"bot_enabled": False, "llm_model": "m"})
    s = load_settings(session)
    assert s.bot_enabled is False and s.llm_model == "m"


def test_state(session):
    assert get_state(session, "k", 5) == 5
    set_state(session, "k", {"a": 1})
    set_state(session, "k", {"a": 2})
    assert get_state(session, "k") == {"a": 2}


def test_seed_accounts_and_period(session):
    assert {a.name: a.balance for a in session.query(Account)} == {"AI": 1000.0, "T1": 1000.0, "T1L": 1000.0, "AIP": 1000.0, "SPK": 1000.0}
    assert current_period(session).id is not None


@pytest.mark.parametrize("status", ["OPEN", "PENDING"])
def test_new_period_blocked_when_any_open(session, status):
    session.add(_trade(current_period(session).id, "T1", status))
    session.commit()
    with pytest.raises(PeriodBlocked):
        start_new_period(session, 2_000_000_000)


def test_new_period_resets_balances(session):
    old = current_period(session)
    for a in session.query(Account):
        a.balance = 1234.0
    session.add(_trade(old.id, "AI", "CLOSED"))
    save_settings(session, {"paper_start_equity": 500})
    p = start_new_period(session, 2_000_000_000)
    assert p.id > old.id and p.started_ts == 2_000_000_000
    assert current_period(session).id == p.id
    assert {a.name: a.balance for a in session.query(Account)} == {"AI": 500.0, "T1": 500.0, "T1L": 500.0, "AIP": 500.0, "SPK": 500.0}


def test_removed_cycle_setting_left_in_db_is_ignored(session):
    session.add(Setting(key="cycle_alert_telegram", value="true"))
    session.commit()
    assert not hasattr(load_settings(session), "cycle_alert_telegram")


def test_planner_is_off_by_default(session):
    assert load_settings(session).planner_enabled is False
    assert save_settings(session, {"planner_enabled": True}).planner_enabled is True
    with pytest.raises(ValueError):
        save_settings(session, {"planner_enabled": 1})


def test_spike_account_settings(session):
    s = load_settings(session)
    assert (s.spike_enabled, s.spike_risk_pct, s.spike_max_entries, s.spike_max_losing_streak, s.combined_risk_pct) \
        == (False, 1.0, 4, 3, 1.5)
    for bad in ({"spike_enabled": 1}, {"spike_risk_pct": 0.05}, {"spike_risk_pct": 5.1}, {"spike_max_entries": 0},
                {"spike_max_losing_streak": 11}, {"combined_risk_pct": 0.05}, {"combined_risk_pct": 10.5}):
        with pytest.raises(ValueError):
            save_settings(session, bad)


@pytest.mark.parametrize("changes", [{"combined_risk_pct": 0.9}, {"planner_risk_pct": 1.6}, {"spike_risk_pct": 1.6},
                                     {"combined_risk_pct": 2.0, "spike_risk_pct": 2.5}])
def test_combined_risk_may_not_be_below_one_accounts_risk(session, changes):
    with pytest.raises(ValueError, match="combined_risk_pct"):
        save_settings(session, changes)
    assert load_settings(session).combined_risk_pct == 1.5


def test_combined_risk_together_with_the_account(session):
    s = save_settings(session, {"combined_risk_pct": 3.0, "planner_risk_pct": 3.0, "spike_risk_pct": 3})
    assert (s.combined_risk_pct, s.planner_risk_pct, s.spike_risk_pct) == (3.0, 3.0, 3.0)


def test_an_older_risk_above_the_new_limit_does_not_block_other_settings(session):
    """Sebelum batas ini ada, risiko AI Perencana boleh lebih besar dari 1,5%."""
    session.add(Setting(key="planner_risk_pct", value="3.0"))
    session.commit()
    assert save_settings(session, {"min_rr": 2.0}).min_rr == 2.0
    with pytest.raises(ValueError, match="combined_risk_pct"):
        save_settings(session, {"spike_risk_pct": 1.0})
