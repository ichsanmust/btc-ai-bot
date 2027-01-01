"""AI Perencana dan Lonjakan berjalan bersamaan: urutan di candle 15 menit, risiko gabungan, dan batas masing-masing."""
import pytest

from bot.models import Trade
from tests.test_ai_runner import PRICE
from tests.test_planner import LONG, Q, SHORT, T0, activity, ask, c15, closed, enter, plan, rig, rows  # noqa: F401
from tests.test_spike_entry import go, save, spike, spk  # noqa: F401 (fixture)
from tests.test_volume_entry import broke


async def both(rig, spk, now, price, candles=()):  # noqa: F811
    """One 15-minute close, in the order of BotRunner."""
    await spk[0].on_tick(price, now - 1)
    await rig[0].on_tick(price, now - 1)
    await spk[0].on_15m_close(now, price)
    await rig[0].on_15m_close(list(candles), now, price)


async def armed(rig, *scenarios):  # noqa: F811
    """Planned at T0, zone touched, confirmed by the candle that closes at T0 + Q at 100.050."""
    await ask(rig, plan(*scenarios))
    await rig[0].on_tick(99_700.0, T0 + 60)
    return c15(T0 + Q + 8, low=100_010.0, high=100_090.0)


async def test_ai_perencana_plans_enters_and_manages_while_lonjakan_has_a_position(rig, spk):  # noqa: F811
    r, aip, ag, pm, *_ = rig
    first = await go(spk, ts=T0 - 8 * Q, price=PRICE)
    t = await enter(rig)
    assert len(ag.calls) == 1 and t.category == "PLAN" and spk[1].active_trade().id == first.id
    await both(rig, spk, T0 + 2 * Q + 8, 100_050.0)
    assert len(pm.calls) == 1 and aip.active_trade().id == t.id


async def test_a_scenario_next_to_lonjakan_gets_what_is_left(rig, spk):  # noqa: F811
    first = await go(spk, ts=T0 - 8 * Q)
    t = await enter(rig)
    assert t.risk_usdt == pytest.approx(5.0, abs=0.3)
    sent = next(x for x in rig[4].sent if x.startswith("AI Perencana LONG"))
    assert "Ukuran dikurangi" in sent and "Lonjakan sedang berisiko 1.0" in sent
    with rig[0].session_factory() as s:
        assert s.get(Trade, t.id).r_multiple is None
    rig[1].close(t.id, t.fill_price - 400, T0 + Q + 60)
    with rig[0].session_factory() as s:  # R dihitung dari risikonya sendiri
        done = s.get(Trade, t.id)
        assert done.r_multiple == pytest.approx(done.realized_pnl_usdt / done.risk_usdt) and done.r_multiple < -0.4
    assert first.id == spk[1].active_trade().id


async def test_full_size_again_once_the_lonjakan_stop_is_at_its_entry(rig, spk):  # noqa: F811
    first = await go(spk, ts=T0 - 8 * Q, price=99_000.0)
    spk[1].set_sl(first.id, first.fill_price, T0 - 7 * Q, "Trailing Stop")
    assert (await enter(rig)).risk_usdt == pytest.approx(10.0)


async def test_no_room_left_ends_the_scenario(rig, spk):  # noqa: F811
    save(rig[0], combined_risk_pct=1.0)
    await go(spk, ts=T0 - 8 * Q)
    candles = await armed(rig, LONG)
    await both(rig, spk, T0 + Q + 8, 100_050.0, candles)
    assert rig[1].active_trade() is None and [(x.state, x.end_reason) for x in rows(rig[0])] == [("REJECTED", "combined_risk")]
    assert any("Lonjakan sedang berisiko" in d["text"] for d in activity(rig[5]))


@pytest.mark.parametrize("signal", ["spike", "volume"])
async def test_one_candle_does_not_buy_the_same_move_twice(rig, spk, signal):  # noqa: F811
    r, aip, ag, *_, market = rig
    candles = await armed(rig, LONG)
    if signal == "spike":
        market.spiked = spike(ts=T0 + Q)
    else:
        market.broke = broke(ts=T0 + Q)
    ag.answers.append(plan(action="NONE"))
    await both(rig, spk, T0 + Q + 8, 100_050.0, candles)
    assert spk[1].active_trade().side == "LONG" and aip.active_trade() is None
    assert [(x.state, x.end_reason) for x in rows(r)] == [("REJECTED", "spike_same_candle")]
    assert len(ag.calls) == 2  # rencana baru diminta di candle yang sama


async def test_a_restart_between_the_two_checks_changes_nothing(rig, spk):  # noqa: F811
    """Lonjakan entered, then the bot stopped before AI Perencana looked at the same candle."""
    r, aip, *_, market = rig
    candles = await armed(rig, LONG)
    market.spiked = spike(ts=T0 + Q)
    await spk[0].on_tick(100_050.0, T0 + Q + 7)
    await spk[0].on_15m_close(T0 + Q + 8, 100_050.0)
    r.scenarios = []
    r.restore_scenarios()
    assert len(r.scenarios) == 1 and r.missed_15m(T0 + Q + 90)
    rig[2].answers.append(plan(action="NONE"))
    await r.on_tick(100_050.0, T0 + Q + 100)
    await r.on_15m_close(candles, T0 + Q + 100, 100_050.0)
    assert aip.active_trade() is None and rows(r)[0].end_reason == "spike_same_candle"


async def test_an_unconfirmed_scenario_on_the_same_side_keeps_waiting(rig, spk):  # noqa: F811
    r, *_, market = rig
    await ask(rig, plan(LONG))
    market.spiked = spike(ts=T0 + Q)
    await both(rig, spk, T0 + Q + 8, PRICE + 1000)
    assert spk[1].active_trade() is not None and [x.state for x in rows(r)] == ["WAITING"]


async def test_a_scenario_against_the_spike_still_ends(rig, spk):  # noqa: F811
    r, *_, market = rig
    await ask(rig, plan(LONG, SHORT))
    market.spiked = spike(ts=T0 + Q)
    await both(rig, spk, T0 + Q + 8, PRICE + 100)
    assert {x.side: x.state for x in rows(r)} == {"LONG": "WAITING", "SHORT": "REJECTED"}


async def test_a_scenario_still_enters_on_a_later_candle(rig, spk):  # noqa: F811
    await go(spk, ts=T0 - Q)
    candles = await armed(rig, LONG)
    await both(rig, spk, T0 + Q + 8, 100_050.0, candles)
    assert rig[1].active_trade() is not None


async def test_a_flipped_position_leaves_ai_perencana_free_to_plan(rig, spk):  # noqa: F811
    r, aip, ag, pm, *_, market = rig
    old = await enter(rig, SHORT)
    market.spiked = spike(ts=T0 + 4 * Q)
    ag.answers.append(plan(LONG))
    await both(rig, spk, T0 + 4 * Q + 8, old.fill_price)
    assert aip.active_trade() is None and spk[1].active_trade().side == "LONG"
    assert pm.calls == [] and len(r.scenarios) == 1


async def test_ai_perencana_keeps_entering_below_minus_ten(rig, spk):  # noqa: F811
    r, _, _, _, notifier, *_ = rig
    with r.session_factory() as s:
        closed(s, -11.0, T0 - 5 * 86400)
    assert (await enter(rig)).category == "PLAN"
    warned = [x for x in notifier.sent if "Bot tetap membuka posisi" in x]
    assert len(warned) == 1 and warned[0].startswith("AI Perencana: total versi 1 sudah -11.00R")


async def test_trades_of_lonjakan_do_not_use_up_the_day_of_ai_perencana(rig, spk):  # noqa: F811
    save(rig[0], planner_max_entries=1, planner_max_losing_streak=1)
    t = await go(spk, ts=T0 - 8 * Q)
    spk[1].close(t.id, PRICE - 500, T0 - 7 * Q)
    assert (await enter(rig)).category == "PLAN"


async def test_lonjakan_settings_do_not_touch_ai_perencana(rig, spk):  # noqa: F811
    save(rig[0], spike_enabled=False, spike_risk_pct=0.2, spike_max_entries=1)
    assert (await enter(rig)).risk_usdt == pytest.approx(10.0)
