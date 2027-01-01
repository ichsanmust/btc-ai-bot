"""Tembus rentang 24 jam: volume kuat langsung diikuti akun Lonjakan, volume lemah menolak skenario AI Perencana."""
import pytest

from bot.engine import follow
from bot.engine.breakout import Breakout
from bot.performance import performance_summary
from bot.web.api import trade_dict
from tests.test_ai_runner import PRICE
from tests.test_planner import LONG, Q, SHORT, T0, activity, ask, c15, enter, plan, rig, rows  # noqa: F401 (fixture)
from tests.test_spike_entry import A, go as spike_go, legacy, save, spike, spk  # noqa: F401 (fixture)


def broke(side="LONG", ts=T0, volume=3.0, atr=A):
    return Breakout(side, ts, PRICE, volume, atr)


async def go(spk, side="LONG", ts=T0, price=PRICE, **kw):  # noqa: F811
    r, broker = spk
    r.market.broke = broke(side, ts, **kw)
    await r.on_tick(price, ts + 7)
    await r.on_15m_close(ts + 8, price)
    return broker.active_trade()


@pytest.mark.parametrize("side, d", [("LONG", 1), ("SHORT", -1)])
async def test_a_strong_breakout_is_followed_without_the_ai(rig, spk, side, d):  # noqa: F811
    t = await go(spk, side)
    assert (t.account, t.category, t.side, t.order_type, t.status) == ("SPK", "VOLUME", side, "MARKET", "OPEN")
    assert t.sl_initial == pytest.approx(PRICE - d * 2 * A) and t.tp is None and t.trail_active
    assert t.max_hold_hours == 72 and t.risk_usdt == pytest.approx(10.0) and trade_dict(t)["tp_initial"] is None
    _, _, ag, pm, notifier, *_ = rig
    assert ag.calls == [] and pm.calls == []
    assert any("tembus" in x and "TP: trailing" in x for x in notifier.sent)


@pytest.mark.parametrize("kw", [{"volume": 2.49}, {"atr": 0.0}])
async def test_weak_volume_or_no_atr_opens_nothing(spk, kw):  # noqa: F811
    assert await go(spk, **kw) is None


async def test_it_is_trailed_like_a_spike(spk):  # noqa: F811
    r, broker = spk
    t = await go(spk)
    await r.on_tick(PRICE + 3000, T0 + 400)
    await r.on_5m_trail(T0 + 600)
    assert broker.active_trade().sl_current == pytest.approx(PRICE + 3000 - 2 * (t.fill_price - t.sl_initial))


async def test_a_spike_on_the_same_candle_is_recorded_as_a_spike(spk):  # noqa: F811
    spk[0].market.broke = broke()
    assert (await spike_go(spk)).category == "SPIKE"


async def test_one_entry_per_side_in_four_hours_together_with_spikes(spk):  # noqa: F811
    r, _ = spk
    t = await go(spk)
    await r.on_tick(t.sl_initial - 1, T0 + 60)
    assert await go(spk, ts=T0 + Q) is None
    assert await spike_go(spk, ts=T0 + 2 * Q) is None  # arah ini sudah dimasuki
    assert (await go(spk, ts=T0 + 16 * Q)).category == "VOLUME"


async def test_after_a_spike_the_same_side_waits_four_hours(spk):  # noqa: F811
    r, _ = spk
    t = await spike_go(spk)
    await r.on_tick(t.sl_initial - 1, T0 + 60)
    assert await go(spk, ts=T0 + Q) is None


async def test_its_own_position_is_not_reversed_but_a_later_spike_still_does(spk):  # noqa: F811
    first = await go(spk, "SHORT")
    assert (await go(spk, ts=T0 + 2 * Q)).id == first.id
    t = await spike_go(spk, ts=T0 + 3 * Q)
    assert (t.category, t.side) == ("SPIKE", "LONG")


async def test_an_opposite_planned_position_stays_open(rig, spk):  # noqa: F811
    old = await enter(rig, SHORT)
    t = await go(spk, ts=T0 + 2 * Q, price=old.fill_price)
    assert t.side == "LONG" and rig[1].active_trade().id == old.id
    assert t.risk_usdt == pytest.approx(5.0, abs=0.3)  # arah apa pun dihitung


async def test_it_waits_for_an_old_spike_trade_of_ai_perencana(rig, spk):  # noqa: F811
    t = legacy(rig)
    assert await go(spk, "SHORT") is None and rig[1].active_trade().id == t.id


async def test_a_signal_skipped_for_a_position_is_not_chased_later(spk):  # noqa: F811
    r, broker = spk
    old = await go(spk)
    await go(spk, "SHORT", ts=T0 + 17 * Q)
    broker.close(old.id, PRICE, T0 + 17 * Q + 60)
    assert await go(spk, "SHORT", ts=T0 + 18 * Q) is None


async def test_not_against_a_recent_spike(rig, spk):  # noqa: F811
    spk[0].market.spiked = spike("DOWN", T0 - Q)
    assert await go(spk) is None
    assert any("melonjak" in d["text"] and "ditolak" in d["text"] for d in activity(rig[5]))


async def test_late_or_switched_off(spk):  # noqa: F811
    r, broker = spk
    r.market.broke = broke()
    await r.on_tick(PRICE, T0 + 200)
    await r.on_15m_close(T0 + 201, PRICE)
    assert broker.active_trade() is None
    save(r, spike_enabled=False)
    assert await go(spk, ts=T0 + 20 * Q) is None


async def test_a_failed_cooldown_write_does_not_hide_the_position(rig, spk, monkeypatch):  # noqa: F811
    real, notifier = follow.set_state, rig[4]

    def broken(s, key, value):
        if key == follow.SPIKES_SEEN:
            raise RuntimeError("db")
        real(s, key, value)
    monkeypatch.setattr(follow, "set_state", broken)
    t = await go(spk)
    assert t.category == "VOLUME" and any("tembus" in x for x in notifier.sent)


async def test_results_are_shown_apart(rig, spk):  # noqa: F811
    r, _ = spk
    for ts, fire in ((T0, go), (T0 + 20 * Q, spike_go)):
        t = await fire(spk, ts=ts)
        await r.on_tick(t.sl_initial - 1, ts + 60)
    with r.session_factory() as s:
        out = performance_summary(s, None)
    rep = out["spike"]["report"]
    assert (rep["trades"], rep["version"], rep["target_trades"]) == (2, 1, 20) and rep["total_r"] < -2
    assert rep["volume"]["trades"] == rep["spike"]["trades"] == 1
    assert rep["volume"]["avg_r_mexc"] < -1 and rep["spike"]["avg_r_mexc"] < -1
    assert out["stats"]["SPK"]["trades"] == 2 and len(out["equity_curve"]["SPK"]) == 2
    assert out["planner"]["report"]["trades"] == 0 and out["planner"]["report"]["total_r"] == 0


# ---- scenarios of AI Perencana that leave the range ------------------------------------------------
async def confirm(rig, sc, broken):  # noqa: F811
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
async def test_a_scenario_that_breaks_out_on_weak_volume_is_refused(rig, sc):  # noqa: F811
    r, _, ag, *_, hub, _ = rig
    assert await confirm(rig, sc, broke(sc["side"], T0 + Q, 1.2)) is None
    assert [(x.state, x.end_reason) for x in rows(r)] == [("REJECTED", "breakout_weak_volume")]
    text = next(d["text"] for d in activity(hub) if "ditolak" in d["text"])
    assert "1.20" in text and "2.5" in text
    assert len(ag.calls) == 2  # rencana baru diminta di candle yang sama


@pytest.mark.parametrize("broken", [None, broke("SHORT", T0 + Q, 1.0), broke("LONG", T0 + Q, 3.0)])
async def test_a_pullback_missing_data_or_a_strong_breakout_still_enters(rig, broken):  # noqa: F811
    assert (await confirm(rig, LONG, broken)).category == "PLAN"
