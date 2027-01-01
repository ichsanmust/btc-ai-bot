"""AI Perencana dan tembus rentang 24 jam: volume kuat langsung diikuti kode, volume lemah menolak skenario."""
import pytest

from bot.engine import planner
from bot.engine.breakout import Breakout
from bot.models import Trade
from bot.performance import performance_summary
from bot.web.api import trade_dict
from tests.test_ai_runner import PRICE
from tests.test_planner import LONG, Q, SHORT, T0, activity, ask, c15, enter, plan, rig, rows  # noqa: F401 (fixture)
from tests.test_spike_entry import A, go as spike_go, spike


def broke(side="LONG", ts=T0, volume=3.0, atr=A):
    return Breakout(side, ts, PRICE, volume, atr)


async def go(rig, side="LONG", ts=T0, price=PRICE, **kw):
    r, broker, *_, market = rig
    market.broke = broke(side, ts, **kw)
    await r.on_tick(price, ts + 7)
    await r.on_15m_close([], ts + 8, price)
    return broker.active_trade()


@pytest.mark.parametrize("side, d", [("LONG", 1), ("SHORT", -1)])
async def test_a_strong_breakout_is_followed_without_the_ai(rig, side, d):
    r, _, ag, pm, notifier, *_ = rig
    t = await go(rig, side)
    assert (t.category, t.side, t.order_type, t.status) == ("VOLUME", side, "MARKET", "OPEN")
    assert t.sl_initial == pytest.approx(PRICE - d * 2 * A) and t.tp is None and t.trail_active
    assert t.max_hold_hours == 72 and t.risk_usdt == pytest.approx(10.0) and trade_dict(t)["tp_initial"] is None
    assert ag.calls == [] and pm.calls == []
    assert any("tembus" in x and "TP: trailing" in x for x in notifier.sent)


@pytest.mark.parametrize("kw", [{"volume": 2.49}, {"atr": 0.0}])
async def test_weak_volume_or_no_atr_opens_nothing(rig, kw):
    assert await go(rig, **kw) is None


async def test_it_is_trailed_and_left_alone_like_a_spike(rig):
    r, broker, ag, pm, *_ = rig
    t = await go(rig)
    await r.on_tick(PRICE + 3000, T0 + 400)
    await r.on_5m_trail(T0 + 600)
    assert broker.active_trade().sl_current == pytest.approx(PRICE + 3000 - 2 * (t.fill_price - t.sl_initial))
    await r.on_tick(PRICE + 2000, T0 + 700)  # gerak darurat
    await r.on_hour_trail(T0 + 3600)
    await r.on_15m_close([], T0 + Q + 8, PRICE + 2000)
    assert pm.calls == [] and ag.calls == [] and broker.active_trade().category == "VOLUME"


async def test_a_spike_on_the_same_candle_is_recorded_as_a_spike(rig):
    *_, market = rig
    market.broke = broke()
    assert (await spike_go(rig)).category == "SPIKE"


async def test_one_entry_per_side_in_four_hours_together_with_spikes(rig):
    r, *_ = rig
    t = await go(rig)
    await r.on_tick(t.sl_initial - 1, T0 + 60)
    assert await go(rig, ts=T0 + Q) is None
    assert await spike_go(rig, ts=T0 + 2 * Q) is None  # arah ini sudah dimasuki
    assert (await go(rig, ts=T0 + 16 * Q)).category == "VOLUME"


async def test_after_a_spike_the_same_side_waits_four_hours(rig):
    r, *_ = rig
    t = await spike_go(rig)
    await r.on_tick(t.sl_initial - 1, T0 + 60)
    assert await go(rig, ts=T0 + Q) is None


async def test_an_open_position_is_not_reversed_but_a_later_spike_still_does(rig):
    r, broker, _, pm, *_ = rig
    old = await enter(rig, SHORT)
    assert (await go(rig, ts=T0 + 2 * Q, price=old.fill_price)).id == old.id and len(pm.calls) == 1
    t = await spike_go(rig, ts=T0 + 3 * Q, price=old.fill_price)
    assert (t.category, t.side) == ("SPIKE", "LONG")


async def test_a_signal_skipped_for_a_position_is_not_chased_later(rig):
    r, broker, *_ = rig
    old = await enter(rig)
    await go(rig, ts=T0 + 2 * Q)
    broker.close(old.id, PRICE, T0 + 2 * Q + 60)
    assert await go(rig, ts=T0 + 3 * Q) is None


async def test_not_against_a_recent_spike(rig):
    r, broker, *_, hub, market = rig
    market.spiked = spike("DOWN", T0 - Q)
    assert await go(rig) is None
    assert any("melonjak" in d["text"] and "ditolak" in d["text"] for d in activity(hub))


async def test_late_or_switched_off(rig):
    from bot.settings_store import save_settings
    r, broker, *_, market = rig
    market.broke = broke()
    await r.on_tick(PRICE, T0 + 200)
    await r.on_15m_close([], T0 + 201, PRICE)
    assert broker.active_trade() is None
    with r.session_factory() as s:
        save_settings(s, {"planner_enabled": False})
    assert await go(rig, ts=T0 + 20 * Q) is None


async def confirm(rig, sc, broken):
    """Plan, touch the zone, confirm at T0 + Q while the market reports `broken`."""
    r, broker, *_, market = rig
    long = sc["side"] == "LONG"
    await ask(rig, plan(sc))
    await r.on_tick(99_700.0 if long else 100_700.0, T0 + 60)
    close = 100_050.0 if long else 100_350.0
    await r.on_tick(close, T0 + Q)
    market.broke = broken
    rig[2].answers.append(plan(action="NONE"))
    await r.on_15m_close(c15(T0 + Q + 8, low=close - 40, high=close + 40, close=close), T0 + Q + 8, close)
    return broker.active_trade()


@pytest.mark.parametrize("sc", [LONG, SHORT])
async def test_a_scenario_that_breaks_out_on_weak_volume_is_refused(rig, sc):
    r, _, ag, *_, hub, _ = rig
    assert await confirm(rig, sc, broke(sc["side"], T0 + Q, 1.2)) is None
    assert [(x.state, x.end_reason) for x in rows(r)] == [("REJECTED", "breakout_weak_volume")]
    text = next(d["text"] for d in activity(hub) if "ditolak" in d["text"])
    assert "1.20" in text and "2.5" in text
    assert len(ag.calls) == 2  # rencana baru diminta di candle yang sama


@pytest.mark.parametrize("broken", [None, broke("SHORT", T0 + Q, 1.0)])
async def test_a_pullback_or_missing_data_still_enters(rig, broken):
    t = await confirm(rig, LONG, broken)
    assert t.category == "PLAN"


async def test_a_strong_breakout_that_may_not_be_followed_again_still_confirms_a_scenario(rig):
    r, *_ = rig
    first = await go(rig, ts=T0 - 4 * Q)
    await r.on_tick(first.sl_initial - 1, T0 - 3 * Q)
    assert (await confirm(rig, LONG, broke(ts=T0 + Q))).category == "PLAN"


async def test_results_are_shown_apart(rig):
    r, *_ = rig
    t = await go(rig)
    await r.on_tick(t.sl_initial - 1, T0 + 60)
    with r.session_factory() as s:
        assert s.get(Trade, t.id).category == "VOLUME"
        rep = performance_summary(s, None)["planner"]["report"]
    assert rep["volume"]["trades"] == 1 and rep["volume"]["avg_r_mexc"] < -1
    assert rep["spike"]["trades"] == 0 and rep["trades"] == 0 and rep["total_r"] < -1


async def test_a_failed_cooldown_write_does_not_hide_the_position(rig, monkeypatch):
    r, _, ag, _, notifier, *_ = rig
    await ask(rig, plan(LONG))
    real, sent = planner.set_state, len(notifier.sent)

    def broken(s, key, value):
        if key == planner.SPIKES_SEEN:
            raise RuntimeError("db")
        real(s, key, value)
    monkeypatch.setattr(planner, "set_state", broken)
    t = await go(rig, ts=T0 + Q)
    assert t.category == "VOLUME" and any("tembus" in x for x in notifier.sent[sent:])
    assert r.scenarios == [] and [x.state for x in rows(r)] == ["REPLACED"]
