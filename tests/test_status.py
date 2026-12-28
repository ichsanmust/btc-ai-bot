import asyncio
from types import SimpleNamespace

from bot.broker import FeeConfig, PaperBroker
from bot.config import Env
from bot.engine.planner import PlannerRunner
from bot.engine.scenario import Scenario
from bot.models import AIDecision
from bot.settings_store import save_settings, set_state
from bot.timeutil import next_boundary
from bot.web.status import build_status
from tests.conftest import NOW
from tests.test_ai_runner import (PRICE, T0, FakeAgent, FakePM, RecHub, RecNotifier, long_entry, open_long, rig,  # noqa: F401
                                  until)
from tests.test_planner import LONG, PlanMarket
from tests.test_runner import order

H = 3600


# ---- AIRunner: "AI sedang dipanggil" ---------------------------------------------------------
async def test_ai_call_in_flight_is_visible_and_published(rig):
    runner, broker, ea, pm, notifier, hub, market = rig
    ea.gate = asyncio.Event()
    task = asyncio.create_task(runner.on_hour_close(T0, PRICE))
    await until(lambda: runner.current is not None)
    cur = runner.current
    assert cur["agent"] == "Entry Agent" and cur["trigger"] and cur["started_ts"] == T0
    assert cur["model"] == "model-aktif"
    assert ("process", {"ai": cur, "account": "AI"}) in hub.msgs
    ea.answers.append(None)
    ea.gate.set()
    await task
    assert runner.current is None
    assert hub.msgs[-1][0] == "process" or ("process", {"ai": None, "account": "AI"}) in hub.msgs


async def test_ai_call_flag_cleared_when_agent_raises(rig):
    runner, broker, ea, pm, notifier, hub, market = rig

    async def boom(*a, **kw):
        raise RuntimeError("x")
    ea.decide = boom
    try:
        await runner.on_hour_close(T0, PRICE)
    except RuntimeError:
        pass
    assert runner.current is None
    assert ("process", {"ai": None, "account": "AI"}) in hub.msgs


async def test_position_manager_call_is_tracked(rig):
    runner, broker, ea, pm, notifier, hub, market = rig
    t = await open_long(runner, ea)
    pm.gate = asyncio.Event()
    task = asyncio.create_task(runner.on_hour_close(T0 + H, PRICE))
    await until(lambda: runner.current is not None)
    assert runner.current["agent"] == "Position Manager" and runner.current["trade_id"] == t.id
    pm.gate.set()
    await task
    assert runner.current is None


# ---- build_status ----------------------------------------------------------------------------
def fake_runner(price=PRICE, connected=True, last_tick=None, current=None, pending=None, ai_trade=None,
                t1_trade=None):
    return SimpleNamespace(
        price=price,
        stream=SimpleNamespace(connected=connected, last_tick_ts=last_tick),
        ai=SimpleNamespace(current=current, pending_reentry=pending),
        ai_broker=SimpleNamespace(active_trade=lambda: ai_trade),
        t1_broker=SimpleNamespace(active_trade=lambda: t1_trade),
    )


def decision(s, ts, agent, action, status, latency=1500, trade_id=None):
    s.add(AIDecision(ts=ts, role="MANAGE" if agent == "Position Manager" else "ENTRY", agent=agent,
                     trigger="HOUR_CLOSE", model="m", prompt="p", raw_response="r", parsed=None, action=action,
                     status=status, latency_ms=latency, trade_id=trade_id))


def test_status_idle_shows_feed_schedule_and_next_entry_check(session_factory):
    now = T0 + 100
    with session_factory() as s:
        st = build_status(s, fake_runner(last_tick=now - 2), now)
    assert st["feed"] == {"source": "WebSocket", "connected": True, "last_tick_age_s": 2}
    assert st["ai_busy"] is None
    assert st["next_ai"]["ts"] == next_boundary(now, H, 5)
    assert st["next_ai"]["agent"] == "Entry Agent" and st["next_ai"]["blocked"] is None
    assert st["t1"]["next_ts"] == next_boundary(now, 4 * H, 5)
    assert st["watch"] == []


def test_status_rest_fallback_and_bot_disabled(session_factory):
    now = T0
    with session_factory() as s:
        save_settings(s, {"bot_enabled": False})
        st = build_status(s, fake_runner(connected=False, last_tick=now - 40), now)
    assert st["feed"]["source"] == "REST" and st["feed"]["last_tick_age_s"] == 40
    assert st["bot_enabled"] is False
    assert "nonaktif" in st["next_ai"]["blocked"]


def test_status_open_position_routes_next_check_to_position_manager(session_factory):
    now = T0
    trade = SimpleNamespace(id=7, status="OPEN", side="LONG")
    with session_factory() as s:
        st = build_status(s, fake_runner(last_tick=now, ai_trade=trade), now)
    assert st["next_ai"]["agent"] == "Position Manager" and st["next_ai"]["trade_id"] == 7
    assert any("darurat" in w for w in st["watch"])


def test_status_pending_order_waits_for_fill(session_factory):
    trade = SimpleNamespace(id=8, status="PENDING", side="SHORT")
    with session_factory() as s:
        st = build_status(s, fake_runner(last_tick=T0, ai_trade=trade), T0)
    assert st["next_ai"]["agent"] is None and "order" in st["next_ai"]["note"]


def test_status_reentry_watch_and_sl_cooldown(session_factory):
    now = T0
    pending = {"trade_id": 3, "side": "LONG", "sl_price": 99_300.0, "ts": now - 600, "used": False}
    with session_factory() as s:
        save_settings(s, {"sl_cooldown_minutes": 120, "reentry_window_minutes": 60})
        st = build_status(s, fake_runner(last_tick=now, pending=pending), now)
    reentry = [w for w in st["watch"] if "re-entry" in w.lower()]
    assert reentry and "99,300" in reentry[0]
    used = pending | {"used": True}
    with session_factory() as s:
        st = build_status(s, fake_runner(last_tick=now, pending=used), now)
    assert not [w for w in st["watch"] if "re-entry" in w.lower()]
    expired = pending | {"ts": now - 2 * H}
    with session_factory() as s:
        st = build_status(s, fake_runner(last_tick=now, pending=expired), now)
    assert not [w for w in st["watch"] if "re-entry" in w.lower()]


def test_status_last_decisions_and_llm_today(session_factory):
    now = T0 + 6 * H  # 06:40 WIB: all three same-day rows fit after midnight
    with session_factory() as s:
        decision(s, now - 2 * 86400, "Entry Agent", "LONG", "ACCEPTED", 9000)  # another WIB day: not counted
        decision(s, now - 3000, "Entry Agent", "NO_TRADE", "NO_ACTION", 2000)
        decision(s, now - 1000, "Entry Agent", "LONG", "FAILED", None)
        decision(s, now - 500, "Position Manager", "HOLD", "NO_ACTION", 4000, trade_id=1)
        s.add(AIDecision(ts=now - 2500, role="ENTRY", agent="Entry Agent", trigger="HOUR_CLOSE", model="trend-filter",
                         prompt="", raw_response="", action="NO_TRADE", status="NO_ACTION", prompt_tokens=0,
                         completion_tokens=0, latency_ms=None))  # code trend filter: not an LLM call
        s.commit()
        st = build_status(s, fake_runner(last_tick=now), now)
    assert st["last"]["Entry Agent"]["action"] == "LONG" and st["last"]["Entry Agent"]["status"] == "FAILED"
    assert st["last"]["Position Manager"]["latency_ms"] == 4000
    assert st["llm_today"] == {"calls": 3, "failed": 1, "avg_latency_ms": 3000}


def test_status_brake_blocks_next_entry(session_factory):
    now = T0
    with session_factory() as s:
        save_settings(s, {"max_entries_per_day": 1})
        from bot.models import Trade  # local: only this test needs a raw trade row
        s.add(Trade(account="AI", period_id=1, category="FIRST", side="LONG", order_type="MARKET", status="CLOSED",
                    entry_price=PRICE, fill_price=PRICE, sl_initial=99_000.0, sl_current=99_000.0, tp_initial=101_000.0,
                    tp=101_000.0, qty=0.01, qty_open=0.0, leverage=5, liq_price=80_000.0, risk_usdt=10.0, max_hold_hours=24, created_ts=now - 600, closed_ts=now - 300,
                    exit_reason="TP", exit_price=101_000.0, realized_pnl_usdt=10.0, r_multiple=1.0))
        s.commit()
        st = build_status(s, fake_runner(last_tick=now), now)
    assert "entry harian" in st["next_ai"]["blocked"]


def test_planner_decisions_are_not_the_ai_accounts_last_ones(session_factory):
    from bot.models import AIDecision
    from bot.web.process import _run
    from bot.web.status import _last_decision

    def row(ts, account, action):
        return AIDecision(ts=ts, role="MANAGE", agent="Position Manager", trigger="HOUR_CLOSE", model="m", prompt="",
                          raw_response="", action=action, status="NO_ACTION", account=account)

    with session_factory() as s:
        s.add_all([row(T0, "AI", "HOLD"), row(T0 + 60, "AIP", "CLOSE_NOW")])
        s.commit()
        assert _last_decision(s, "Position Manager")["action"] == "HOLD"
        assert _last_decision(s, "Position Manager", "AIP")["action"] == "CLOSE_NOW"
        assert _run(s, None)["started_ts"] == T0


# ---- AI Perencana -----------------------------------------------------------------------------
def with_planner(sf, runner, on=True, **settings):
    with sf() as s:
        save_settings(s, {"planner_enabled": on, "llm_model": "m", **settings})
    broker = PaperBroker("AIP", sf, FeeConfig(0.02, 0.0, 0.02))
    runner.planner = PlannerRunner(sf, broker, FakeAgent(), FakePM(), RecNotifier(), RecHub(), PlanMarket(),
                                   Env(_env_file=None, liq_buffer_pct=0.2))
    runner.planner_broker = broker
    return runner.planner, broker


def planner_status(sf, runner, now):
    with sf() as s:
        return build_status(s, runner, now)["planner"]


def test_status_planner_without_one(session_factory):
    with session_factory() as s:
        st = build_status(s, fake_runner(), T0)["planner"]
    assert st["enabled"] is False and st["switched_on"] is False and st["next_ts"] is None and st["ai_busy"] is None


def test_status_planner_next_check_and_note(session_factory):
    r = fake_runner()
    planner, broker = with_planner(session_factory, r)
    st = planner_status(session_factory, r, T0)
    assert st["enabled"] is True and st["next_ts"] == next_boundary(T0, 900, 8)  # baru mulai: rencana segera
    planner._fresh = False
    st = planner_status(session_factory, r, T0)
    assert st["next_ts"] == next_boundary(T0, H, 8) and "rencana" in st["note"]
    planner.scenarios = [Scenario(**LONG, ts=T0, renewed_ts=T0)]
    assert planner_status(session_factory, r, T0)["note"] == "memantau 1 skenario"
    broker.open(order(), "PLAN", 24, T0, price=PRICE)
    st = planner_status(session_factory, r, T0)
    assert st["next_ts"] == next_boundary(T0, 900, 8) and "posisi LONG" in st["note"]


def test_status_planner_off(session_factory):
    r = fake_runner()
    with_planner(session_factory, r, on=False)
    st = planner_status(session_factory, r, T0)
    assert (st["enabled"], st["switched_on"], st["next_ts"], st["note"]) == (False, False, None, "belum dinyalakan")
    with session_factory() as s:
        save_settings(s, {"planner_enabled": True, "bot_enabled": False})
    st = planner_status(session_factory, r, T0)
    assert (st["enabled"], st["switched_on"], st["note"]) == (False, True, "bot nonaktif")


def test_status_llm_today_counts_the_ai_account_only(session_factory):
    with session_factory() as s:
        decision(s, T0 - 100, "Entry Agent", "LONG", "ACCEPTED", 1000)
        s.add(AIDecision(ts=T0 - 50, role="PLAN", agent="AI Perencana", trigger="HOUR_CLOSE", model="m", prompt="",
                         raw_response="", action="FAILED", status="FAILED", latency_ms=9000, account="AIP"))
        s.commit()
        st = build_status(s, fake_runner(), T0)
    assert st["llm_today"] == {"calls": 1, "failed": 0, "avg_latency_ms": 1000}
