import pytest

from bot.daily_brake import DayState, brakes_block, load_day_state, reset_brakes
from bot.models import Account, Trade
from bot.settings_store import BotSettings, current_period, get_state, set_state, start_new_period
from bot.timeutil import wib_day_start

NOW = 1_797_000_000
DAY0 = wib_day_start(NOW)


def brakes_block_code(result):
    return None if result is None else result[0]


def add_trade(session, created, status="CLOSED", closed=None, r=None, pnl=0.0, reason=None, account="AI"):
    session.add(Trade(
        period_id=current_period(session).id, account=account, category="FIRST", side="LONG",
        order_type="MARKET", status=status, entry_price=100.0, sl_initial=99.0, sl_current=99.0,
        tp_initial=102.0, qty=1.0, qty_open=0.0, leverage=5, liq_price=80.0, risk_usdt=10.0,
        max_hold_hours=24, created_ts=created, closed_ts=closed, r_multiple=r,
        realized_pnl_usdt=pnl, exit_reason=reason,
    ))
    session.commit()


def test_brakes_reasons():
    s = BotSettings()
    ok = DayState(entries=0, losing_streak=0, realized_pnl_usdt=0.0, start_equity=1000.0, last_sl_ts=None)
    assert brakes_block(ok, s, NOW, "FIRST") is None
    assert brakes_block_code(brakes_block(DayState(5, 0, 0.0, 1000.0, None), s, NOW, "FIRST")) == "max_entries"
    assert brakes_block_code(brakes_block(DayState(1, 3, 0.0, 1000.0, None), s, NOW, "FIRST")) == "losing_streak"
    assert brakes_block_code(brakes_block(DayState(1, 0, -50.0, 1000.0, None), s, NOW, "FIRST")) == "daily_loss"
    assert brakes_block(DayState(1, 0, -49.9, 1000.0, None), s, NOW, "FIRST") is None
    cool = DayState(1, 0, 0.0, 1000.0, NOW - 60 * 60)
    assert brakes_block_code(brakes_block(cool, s, NOW, "FIRST")) == "sl_cooldown"
    assert brakes_block(cool, s, NOW, "REENTRY") is None
    assert brakes_block(DayState(1, 0, 0.0, 1000.0, NOW - 120 * 60), s, NOW, "FIRST") is None


def test_brakes_detail():
    s = BotSettings()
    assert brakes_block(DayState(5, 0, 0.0, 1000.0, None), s, NOW, "FIRST") == (
        "max_entries", {"entries": 5, "max": 5})
    assert brakes_block(DayState(1, 3, 0.0, 1000.0, None), s, NOW, "FIRST") == (
        "losing_streak", {"streak": 3, "max": 3})
    code, d = brakes_block(DayState(1, 0, -50.0, 1000.0, None), s, NOW, "FIRST")
    assert code == "daily_loss" and d == {"pnl_pct": pytest.approx(-5.0), "max_pct": 5.0}
    assert brakes_block(DayState(1, 0, 0.0, 1000.0, NOW - 60 * 60), s, NOW, "FIRST") == (
        "sl_cooldown", {"remaining_s": 3600, "cooldown_min": 120})


def test_day_state_counts_and_streak(session):
    session.get(Account, "AI").balance = 1010.0
    t0 = DAY0 + 100
    add_trade(session, t0 - 1000, closed=t0 - 500, r=-1.0, pnl=-10.0, reason="SL")  # yesterday
    add_trade(session, t0, closed=t0 + 10, r=2.0, pnl=20.0, reason="TP")
    add_trade(session, t0 + 20, closed=t0 + 30, r=-1.0, pnl=-10.0, reason="SL")
    add_trade(session, t0 + 40, closed=t0 + 50, r=-0.5, pnl=-5.0, reason="TIME")
    add_trade(session, t0 + 60, status="EXPIRED")
    add_trade(session, t0 + 70, status="OPEN")
    add_trade(session, t0 + 80, closed=t0 + 90, r=-1.0, pnl=-99.0, reason="SL", account="T1")
    d = load_day_state(session, "AI", NOW)
    assert d.entries == 5
    assert d.losing_streak == 2
    assert d.realized_pnl_usdt == 5.0
    assert d.start_equity == 1005.0
    assert d.last_sl_ts == t0 + 30


def test_streak_stops_at_non_negative(session):
    t0 = DAY0 + 100
    add_trade(session, t0, closed=t0 + 10, r=-1.0, pnl=-10.0, reason="SL")
    add_trade(session, t0 + 20, closed=t0 + 30, r=0.0, pnl=0.0, reason="BE")
    assert load_day_state(session, "AI", NOW).losing_streak == 0


def test_day_state_resets_at_wib_midnight(session):
    midnight = 1_797_008_000 // 86400 * 86400 + 17 * 3600  # 17:00 UTC
    t = midnight - 60  # 16:59 UTC
    add_trade(session, t - 100, closed=t, r=-1.0, pnl=-10.0, reason="SL")
    before = load_day_state(session, "AI", t + 30)
    assert (before.entries, before.losing_streak, before.realized_pnl_usdt) == (1, 1, -10.0)
    after = load_day_state(session, "AI", midnight + 60)
    assert (after.entries, after.losing_streak, after.realized_pnl_usdt) == (0, 0, 0.0)
    assert after.last_sl_ts == t


def test_manual_reset_counts_only_trades_after_reset(session):
    session.get(Account, "AI").balance = 980.0
    t0 = DAY0 + 100
    add_trade(session, t0, closed=t0 + 10, r=-1.0, pnl=-10.0, reason="SL")
    add_trade(session, t0 + 20, closed=t0 + 30, r=-1.0, pnl=-10.0, reason="SL")
    set_state(session, "brakes_notified", {"day": DAY0, "reasons": ["losing_streak"]})
    reset_brakes(session, t0 + 40)
    d = load_day_state(session, "AI", t0 + 50)
    assert (d.entries, d.losing_streak, d.realized_pnl_usdt, d.last_sl_ts) == (0, 0, 0.0, None)
    assert d.start_equity == 980.0
    assert get_state(session, "brake_reset_ts") == t0 + 40
    assert get_state(session, "brakes_notified") is None  # brake notices go out again after a reset
    # Trades after the reset count as usual.
    add_trade(session, t0 + 60, closed=t0 + 70, r=-1.0, pnl=-10.0, reason="SL")
    d = load_day_state(session, "AI", t0 + 80)
    assert (d.entries, d.losing_streak, d.realized_pnl_usdt, d.last_sl_ts) == (1, 1, -10.0, t0 + 70)


def test_reset_from_yesterday_does_not_reach_into_today(session):
    reset_brakes(session, DAY0 - 3600)
    add_trade(session, DAY0 - 1800, closed=DAY0 - 900, r=-1.0, pnl=-10.0, reason="SL")  # after reset, yesterday
    add_trade(session, DAY0 + 100, closed=DAY0 + 200, r=-1.0, pnl=-10.0, reason="SL")
    d = load_day_state(session, "AI", NOW)
    assert (d.entries, d.losing_streak, d.last_sl_ts) == (1, 1, DAY0 + 200)


def test_new_period_resets_brakes(session):
    t0 = DAY0 + 100
    add_trade(session, t0, closed=t0 + 10, r=-1.0, pnl=-10.0, reason="SL")
    start_new_period(session, t0 + 20)
    d = load_day_state(session, "AI", t0 + 30)
    assert (d.entries, d.losing_streak, d.realized_pnl_usdt, d.last_sl_ts) == (0, 0, 0.0, None)


def test_a_stop_loss_that_ended_in_profit_starts_no_cooldown(session):
    add_trade(session, DAY0 + 10, closed=DAY0 + 20, r=-1.0, pnl=-10.0, reason="SL")
    add_trade(session, DAY0 + 30, closed=DAY0 + 40, r=0.7, pnl=7.0, reason="SL")
    assert load_day_state(session, "AI", NOW).last_sl_ts == DAY0 + 20


def test_reset_clears_the_notices_of_every_ai_account(session):
    from bot.daily_brake import reset_brakes
    from bot.settings_store import get_state, set_state

    for key in ("brakes_notified", "brakes_notified_AIP"):
        set_state(session, key, {"day": 1, "reasons": ["max_entries"]})
    reset_brakes(session, 1_797_000_000)
    assert get_state(session, "brakes_notified") is None and get_state(session, "brakes_notified_AIP") is None


def test_reset_of_one_account_leaves_the_other_alone(session):
    t0 = DAY0 + 100
    for account in ("AI", "AIP"):
        add_trade(session, t0, closed=t0 + 10, r=-1.0, pnl=-10.0, reason="SL", account=account)
    for key in ("brakes_notified", "brakes_notified_AIP"):
        set_state(session, key, {"day": DAY0, "reasons": ["max_entries"]})
    streak = lambda account: load_day_state(session, account, t0 + 60).losing_streak  # noqa: E731
    reset_brakes(session, t0 + 20, ("AIP",))
    assert (streak("AI"), streak("AIP")) == (1, 0)
    assert get_state(session, "brakes_notified") and get_state(session, "brakes_notified_AIP") is None
    reset_brakes(session, t0 + 30, ("AI",))
    assert (streak("AI"), streak("AIP")) == (0, 0)
    assert get_state(session, "brake_reset_ts_AIP") == t0 + 20
