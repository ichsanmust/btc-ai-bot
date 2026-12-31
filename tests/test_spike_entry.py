"""AI Perencana ikut lonjakan: kode masuk market, tanpa TP, keluar lewat trailing stop. AI tidak dipanggil."""
import pytest

from bot.broker import PaperBroker
from bot.engine import planner as pl
from bot.engine.spike import RecentSpike
from bot.models import Account, Trade
from bot.performance import performance_summary
from bot.settings_store import save_settings
from bot.web.api import trade_dict
from tests.test_ai_runner import PRICE
from tests.test_planner import LONG, Q, SHORT, T0, ask, c15, enter, plan, rig, rows  # noqa: F401 (fixture)

A = 400.0  # ATR sebelum lonjakan


def spike(side="UP", ts=T0):
    return RecentSpike(side, ts, A)


async def go(rig, side="UP", ts=T0, price=PRICE):
    r, broker, *_, market = rig
    market.spiked = spike(side, ts)
    await r.on_tick(price, ts + 7)
    await r.on_15m_close([], ts + 8, price)
    return broker.active_trade()


@pytest.mark.parametrize("side, want, d", [("UP", "LONG", 1), ("DOWN", "SHORT", -1)])
async def test_a_spike_is_followed_at_once(rig, side, want, d):
    r, _, ag, pm, notifier, _, _ = rig
    t = await go(rig, side)
    assert (t.category, t.side, t.order_type, t.status) == ("SPIKE", want, "MARKET", "OPEN")
    assert t.sl_initial == pytest.approx(PRICE - d * 2 * A) and t.tp is None and t.trail_active
    assert t.max_hold_hours == 72 and t.risk_usdt == pytest.approx(10.0)
    assert ag.calls == [] and pm.calls == []
    assert any("ikut lonjakan" in x and "TP: trailing" in x for x in notifier.sent)


async def test_stop_follows_the_best_price_at_four_atr(rig):
    r, broker, *_ = rig
    t = await go(rig)
    risk = t.fill_price - t.sl_initial
    await r.on_5m_trail(T0 + 300)
    assert broker.active_trade().sl_current == t.sl_initial  # belum cukup jauh untuk menggeser SL
    await r.on_tick(PRICE + 3000, T0 + 400)
    await r.on_5m_trail(T0 + 600)
    assert broker.active_trade().sl_current == pytest.approx(PRICE + 3000 - 2 * risk)
    await r.on_tick(PRICE + 2500, T0 + 700)
    await r.on_5m_trail(T0 + 900)
    assert broker.active_trade().sl_current == pytest.approx(PRICE + 3000 - 2 * risk)  # tidak dilonggarkan
    await r.on_tick(PRICE + 1300, T0 + 1000)
    assert broker.active_trade() is None
    with r.session_factory() as s:
        closed = s.get(Trade, t.id)
        assert closed.exit_reason == "TRAIL" and closed.r_multiple > 1


async def test_first_stop_is_a_plain_stop_loss(rig):
    r, *_ = rig
    t = await go(rig)
    await r.on_tick(t.sl_initial - 1, T0 + 60)
    with r.session_factory() as s:
        assert s.get(Trade, t.id).exit_reason == "SL"


async def test_the_ai_and_the_usual_trailing_leave_it_alone(rig):
    r, broker, ag, pm, *_ = rig
    t = await go(rig)
    await r.on_tick(PRICE + 1000, T0 + 60)
    await r.on_tick(PRICE - 600, T0 + 120)  # gerak darurat dan dekat SL
    await r.on_hour_trail(T0 + 3600)
    await r.on_15m_close([], T0 + Q + 8, PRICE - 600)
    assert pm.calls == [] and ag.calls == [] and broker.active_trade().sl_current == t.sl_initial


async def test_a_planned_trade_is_not_trailed_every_5_minutes(rig):
    r, broker, *_ = rig
    t = await enter(rig)
    await r.on_5m_trail(T0 + 2 * Q)
    assert broker.active_trade().sl_current == t.sl_current


async def test_one_entry_per_side_in_four_hours(rig):
    r, broker, ag, *_ = rig
    t = await go(rig)
    await r.on_tick(t.sl_initial - 1, T0 + 60)
    assert await go(rig, ts=T0 + Q) is None  # lonjakan yang sama masih terbaca di candle berikutnya
    assert (await go(rig, "DOWN", ts=T0 + 2 * Q)).side == "SHORT"
    await r.on_tick(PRICE + 900, T0 + 3 * Q)
    assert (await go(rig, ts=T0 + 16 * Q)).side == "LONG"


async def test_an_older_spike_is_not_chased(rig):
    r, broker, *_, market = rig
    market.spiked = spike(ts=T0 - Q)
    await r.on_15m_close([], T0 + 8, PRICE)
    assert broker.active_trade() is None


async def test_a_late_check_does_not_chase_the_spike(rig):
    """After a restart the 15m close can be checked minutes later, when the move may be over."""
    r, broker, *_, market = rig
    market.spiked = spike()
    await r.on_tick(PRICE - 1800, T0 + 840)
    await r.on_15m_close([], T0 + 841, PRICE - 1800)
    assert broker.active_trade() is None


async def test_a_spike_in_the_direction_of_the_position_is_skipped_for_good(rig):
    r, broker, _, pm, *_ = rig
    t = await enter(rig)
    assert (await go(rig, ts=T0 + 2 * Q)).id == t.id and len(pm.calls) == 1
    broker.close(t.id, PRICE, T0 + 2 * Q + 60)
    assert await go(rig, ts=T0 + 3 * Q) is None


@pytest.mark.parametrize("sc, side, want", [(SHORT, "UP", "LONG"), (LONG, "DOWN", "SHORT")])
async def test_a_position_against_the_spike_is_closed_and_reversed(rig, sc, side, want):
    r, broker, ag, pm, notifier, *_ = rig
    old = await enter(rig, sc)
    asked, sent = len(ag.calls), len(notifier.sent)
    t = await go(rig, side, ts=T0 + 2 * Q, price=old.fill_price)
    assert (t.category, t.side) == ("SPIKE", want) and t.id != old.id
    with r.session_factory() as s:
        closed = s.get(Trade, old.id)
        assert closed.status == "CLOSED" and closed.exit_reason == "SPIKE_FLIP" and closed.closed_ts == t.filled_ts
        assert t.risk_usdt == pytest.approx(s.get(Account, "AIP").balance * 0.01)  # ukuran dari saldo sesudah ditutup
    assert pm.calls == [] and len(ag.calls) == asked
    assert "ditutup, melawan lonjakan" in notifier.sent[sent] and "ikut lonjakan" in notifier.sent[sent + 1]


async def test_a_spike_trade_is_reversed_by_the_opposite_spike(rig):
    first = await go(rig)
    t = await go(rig, "DOWN", ts=T0 + 2 * Q)
    assert t.id != first.id and (t.category, t.side) == ("SPIKE", "SHORT")


async def test_no_reversal_when_a_new_entry_is_not_allowed(rig):
    """The daily limit is used up: the old position stays and is still managed."""
    r, broker, _, pm, *_ = rig
    old = await enter(rig, SHORT)
    with r.session_factory() as s:
        save_settings(s, {"planner_max_entries": 1})
    assert (await go(rig, ts=T0 + 2 * Q, price=old.fill_price)).id == old.id and len(pm.calls) == 1


async def test_no_reversal_when_the_check_is_late_or_the_bot_is_off(rig):
    r, broker, *_, market = rig
    old = await enter(rig, SHORT)
    market.spiked = spike(ts=T0 + 2 * Q)
    await r.on_tick(old.fill_price, T0 + 2 * Q + 600)
    await r.on_15m_close([], T0 + 2 * Q + 601, old.fill_price)
    assert broker.active_trade().id == old.id
    with r.session_factory() as s:
        save_settings(s, {"planner_enabled": False})
    assert (await go(rig, ts=T0 + 30 * Q, price=old.fill_price)).id == old.id


async def test_a_loss_that_reaches_a_limit_closes_without_a_new_entry(rig):
    r, broker, ag, pm, notifier, *_ = rig
    old = await enter(rig, SHORT)
    with r.session_factory() as s:
        save_settings(s, {"planner_max_losing_streak": 1})
    assert await go(rig, ts=T0 + 2 * Q, price=old.fill_price + 200) is None
    with r.session_factory() as s:
        assert s.get(Trade, old.id).exit_reason == "SPIKE_FLIP" and s.query(Trade).count() == 1
    assert any("ditutup, melawan lonjakan" in x for x in notifier.sent)


async def test_waiting_scenarios_are_replaced(rig):
    r, broker, *_ = rig
    await ask(rig, plan(LONG, SHORT))
    t = await go(rig, ts=T0 + Q)
    assert t.category == "SPIKE" and r.scenarios == []
    assert {x.side: x.state for x in rows(r)} == {"LONG": "REPLACED", "SHORT": "REJECTED"}


async def test_limits_still_hold(rig, monkeypatch):
    r, broker, *_ = rig
    monkeypatch.setattr(pl, "STOP_TOTAL_R", 0.0)  # total 0R sudah mencapai batas
    assert await go(rig) is None


async def test_switched_off_means_no_entry(rig):
    r, broker, *_ = rig
    with r.session_factory() as s:
        save_settings(s, {"planner_enabled": False})
    assert await go(rig) is None


async def test_results_are_shown_apart_and_without_a_tp(rig):
    r, *_ = rig
    t = await go(rig)
    assert trade_dict(t)["tp_initial"] is None
    await r.on_tick(t.sl_initial - 1, T0 + 60)
    with r.session_factory() as s:
        rep = performance_summary(s, None)["planner"]["report"]
    assert rep["spike"]["trades"] == 1 and rep["spike"]["avg_r_mexc"] < -1
    assert rep["trades"] == 0 and rep["avg_r_mexc"] is None  # rapor menilai skenario AI saja
    assert rep["total_r"] < -1  # batas berhenti tetap menghitung semuanya


async def test_spike_trades_are_not_shown_to_the_planning_ai(rig):
    r, _, ag, *_ = rig
    t = await go(rig)
    await r.on_tick(t.sl_initial - 1, T0 + 60)
    await ask(rig, plan(LONG), now=T0 + 3608)
    assert ag.calls[-1]["status"]["recent_by_side"] == {"LONG": [], "SHORT": []}


async def test_review_reminder_counts_planned_trades_only(rig, monkeypatch):
    r, _, _, _, notifier, *_ = rig
    monkeypatch.setattr(pl, "REVIEW_TRADES", 1)
    t = await go(rig)
    await r.on_tick(t.sl_initial - 1, T0 + 60)
    await r._milestones(T0 + 120)
    assert not any("Saatnya menilai" in x for x in notifier.sent)
