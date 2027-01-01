"""Versi AI Perencana dan Lonjakan: hitungan dan rapor mulai lagi, trade lama tetap tersimpan."""
import pytest

from bot import planner_versions as pv
from bot.daily_brake import load_day_state
from bot.models import Account, PaperPeriod, Trade
from bot.performance import performance_summary
from bot.settings_store import get_state, set_state, start_new_period
from tests.test_performance import NOW, filled_trade
from tests.test_planner import Q, T0, ask, closed, plan, rig  # noqa: F401

DAY = 86400


def test_first_version_covers_everything(session):
    assert pv.starts(session) == [0] and pv.current(session) == (1, 0)


def test_new_version_needs_a_trade_in_the_running_one(session):
    with pytest.raises(pv.VersionEmpty):
        pv.start_new_version(session, NOW)
    filled_trade(session, -1.0, account="AI", created_ts=NOW - 50)  # akun lain tidak dihitung
    with pytest.raises(pv.VersionEmpty):
        pv.start_new_version(session, NOW)
    filled_trade(session, -1.0, account="AIP", category="PLAN", created_ts=NOW - 50)
    assert pv.start_new_version(session, NOW) == 2 and pv.current(session) == (2, NOW)
    with pytest.raises(pv.VersionEmpty):  # tertekan dua kali
        pv.start_new_version(session, NOW + 1)
    assert pv.starts(session) == [0, NOW]


def test_new_version_keeps_trades_balance_daily_brake_and_period(session):
    t = filled_trade(session, -1.0, account="AIP", category="PLAN", created_ts=NOW - 500)
    session.get(Account, "AIP").balance = 933.0
    session.commit()
    before = load_day_state(session, "AIP", NOW)
    pv.start_new_version(session, NOW)
    assert session.get(Trade, t.id).r_multiple == -1.0 and session.get(Account, "AIP").balance == 933.0
    assert load_day_state(session, "AIP", NOW) == before and session.query(PaperPeriod).count() == 1


async def test_the_total_loss_warning_starts_again(rig):  # noqa: F811
    r, _, _, _, notifier, *_ = rig
    with r.session_factory() as s:
        closed(s, -5.0, T0 - 5 * DAY, 2)
    await ask(rig, plan(action="NONE"))
    assert len(notifier.sent) == 1
    with r.session_factory() as s:
        pv.start_new_version(s, T0 + 60)
    assert r._results() == (0, 0.0)
    await ask(rig, plan(action="NONE"), now=T0 + 3608)
    assert len(notifier.sent) == 1
    with r.session_factory() as s:
        start_new_period(s, T0 + 4000)  # periode baru tidak memulai versi baru
        closed(s, -10.0, T0 + 5000)
    await ask(rig, plan(action="NONE"), now=T0 + 7208)
    assert len(notifier.sent) == 2 and "total versi 2 sudah -10.00R" in notifier.sent[1]


async def test_position_opened_before_the_new_version_counts_for_the_old_one(rig):  # noqa: F811
    r, *_ = rig
    with r.session_factory() as s:
        closed(s, -1.0, T0 - 60)
        pv.start_new_version(s, T0)
        closed(s, -2.0, T0 - 30, closed_ts=T0 + 500)
        assert r._results() == (0, 0.0)
        closed(s, 0.5, T0 + 600)
    assert r._results() == (1, 0.5)


async def test_review_reminder_counts_the_running_version(rig):  # noqa: F811
    r, _, _, _, notifier, *_ = rig
    with r.session_factory() as s:
        closed(s, 0.1, T0 - 5 * DAY, 30)
        set_state(s, "planner_review_notified", T0 - DAY)
        pv.start_new_version(s, T0 - 3600)
        assert not get_state(s, "planner_review_notified")
    await ask(rig, plan(action="NONE"))
    assert notifier.sent == []
    with r.session_factory() as s:
        closed(s, 0.2, T0 - 1800, 30)
    await ask(rig, now=T0 + Q + 8)
    assert len(notifier.sent) == 1 and "total versi ini +6.00R" in notifier.sent[0]


def test_report_judges_the_running_version_and_lists_all(session):
    filled_trade(session, 9.0, created_ts=NOW - 400)  # akun AI, sebelum versi 2
    for i in range(10):
        filled_trade(session, -1.0, account="AIP", category="PLAN", created_ts=NOW - 500 + i)
    one = performance_summary(session, None)["planner"]["report"]
    assert one["verdict"] == "few" and (one["version"], one["since"]) == (1, None)
    pv.start_new_version(session, NOW)
    filled_trade(session, 2.0, account="AIP", category="PLAN", created_ts=NOW + 10)
    filled_trade(session, 1.0, account="AIP", category="SPIKE", created_ts=NOW + 20)
    filled_trade(session, 0.5, created_ts=NOW + 30)
    rep = performance_summary(session, None)["planner"]["report"]
    assert (rep["version"], rep["since"], rep["verdict"], rep["trades"], rep["total_r"]) == (2, NOW, "few", 1, 2.0)
    assert rep["peer_trades"] == 1 and rep["new_prompt"] is None
    new, old = rep["versions"]  # terbaru di atas
    assert (new["number"], new["started_ts"], new["trades"], new["total_r"], new["win_rate"]) == (2, NOW, 2, 3.0, 100.0)
    assert (old["number"], old["started_ts"], old["trades"], old["total_r"]) == (1, NOW - 500, 10, -10.0)
    assert old["avg_r_mexc"] < -1.0


def test_each_account_has_its_own_versions(session):
    filled_trade(session, -1.0, account="SPK", category="SPIKE", created_ts=NOW - 50)
    with pytest.raises(pv.VersionEmpty):
        pv.start_new_version(session, NOW)
    set_state(session, pv.warn_key("SPK"), 1)
    set_state(session, pv.warn_key("AIP"), 1)
    assert pv.start_new_version(session, NOW, account="SPK") == 2
    assert pv.current(session, "SPK") == (2, NOW) and pv.current(session) == (1, 0)
    assert get_state(session, pv.warn_key("SPK")) is None and get_state(session, pv.warn_key("AIP")) == 1
    filled_trade(session, 0.5, account="SPK", category="VOLUME", created_ts=NOW + 50)
    assert pv.results(session, "SPK") == (1, 0.5) and pv.results(session) == (0, 0.0)
