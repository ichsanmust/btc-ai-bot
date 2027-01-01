import asyncio
from dataclasses import replace

import pytest

from bot.ai.schemas import PlanDecision, PlannerManageDecision
from bot.broker import FeeConfig, PaperBroker
from bot.config import Env
from bot.engine.planner import M15_CLOSE, PLAN_MOVE, PLAN_START, PlannerRunner
from bot.engine.spike import BLOCK_S, RecentSpike
from bot.engine.trigger_watcher import HOUR_CLOSE
from bot.market.types import Candle
from bot.models import Account, Counterfactual, PlanScenario, Trade
from bot.settings_store import get_state, save_settings, start_new_period
from tests.test_ai_runner import ATR, PRICE, FakeAgent, FakeMarket, FakePM, RecHub, RecNotifier, T0 as H0

T0 = H0 // 3600 * 3600  # pergantian jam
Q = 900
LONG = dict(side="LONG", zone_low=99_400.0, zone_high=99_800.0, confirm_price=100_000.0, stop_loss=99_300.0,
            take_profit=101_700.0, invalid_price=99_350.0, reason="pullback")
SHORT = dict(side="SHORT", zone_low=100_600.0, zone_high=100_900.0, confirm_price=100_400.0, stop_loss=101_100.0,
             take_profit=98_600.0, invalid_price=101_000.0, reason="tolak resistance")


class PlanMarket(FakeMarket):
    async def plan_context(self, now):
        return {"now": now, "candles_15m": []}

    spiked = None

    def spike(self, now):
        return self.spiked if self.spiked and now - self.spiked.ts < BLOCK_S else None

    broke = None

    def breakout(self, now):
        return self.broke if self.broke and self.broke.ts == now // Q * Q else None

    async def load_range(self, now):
        self.loaded = getattr(self, "loaded", 0) + 1

    def range_24h(self, ts, price):
        self.asked = getattr(self, "asked", []) + [(ts, price)]
        return {"position_pct": round(price - PRICE), "at": ts}


def plan(*scenarios, action="REPLACE"):
    return PlanDecision(action=action, scenarios=list(scenarios), reason="uji")


def pm_says(action, **kw):
    return PlannerManageDecision(action=action, reason="uji", **kw)


@pytest.fixture
def rig(session_factory):
    broker = PaperBroker("AIP", session_factory, FeeConfig(0.02, 0.0, 0.02))
    ag, pm, notifier, hub, market = FakeAgent(), FakePM(), RecNotifier(), RecHub(), PlanMarket()
    with session_factory() as s:
        save_settings(s, {"llm_model": "m", "planner_enabled": True})
    r = PlannerRunner(session_factory, broker, ag, pm, notifier, hub, market, Env(_env_file=None, liq_buffer_pct=0.2))
    return r, broker, ag, pm, notifier, hub, market


def c15(now, low=99_700.0, high=100_100.0, close=100_050.0):
    """The candle that closed at the 15-minute boundary before `now`."""
    return [Candle(now // Q * Q - Q, 99_900.0, high, low, close, 1.0)]


def rows(r):
    with r.session_factory() as s:
        return s.query(PlanScenario).order_by(PlanScenario.id).all()


def activity(hub):
    return [d for t, d in hub.msgs if t == "activity"]


def events(r):
    return [e["text"] for e in r.trace.snapshot()["events"]]


async def ask(rig, *answers, now=T0 + 8, price=PRICE + 100):
    r, _, ag, *_ = rig
    ag.answers += answers
    await r.on_15m_close([], now, price)


async def enter(rig, sc=LONG, now=T0 + 8):
    """Plan at the hour, touch the zone, confirm on the next 15m close -> open trade."""
    r, broker, *_ = rig
    long = sc["side"] == "LONG"
    await ask(rig, plan(sc), now=now)
    await r.on_tick(99_700.0 if long else 100_700.0, now + 60)
    close = 100_050.0 if long else 100_350.0
    await r.on_tick(close, now + Q - 1)
    await r.on_15m_close(c15(now + Q, low=close - 50, high=close + 50, close=close), now + Q, close)
    t = broker.active_trade()
    assert t is not None
    return t


@pytest.mark.parametrize("sc", [LONG, SHORT])
async def test_plan_touch_confirm_enters_without_another_ai_call(rig, sc):
    r, broker, ag, pm, notifier, hub, _ = rig
    other = SHORT if sc is LONG else LONG
    await ask(rig, plan(sc, other))
    assert ag.calls[0]["trigger"] == HOUR_CLOSE and ag.marks[1] == ("ACCEPTED", None)
    assert notifier.sent == []  # rencana tidak pernah ke Telegram
    long = sc is LONG
    await r.on_tick(99_700.0 if long else 100_700.0, T0 + 100)
    assert [x.state for x in rows(r)] == ["ARMED", "WAITING"]
    close = 100_050.0 if long else 100_350.0
    await r.on_tick(close, T0 + Q)
    await r.on_15m_close(c15(T0 + Q + 8, low=close - 40, high=close + 40, close=close), T0 + Q + 8, close)
    t = broker.active_trade()
    assert (t.account, t.category, t.side, t.status, t.entry_decision_id) == ("AIP", "PLAN", sc["side"], "OPEN", 1)
    assert len(ag.calls) == 1 and pm.calls == []
    a, b = rows(r)
    assert (a.state, a.trade_id, b.state, r.scenarios) == ("ENTERED", t.id, "REPLACED", [])
    assert len(notifier.sent) == 2 and all(x.startswith(f"AI Perencana {sc['side']} #{t.id}") for x in notifier.sent)
    assert t.risk_usdt == pytest.approx(10)  # 1% dari 1.000
    assert all(d["account"] == "AIP" for d in activity(hub))


async def test_touch_after_the_plan_is_needed(rig):
    r, broker, *_ = rig
    await ask(rig, plan(LONG))
    await r.on_15m_close(c15(T0 + Q + 8, low=99_900), T0 + Q + 8, 100_050.0)
    assert broker.active_trade() is None and len(r.scenarios) == 1


async def test_stale_candle_confirms_nothing(rig):
    r, broker, *_ = rig
    await ask(rig, plan(LONG))
    await r.on_tick(99_700.0, T0 + 60)
    await r.on_15m_close(c15(T0 + Q), T0 + 2 * Q + 8, 100_050.0)
    await r.on_15m_close([], T0 + 2 * Q + 9, 100_050.0)
    assert broker.active_trade() is None and len(r.scenarios) == 1


async def test_price_ran_away_is_rejected_and_not_tried_again(rig):
    r, broker, _, _, notifier, hub, _ = rig
    await ask(rig, plan(LONG))
    await r.on_tick(99_700.0, T0 + 60)
    await r.on_tick(100_700.0, T0 + Q + 7)
    await r.on_15m_close(c15(T0 + Q + 8), T0 + Q + 8, 100_700.0)
    assert broker.active_trade() is None and r.scenarios == []
    assert (rows(r)[0].state, rows(r)[0].end_reason) == ("REJECTED", "net_rr_too_low")
    assert activity(hub)[-1]["guard_reason"] == "net_rr_too_low" and notifier.sent == []


async def test_bad_scenario_is_dropped_the_good_one_is_watched(rig):
    r, _, ag, *_ = rig
    await ask(rig, plan(LONG | {"take_profit": 100_300.0}, SHORT))
    assert [(x.state, x.end_reason) for x in rows(r)] == [("REJECTED", "net_rr_too_low"), ("WAITING", None)]
    assert ag.marks[1] == ("ACCEPTED", None) and [x.side for x in r.scenarios] == ["SHORT"]


async def test_all_scenarios_bad_marks_the_decision_rejected(rig):
    r, _, ag, *_ = rig
    await ask(rig, plan(LONG | {"zone_low": 99_900.0}))
    assert ag.marks[1] == ("REJECTED", "zone_invalid") and r.scenarios == []


async def test_keep_carries_state_and_renews(rig):
    r, _, ag, _, _, hub, _ = rig
    await ask(rig, plan(LONG))
    await r.on_tick(99_700.0, T0 + 60)
    n = len(activity(hub))
    await ask(rig, plan(action="KEEP"), now=T0 + 3608, price=99_900.0)
    assert ag.calls[-1]["scenarios"][0]["state"] == "ARMED"
    [sc] = r.scenarios
    assert sc.state == "ARMED" and rows(r)[0].renewed_ts == T0 + 3608
    assert len(activity(hub)) == n and any("meneruskan rencana" in x for x in events(r))
    await r.on_tick(99_900.0, T0 + 2 * 3600 + 100)  # lewat 2 jam sejak ditulis, belum sejak KEEP
    assert len(r.scenarios) == 1


async def test_none_removes_the_plan(rig):
    r, *_ = rig
    await ask(rig, plan(LONG))
    await ask(rig, plan(action="NONE"), now=T0 + 3608)
    assert r.scenarios == [] and rows(r)[0].state == "DROPPED"


async def test_failed_answer_keeps_the_old_plan_until_it_expires(rig):
    r, _, ag, _, _, hub, _ = rig
    await ask(rig, plan(LONG))
    await ask(rig, None, now=T0 + 3608)
    assert len(r.scenarios) == 1
    await r.on_tick(PRICE + 100, T0 + 2 * 3600 + 8)
    assert r.scenarios == [] and rows(r)[0].state == "EXPIRED"
    assert "kedaluwarsa" in activity(hub)[-1]["text"]


async def test_failed_first_answer_is_retried_at_the_next_boundary(rig):
    r, _, ag, *_ = rig
    await ask(rig, None)
    await ask(rig, plan(LONG), now=T0 + Q + 8)
    assert [c["trigger"] for c in ag.calls] == [HOUR_CLOSE, PLAN_START] and len(r.scenarios) == 1
    await ask(rig, now=T0 + 2 * Q + 8)  # sudah punya rencana: tunggu pergantian jam
    assert len(ag.calls) == 2


async def test_plan_at_start_then_only_hourly(rig):
    r, _, ag, *_ = rig
    await ask(rig, plan(action="NONE"), now=T0 + Q + 8)
    await ask(rig, now=T0 + 2 * Q + 8)
    await ask(rig, plan(action="NONE"), now=T0 + 3608)
    assert [c["trigger"] for c in ag.calls] == [PLAN_START, HOUR_CLOSE]


async def test_big_move_asks_for_a_new_plan_once(rig):
    r, _, ag, *_ = rig
    await ask(rig, plan(action="NONE"), price=PRICE)
    await r.on_tick(PRICE + 1.01 * ATR, T0 + 100)  # terlalu cepat setelah rencana terakhir
    await r.on_tick(PRICE + 0.99 * ATR, T0 + 8 + Q)
    assert len(ag.calls) == 1
    ag.answers += [plan(action="NONE"), plan(action="NONE")]
    await r.on_tick(PRICE + 1.01 * ATR, T0 + 9 + Q)
    await r.drain()
    await r.on_tick(PRICE + 3 * ATR, T0 + 100 + Q)
    await r.drain()
    assert [c["trigger"] for c in ag.calls] == [HOUR_CLOSE, PLAN_MOVE]


def closed(s, r_mult, ts, n=1, **kw):
    for i in range(n):
        s.add(Trade(**(dict(account="AIP", period_id=1, category="PLAN", side="LONG", order_type="MARKET",
                            status="CLOSED", entry_price=PRICE, fill_price=PRICE, sl_initial=99_000.0,
                            sl_current=99_000.0, tp_initial=102_000.0, tp=102_000.0, qty=0.01, qty_open=0.0, leverage=5,
                            liq_price=80_000.0, risk_usdt=10.0, max_hold_hours=24, created_ts=ts, closed_ts=ts + i,
                            exit_reason="SL", exit_price=99_000.0, realized_pnl_usdt=r_mult, r_multiple=r_mult) | kw)))
    s.commit()


@pytest.mark.parametrize("n,r_mult,blocked", [(3, 0.5, False), (4, 0.5, True), (2, -0.5, False), (3, -0.5, True)])
async def test_daily_limits(rig, n, r_mult, blocked):
    r, _, ag, _, notifier, *_ = rig
    with r.session_factory() as s:
        closed(s, r_mult, T0 + 60, n)
    await ask(rig, plan(action="NONE"), now=T0 + 3608)
    assert (ag.calls == []) is blocked
    assert len(notifier.sent) == blocked and all("AI Perencana: entry ditahan" in x for x in notifier.sent)


async def test_total_loss_is_announced_once_per_version_and_stops_nothing(rig):
    r, _, ag, _, notifier, *_ = rig
    with r.session_factory() as s:
        closed(s, -5.0, T0 - 5 * 86400, 2)
    ag.answers += [plan(action="NONE"), plan(action="NONE"), plan(action="NONE")]
    await ask(rig)
    await ask(rig, now=T0 + 3608)
    assert len(ag.calls) == 2 and len(notifier.sent) == 1 and "total versi 1 sudah -10.00R dari 2 trade" in notifier.sent[0]
    with r.session_factory() as s:
        start_new_period(s, T0 + 4000)
    await ask(rig, now=T0 + 7208)
    assert len(ag.calls) == 3 and len(notifier.sent) == 1


async def test_limit_reached_between_plan_and_confirmation_blocks_the_entry(rig):
    r, broker, *_ = rig
    await ask(rig, plan(LONG))
    await r.on_tick(99_700.0, T0 + 60)
    with r.session_factory() as s:
        closed(s, -1.0, T0 + 30, 3)
    await r.on_15m_close(c15(T0 + Q + 8), T0 + Q + 8, 100_050.0)
    assert broker.active_trade() is None and rows(r)[0].end_reason == "losing_streak"


async def test_review_reminder_once(rig):
    r, _, ag, _, notifier, *_ = rig
    with r.session_factory() as s:
        closed(s, 0.1, T0 - 5 * 86400, 29)
    await ask(rig, plan(action="NONE"))
    assert notifier.sent == []
    with r.session_factory() as s:
        closed(s, 0.1, T0 - 4 * 86400)
    await ask(rig, now=T0 + Q + 8)
    await ask(rig, now=T0 + 2 * Q + 8)
    assert len(notifier.sent) == 1 and "30 trade" in notifier.sent[0]


@pytest.mark.parametrize("sc", [LONG, SHORT])
async def test_position_is_managed_every_15_minutes_and_added_once(rig, sc, session_factory):
    r, broker, ag, pm, notifier, hub, _ = rig
    t = await enter(rig, sc)
    d = 1 if sc is LONG else -1
    risk = abs(t.fill_price - t.sl_initial)
    price = t.fill_price + d * 0.9 * risk
    if t.tp is not None:  # TP jauh supaya bagian tambahan lolos R:R bersih
        with session_factory() as s:
            s.get(Trade, t.id).tp = t.fill_price + d * 5 * risk
            s.commit()
    pm.answers += [pm_says("ADD"), pm_says("ADD"), pm_says("ADD")]
    now = T0 + 2 * Q + 8
    await r.on_15m_close([], now, price)
    assert pm.calls[0]["trigger"] == M15_CLOSE and pm.marks[1001][1] == "add_not_enough_profit"
    assert "last_trades" in pm.calls[0]["status"] and "range_24h" not in pm.calls[0]["status"]  # hanya untuk rencana
    assert "+1.00R" in pm.calls[0]["position"]["add_blocked"] and len(ag.calls) == 1
    sent = len(notifier.sent)
    price = t.fill_price + d * 1.05 * risk
    await r.on_15m_close([], now + Q, price)
    a = broker.active_trade()
    assert pm.marks[1002] == ("ACCEPTED", None) and pm.calls[1]["position"]["add_blocked"] is None
    assert a.qty_open == pytest.approx(1.5 * t.qty) and a.base_price == t.fill_price
    assert d * (a.sl_current - t.fill_price) == pytest.approx(0.55 * risk, rel=0.02)
    assert len(notifier.sent) == sent + 2 and "tambahan terisi" in notifier.sent[-1]
    await r.on_15m_close([], now + 2 * Q, price)
    assert pm.marks[1003][1] == "add_done" and broker.active_trade().qty_open == a.qty_open
    assert len(notifier.sent) == sent + 2  # penolakan tidak ke Telegram
    assert pm.calls[2]["position"]["r_now"] == pytest.approx(1.05, abs=0.01)  # dari harga masuk pertama
    with session_factory() as s:
        cf = s.query(Counterfactual).one()
        assert (cf.trade_id, cf.first_action, cf.resolved) == (t.id, "ADD", False)


async def test_sl_hit_while_the_ai_answers_add(rig):
    r, broker, _, pm, *_ = rig
    t = await enter(rig)
    pm.gate = asyncio.Event()
    pm.answers.append(pm_says("ADD"))
    task = asyncio.create_task(r.on_15m_close([], T0 + 2 * Q + 8, 100_100.0))
    while not pm.calls:
        await asyncio.sleep(0)
    await r.on_tick(t.sl_current - 1, T0 + 2 * Q + 20)
    pm.gate.set()
    await task
    assert broker.active_trade() is None and pm.marks[1001][1] == "trade_closed"
    assert r.pending_reentry is None


async def test_no_add_while_switched_off(rig, session_factory):
    r, broker, _, pm, *_ = rig
    t = await enter(rig)
    with session_factory() as s:
        save_settings(s, {"planner_enabled": False})
    pm.answers.append(pm_says("ADD"))
    await r.on_15m_close([], T0 + 2 * Q + 8, t.fill_price + 1.1 * (t.fill_price - t.sl_initial))
    assert pm.marks[1001][1] == "planner_disabled"


@pytest.mark.parametrize("key,reason", [("planner_enabled", "planner_disabled"), ("bot_enabled", "bot_disabled")])
async def test_switched_off_while_the_ai_writes_a_plan(rig, session_factory, key, reason):
    r, broker, ag, pm, *_ = rig
    ag.gate = asyncio.Event()
    ag.answers.append(plan(LONG))
    task = asyncio.create_task(r.on_15m_close([], T0 + 8, PRICE + 100))
    while not ag.calls:
        await asyncio.sleep(0)
    with session_factory() as s:
        save_settings(s, {key: False})
    ag.gate.set()
    await task
    assert ag.marks[1] == ("REJECTED", reason) and r.scenarios == [] and rows(r) == []
    await ask(rig, now=T0 + 3608)
    assert len(ag.calls) == 1


async def test_switched_off_drops_scenarios_but_keeps_managing(rig, session_factory):
    r, broker, ag, pm, *_ = rig
    await enter(rig)
    with session_factory() as s:
        save_settings(s, {"planner_enabled": False})
    await r.on_15m_close([], T0 + 2 * Q + 8, 100_100.0)
    assert len(pm.calls) == 1
    broker.close(broker.active_trade().id, 100_100.0, T0 + 2 * Q + 9)
    with session_factory() as s:
        save_settings(s, {"planner_enabled": True})
    await ask(rig, plan(LONG), now=T0 + 3 * Q + 8)
    assert len(r.scenarios) == 1
    with session_factory() as s:
        save_settings(s, {"planner_enabled": False})
    await r.on_tick(99_700.0, T0 + 3 * Q + 60)
    await r.on_15m_close(c15(T0 + 4 * Q + 8), T0 + 4 * Q + 8, 100_050.0)
    assert broker.active_trade() is None and rows(r)[-1].state == "DROPPED"


async def test_confirmation_does_not_wait_for_a_plan_being_written(rig):
    r, broker, ag, *_ = rig
    await ask(rig, plan(LONG), price=PRICE)
    ag.gate = asyncio.Event()
    ag.answers.append(plan(SHORT))
    await r.on_tick(PRICE + 1.1 * ATR, T0 + Q + 9)  # zona belum disentuh, gerak > 1x ATR
    while len(ag.calls) < 2:
        await asyncio.sleep(0)
    await r.on_tick(99_700.0, T0 + Q + 60)
    await r.on_tick(100_050.0, T0 + 2 * Q + 7)
    task = asyncio.create_task(r.on_15m_close(c15(T0 + 2 * Q + 8), T0 + 2 * Q + 8, 100_050.0))
    for _ in range(20):
        await asyncio.sleep(0)
    t = broker.active_trade()
    assert t is not None and t.side == "LONG" and task.done()  # AI masih menulis rencana
    ag.gate.set()
    await task
    await r.drain()
    assert ag.marks[2] == ("REJECTED", "trade_active") and r.scenarios == []
    assert broker.active_trade().id == t.id


async def test_price_gap_while_planning_throws_the_answer_away(rig):
    r, _, ag, *_ = rig
    ag.gate = asyncio.Event()
    ag.answers.append(plan(LONG))
    task = asyncio.create_task(r.on_15m_close([], T0 + 8, PRICE + 100))
    while not ag.calls:
        await asyncio.sleep(0)
    r.gaps += 1
    r.drop_scenarios("harga putus", T0 + 60)
    ag.gate.set()
    await task
    assert ag.marks[1] == ("REJECTED", "price_gap") and r.scenarios == []
    ag.gate = None
    await ask(rig, plan(LONG), now=T0 + Q + 8)
    assert ag.calls[-1]["trigger"] == PLAN_START and len(r.scenarios) == 1


def restarted(rig):
    r, broker, ag, pm, notifier, hub, market = rig
    again = PlannerRunner(r.session_factory, broker, ag, pm, notifier, hub, market, r.env)
    again.restore_scenarios()
    return again


async def test_restart_keeps_scenarios_with_their_state(rig):
    r, _, ag, *_ = rig
    await ask(rig, plan(LONG, SHORT))
    await r.on_tick(99_700.0, T0 + 60)
    before = [replace(sc, last_price=None) for sc in r.scenarios]
    again = restarted(rig)
    assert again.scenarios == before and [sc.state for sc in before] == ["ARMED", "WAITING"]
    await again.on_15m_close([], T0 + Q + 8, PRICE + 100)
    assert len(ag.calls) == 1  # rencananya masih ada: tidak diminta lagi
    await again.on_15m_close(c15(T0 + 2 * Q), T0 + 2 * Q + 8, 100_050.0)
    assert rig[1].active_trade().side == "LONG" and [x.state for x in rows(r)] == ["ENTERED", "REPLACED"]


async def test_restart_keeps_the_reference_of_a_big_move(rig):
    r, _, ag, *_ = rig
    await ask(rig, plan(LONG))
    again = restarted(rig)
    ag.answers.append(plan(LONG))
    await again.on_tick(PRICE + 100 + 1.5 * ATR, T0 + Q + 60)
    await again.drain()
    assert [c["trigger"] for c in ag.calls] == [HOUR_CLOSE, PLAN_MOVE]


@pytest.mark.parametrize("closed", [False, True])
async def test_restart_right_after_an_entry_does_not_enter_again(rig, closed):
    r, broker, *_ = rig
    t = await enter(rig)
    if closed:
        broker.close(t.id, 100_100.0, T0 + Q + 30)
    with r.session_factory() as s:  # berhenti sebelum skenarionya sempat dicatat
        s.query(PlanScenario).update({"state": "ARMED", "ended_ts": None, "trade_id": None})
        s.commit()
    assert restarted(rig).scenarios == []
    assert [(x.state, x.end_reason) for x in rows(r)] == [("DROPPED", "rencananya sudah dipakai untuk entry")]


async def test_missed_minutes_end_a_scenario_and_ask_for_a_new_plan(rig):
    r, _, ag, *_ = rig
    await ask(rig, plan(LONG))
    again = restarted(rig)
    again.replay_scenarios([Candle(T0 + 60, 99_900.0, 99_900.0, 99_300.0, 99_600.0, 1.0)], T0 + 130)
    assert again.scenarios == [] and [(x.state, x.end_reason, x.ended_ts) for x in rows(r)] == [
        ("INVALID", "harga batal tertembus", T0 + 120)]
    ag.answers.append(plan(LONG))
    await again.on_15m_close([], T0 + Q + 8, PRICE + 100)
    assert ag.calls[-1]["trigger"] == PLAN_START


async def test_data_failure_keeps_scenarios_and_names_the_account(rig):
    r, _, ag, _, notifier, _, market = rig
    await ask(rig, plan(LONG))

    async def boom(now):
        raise RuntimeError("x")
    market.plan_context = boom
    with pytest.raises(RuntimeError):
        await r.on_15m_close([], T0 + 3608, PRICE)
    assert len(r.scenarios) == 1 and "cek AI Perencana dilewati" in notifier.sent[0]


async def test_trace_of_the_planner_run(rig):
    r, *_ = rig
    await ask(rig, plan(LONG))
    run = r.trace.snapshot()["runs"]
    assert list(run) == ["AIP"] and run["AIP"]["kind"] == "plan" and run["AIP"]["ended_ts"] is not None
    assert {k: v["state"] for k, v in run["AIP"]["stages"].items()} == {
        "brake": "pass", "data": "pass", "plan": "pass", "confirm": "skip", "guard": "pass", "manage": "skip"}


async def test_the_ai_sees_net_rr_numbers_that_really_pass(rig):
    """TP placed exactly at target_net_rr x SL distance + tp_extra_dist must pass the guard."""
    r, _, ag, *_ = rig
    r.broker.fees = FeeConfig(0.08, 0.06, 0.02)
    await r.on_tick(PRICE + 100, T0 + 1)
    await ask(rig, plan(LONG), price=PRICE + 100)
    rules = ag.calls[0]["status"]["risk_rules"]
    assert rules["zone_max_width"] == ATR and rules["sl_dist_min"] == ATR / 2 and rules["sl_dist_max"] == 2.75 * ATR
    dist = LONG["confirm_price"] - LONG["stop_loss"]
    tp = LONG["confirm_price"] + rules["target_net_rr"] * dist + rules["tp_extra_dist"]
    from bot.risk_guard import net_rr
    entry = LONG["confirm_price"] + 0.25 * ATR  # candle konfirmasi tutup sejauh cadangan gesernya
    got = net_rr("LONG", entry, LONG["stop_loss"], tp, r.broker.fees)
    assert got == pytest.approx(rules["target_net_rr"], abs=0.02)


async def test_time_and_trailing_like_the_ai_account(rig, session_factory):
    r, broker, *_ = rig
    t = await enter(rig)
    assert t.deadline_ts == t.filled_ts + 24 * 3600
    broker.release_tp(t.id, 99_900.0, 100_100.0, T0 + 2 * Q)
    await r.on_tick(102_000.0, T0 + 2 * Q + 1)
    await r.on_hour_trail(T0 + 3608)
    assert broker.active_trade().sl_current == pytest.approx(102_000 - 1.5 * ATR)


def test_accounts_are_separate(session_factory):
    with session_factory() as s:
        assert s.get(Account, "AIP").balance == s.get(Account, "AI").balance
    assert PlannerRunner.account == "AIP"


async def test_no_new_plan_on_a_move_while_waiting_for_confirmation(rig):
    r, broker, ag, *_ = rig
    await ask(rig, plan(LONG), price=PRICE)
    await r.on_tick(PRICE - 1.1 * ATR, T0 + Q + 9)  # pullback ke zona sekaligus gerak > 1x ATR
    await r.on_tick(PRICE - 1.1 * ATR, T0 + Q + 20)
    await r.drain()
    assert len(ag.calls) == 1 and r.scenarios[0].state == "ARMED"


async def test_keep_without_a_live_scenario_asks_again(rig):
    r, _, ag, _, _, hub, _ = rig
    await ask(rig, plan(LONG))
    ag.gate = asyncio.Event()
    ag.answers.append(plan(action="KEEP"))
    task = asyncio.create_task(r.on_15m_close([], T0 + 3608, PRICE))
    while len(ag.calls) < 2:
        await asyncio.sleep(0)
    await r.on_tick(99_300.0, T0 + 3610)
    ag.gate.set()
    await task
    assert r.scenarios == [] and "diminta lagi" in activity(hub)[-1]["text"]
    ag.gate = None
    await ask(rig, plan(LONG), now=T0 + 3608 + Q)
    assert ag.calls[-1]["trigger"] == PLAN_START


async def test_entry_is_announced_when_scenario_bookkeeping_fails(rig, monkeypatch):
    r, broker, _, _, notifier, *_ = rig
    await ask(rig, plan(LONG, SHORT))
    await r.on_tick(99_700.0, T0 + 60)

    def boom(*a, **kw):
        raise RuntimeError("db")
    monkeypatch.setattr(r, "_save", boom)
    await r.on_15m_close(c15(T0 + Q + 8), T0 + Q + 8, 100_050.0)
    assert broker.active_trade() is not None and len(notifier.sent) == 2 and r.scenarios == []


@pytest.mark.parametrize("action", ["REPLACE", "NONE"])
async def test_answer_to_a_move_is_dropped_when_the_zone_was_touched_meanwhile(rig, action):
    r, _, ag, *_ = rig
    await ask(rig, plan(LONG), price=PRICE)
    ag.gate = asyncio.Event()
    ag.answers.append(plan(SHORT) if action == "REPLACE" else plan(action="NONE"))
    await r.on_tick(PRICE + 1.1 * ATR, T0 + Q + 9)  # gerak menjauh: AI ditanya, skenario masih menunggu zona
    while len(ag.calls) < 2:
        await asyncio.sleep(0)
    await r.on_tick(99_700.0, T0 + Q + 20)
    ag.gate.set()
    await r.drain()
    assert [(sc.side, sc.state) for sc in r.scenarios] == [("LONG", "ARMED")]
    assert ag.marks[2] == ("REJECTED", "scenario_armed")


async def test_own_limits_come_from_settings(rig, session_factory):
    r, broker, *_ = rig
    with session_factory() as s:
        save_settings(s, {"combined_risk_pct": 2, "planner_risk_pct": 2, "planner_max_entries": 1, "planner_max_losing_streak": 2,
                          "risk_per_trade_pct": 0.5, "max_entries_per_day": 9})
        st = r._settings(s)
    assert (st.risk_per_trade_pct, st.max_entries_per_day, st.max_losing_streak) == (2.0, 1, 2)
    t = await enter(rig)
    assert t.risk_usdt == pytest.approx(20, rel=0.02)
    broker.close(t.id, 100_500.0, T0 + 2 * Q)
    assert r._brake("PLAN", T0 + 2 * Q + 60)[0] == "max_entries"


async def test_plan_cut_off_by_a_restart_is_asked_again(rig):
    r, _, ag, *_ = rig
    await ask(rig, plan(LONG))
    ag.gate = asyncio.Event()
    ag.answers.append(plan(LONG))
    hour = T0 + 3600
    task = asyncio.create_task(r.on_15m_close([], hour + 8, PRICE + 100))
    while len(ag.calls) < 2:
        await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert restarted(rig).missed_15m(hour + 40)
    ag.gate = None
    await ask(rig, plan(action="KEEP"), now=hour + 45)
    assert not restarted(rig).missed_15m(hour + 60)


async def test_answer_lost_to_a_price_gap_is_asked_again_at_the_next_close(rig):
    r, _, ag, *_ = rig
    await ask(rig, plan(LONG))
    ag.gate = asyncio.Event()
    ag.answers.append(plan(SHORT))
    task = asyncio.create_task(r.on_15m_close([], T0 + 3608, PRICE + 100))
    while len(ag.calls) < 2:
        await asyncio.sleep(0)
    r.gaps += 1
    ag.gate.set()
    await task
    ag.gate = None
    assert [sc.side for sc in r.scenarios] == ["LONG"]
    await ask(rig, plan(SHORT), now=T0 + 3608 + Q)
    assert ag.calls[-1]["trigger"] == PLAN_START and [sc.side for sc in r.scenarios] == ["SHORT"]


# ---- letak harga dan hasil searah terakhir di prompt rencana -----------------------------------------
async def test_profit_lock_too_close_is_moved_on_the_15m_check(rig):
    """Trade #31 happened on this account."""
    r, broker, _, pm, *_ = rig
    t = await enter(rig, LONG)
    price = round(t.fill_price + 2 * (t.fill_price - t.sl_initial), 1)
    gap = 0.3 * r.market.atr1h()
    pm.answers.append(pm_says("TIGHTEN_SL", new_stop_loss=price - gap + 9))
    await r.on_15m_close([], T0 + 2 * Q + 8, price)
    assert pm.calls[0]["trigger"] == M15_CLOSE and pm.marks[1001] == ("ACCEPTED", None)
    assert broker.active_trade().sl_current == pytest.approx(price - gap, abs=0.11)


def spiked(side, ago=600, now=T0 + 8):
    return RecentSpike(side, now - ago)


@pytest.mark.parametrize("spike_side, blocked, free", [("UP", SHORT, LONG), ("DOWN", LONG, SHORT)])
async def test_plan_against_a_spike_is_refused(rig, spike_side, blocked, free):
    r, _, ag, _, _, _, market = rig
    market.spiked = spiked(spike_side)
    await ask(rig, plan(blocked, free))
    assert [sc.side for sc in r.scenarios] == [free["side"]] and ag.marks[1] == ("ACCEPTED", None)
    assert [(x.state, x.end_reason) for x in rows(r) if x.side == blocked["side"]] == [("REJECTED", "against_spike")]
    assert ag.calls[0]["status"]["spike"] == {"side": spike_side, "minutes_ago": 10, "blocked_side": blocked["side"],
                                              "blocked_for_minutes": 230}


async def test_only_a_plan_against_the_spike_is_marked_rejected(rig):
    r, _, ag, _, _, _, market = rig
    market.spiked = spiked("UP")
    await ask(rig, plan(SHORT))
    assert r.scenarios == [] and ag.marks[1] == ("REJECTED", "against_spike")


async def test_no_spike_or_an_old_one_blocks_nothing(rig):
    r, _, ag, _, _, _, market = rig
    market.spiked = spiked("UP", ago=BLOCK_S)
    await ask(rig, plan(SHORT))
    assert len(r.scenarios) == 1 and ag.calls[0]["status"]["spike"] is None


async def test_spike_ends_an_armed_scenario_before_it_can_enter(rig):
    """Trade #32: the SHORT confirmed 45 minutes after the spike up."""
    r, broker, ag, _, _, _, market = rig
    await ask(rig, plan(SHORT))
    await r.on_tick(100_700.0, T0 + 60)
    assert r.scenarios[0].state == "ARMED"
    now = T0 + Q + 8
    market.spiked = spiked("UP", ago=8, now=now)
    ag.answers.append(plan(LONG))
    await r.on_15m_close(c15(now, low=100_300.0, high=100_400.0, close=100_350.0), now, 100_350.0)
    assert broker.active_trade() is None and rows(r)[0].end_reason == "against_spike"
    assert len(ag.calls) == 2 and [sc.side for sc in r.scenarios] == ["LONG"]  # rencana baru langsung diminta


async def test_spike_leaves_the_other_scenario_and_does_not_ask_again(rig):
    r, _, ag, _, _, _, market = rig
    await ask(rig, plan(LONG, SHORT))
    market.spiked = spiked("UP", ago=8, now=T0 + Q + 8)
    await r.on_15m_close([], T0 + Q + 8, PRICE + 100)
    assert [sc.side for sc in r.scenarios] == ["LONG"] and len(ag.calls) == 1


async def test_plan_written_while_the_spike_was_checked_is_not_asked_again(rig):
    """A plan under way at the 15m close: the spike ends the old SHORT, the answer brings a LONG, and that is enough."""
    r, _, ag, _, _, _, market = rig
    await ask(rig, plan(SHORT))
    now, gate = T0 + Q + 8, asyncio.Event()
    ag.gate = gate
    ag.answers += [plan(LONG), plan(LONG)]
    writing = asyncio.create_task(r._locked(r._plan(PLAN_MOVE, PRICE + 100, now - 10)))
    await asyncio.sleep(0.01)
    market.spiked = spiked("UP", ago=8, now=now)
    check = asyncio.create_task(r.on_15m_close([], now, PRICE + 100))
    await asyncio.sleep(0.01)
    gate.set()
    await asyncio.gather(writing, check)
    assert len(ag.calls) == 2 and [sc.side for sc in r.scenarios] == ["LONG"]


async def test_plan_refused_for_a_spike_the_ai_did_not_know_is_asked_again_once(rig):
    r, _, ag, _, _, _, market = rig
    decide = ag.decide

    async def late_spike(**kw):
        market.spiked = spiked("UP", ago=1)
        return await decide(**kw)

    ag.decide = late_spike
    await ask(rig, plan(SHORT))
    assert r.scenarios == []
    await ask(rig, plan(SHORT), now=T0 + Q + 8)  # sekarang AI sudah diberi tahu
    assert len(ag.calls) == 2 and ag.calls[1]["status"]["spike"] is not None
    await r.on_15m_close([], T0 + 2 * Q + 8, PRICE + 100)
    assert len(ag.calls) == 2


async def test_spike_does_not_touch_an_open_position(rig):
    r, broker, _, pm, _, _, market = rig
    t = await enter(rig, SHORT)
    now = T0 + 2 * Q + 8
    market.spiked = spiked("UP", ago=8, now=now)
    await r.on_15m_close([], now, 100_350.0)
    assert broker.active_trade().id == t.id and len(pm.calls) == 1 and "spike" not in pm.calls[0]["status"]


def closed_trade(id, side="SHORT", ago=3600, r=-0.914, **kw):
    now = T0 + 8
    base = dict(id=id, period_id=1, account="AIP", category="PLAN", side=side, order_type="MARKET", status="CLOSED",
                entry_price=PRICE, fill_price=PRICE + 30, base_price=None, sl_initial=99_000.0, sl_current=99_000.0,
                tp_initial=102_000.0, tp=102_000.0, qty=0.01, qty_open=0.0, leverage=2, liq_price=5e4, risk_usdt=10.0,
                max_hold_hours=24, created_ts=now - ago - 600, filled_ts=now - ago - 600, deadline_ts=now + 9,
                closed_ts=now - ago, r_multiple=r, exit_reason="SL", realized_pnl_usdt=0.0)
    return Trade(**(base | kw))


async def test_plan_sees_the_range_and_recent_trades_per_side(rig):
    r, _, ag, _, _, _, market = rig
    with r.session_factory() as s:
        s.add_all([closed_trade(1, ago=5 * 3600), closed_trade(2, ago=4 * 3600), closed_trade(3, ago=3 * 3600),
                   closed_trade(4, ago=7200, base_price=PRICE + 10, r=0.5), closed_trade(5, ago=86_400 + 60, side="LONG"),
                   closed_trade(6, ago=60, account="AI", side="LONG")])
        s.commit()
    await ask(rig, plan(LONG))
    st = ag.calls[0]["status"]
    assert st["range_24h"] == {"position_pct": 100, "at": T0 + 8} and "last_trades" not in st
    recent = st["recent_by_side"]
    assert recent["LONG"] == [] and [x["closed_minutes_ago"] for x in recent["SHORT"]] == [120, 180, 240]
    assert recent["SHORT"][0] == {"closed_minutes_ago": 120, "entry": PRICE + 10, "r": 0.5, "exit_reason": "SL untung",
                                  "entry_position_pct": 10}
    assert recent["SHORT"][1]["exit_reason"] == "SL" and recent["SHORT"][1]["r"] == -0.91 and recent["SHORT"][1]["entry_position_pct"] == 30
    assert (T0 + 8 - 7200 - 600, PRICE + 10) in market.asked and market.loaded == 1  # dinilai saat masuk, bukan saat tutup


async def test_range_uses_the_time_its_candles_were_fetched(rig):
    """A tick past the next 15-minute boundary must not ask for a candle that was not fetched."""
    r, _, ag, *_ = rig
    r._last_tick = (T0 + 900, PRICE + 50)
    assert r._plan_status(T0 + 8, PRICE)["range_24h"] == {"position_pct": 50, "at": T0 + 8}


async def test_plan_without_candles_for_the_range_still_goes_out(rig):
    r, _, ag, _, _, _, market = rig
    market.range_24h = lambda ts, price: None
    with r.session_factory() as s:
        s.add(closed_trade(1))
        s.commit()
    await ask(rig, plan(LONG))
    st = ag.calls[0]["status"]
    assert st["range_24h"] is None and st["recent_by_side"]["SHORT"][0]["entry_position_pct"] is None
    assert len(r.scenarios) == 1


async def test_position_manager_status_is_unchanged(rig):
    r = rig[0]
    st = r._status(T0, "FLIP")
    assert "last_trades" in st and "range_24h" not in st and "recent_by_side" not in st
