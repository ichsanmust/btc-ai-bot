"""Status card (Dashboard): what the bot is doing now and what it checks next. Read-only, no secrets."""
from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session, defer

from bot import planner_versions
from bot.daily_brake import DayState, brakes_block, load_day_state
from bot.ai.agents import NO_DATA_MODEL, NOT_LLM
from bot.engine import follow, scenario
from bot.engine import planner as plan
from bot.models import FOLLOW_CATEGORIES, AIDecision, Trade
from bot.settings_store import BotSettings, load_settings, once
from bot.timeutil import fmt_wib, next_boundary, wib_day_start

H = 3600
STEP_DELAY = 5  # BotRunner runs the 1h and 4h steps 5 s after the boundary
PLAN_DELAY = 8  # job "15m" (AI Perencana)
AGENTS = ("Entry Agent", "Position Manager")
BRAKE_LABEL = {
    "max_entries": "batas entry harian tercapai",
    "losing_streak": "batas rugi beruntun tercapai",
    "daily_loss": "batas rugi harian tercapai",
    "sl_cooldown": "cooldown setelah SL",
}


# Teks prompt dan jawaban mentah berukuran puluhan KB per baris: jangan diambil bila tidak ditampilkan.
NO_AI_TEXT = (defer(AIDecision.prompt), defer(AIDecision.raw_response))


def _hm(ts: int) -> str:
    return fmt_wib(ts)[11:16]


def last_decision(s: Session, agent: str, account: str = "AI", trade_id: int | None = None) -> dict | None:
    return once(s, ("last_decision", agent, account, trade_id), lambda: _read_last_decision(s, agent, account, trade_id))


def _read_last_decision(s: Session, agent: str, account: str, trade_id: int | None) -> dict | None:
    q = s.query(AIDecision).options(*NO_AI_TEXT).filter(AIDecision.agent == agent, AIDecision.account == account)
    if trade_id is not None:
        q = q.filter(AIDecision.trade_id == trade_id)
    d = q.order_by(AIDecision.ts.desc(), AIDecision.id.desc()).first()
    if d is None:
        return None
    return {"ts": d.ts, "action": d.action, "status": d.status, "trigger": d.trigger, "latency_ms": d.latency_ms,
            "no_data": d.model == NO_DATA_MODEL}


def _llm_today(s: Session, now: int) -> dict:
    """Semua akun: kuota LLM dipakai bersama."""
    day0 = wib_day_start(now)
    q = s.query(AIDecision).filter(AIDecision.ts >= day0, AIDecision.model.notin_(NOT_LLM))
    calls = q.count()
    failed = q.filter(AIDecision.status == "FAILED").count()
    avg = s.query(func.avg(AIDecision.latency_ms)).filter(AIDecision.ts >= day0,
                                                          AIDecision.latency_ms.isnot(None)).scalar()
    return {"calls": calls, "failed": failed, "avg_latency_ms": int(round(avg)) if avg is not None else None}


# ---- AI Perencana (akun AIP); `planner` None bila bot jalan tanpanya ---------------------------
def version_info(s: Session, account: str = "AIP") -> dict:
    """Versi yang berjalan dan jumlah trade yang dibuat di dalamnya."""
    number, start = planner_versions.current(s, account)
    return {"number": number, "started_ts": start or None, "trades": planner_versions.trades_made(s, account)}


def planner_info(s: Session, planner, now: int) -> dict:
    settings = load_settings(s)
    return {"enabled": planner is not None and settings.bot_enabled and settings.planner_enabled,
            "switched_on": settings.planner_enabled,
            "version": version_info(s),
            "scenarios": [] if planner is None else planner.scenario_list(now)}


def planner_day(s: Session, planner, now: int) -> tuple[BotSettings, DayState]:
    """Batas dan hitungan hari ini untuk akun AIP. Tanpa PlannerRunner._brake, yang menulis bot_state."""
    return plan.account_settings(load_settings(s)), load_day_state(s, "AIP", now)


def _brake_text(day: DayState, settings: BotSettings, now: int, category: str) -> str | None:
    brake = brakes_block(day, settings, now, category)
    return None if brake is None else f"Daily Brake: {BRAKE_LABEL.get(brake[0], brake[0])}"


def planner_blocked(s: Session, planner, now: int) -> str | None:
    """Kenapa AI Perencana tidak boleh membuka posisi baru, atau None."""
    settings, day = planner_day(s, planner, now)
    return _brake_text(day, settings, now, plan.CATEGORY)


def planner_next_ts(planner, trade, now: int) -> int:
    """Posisi dan rencana pertama dicek di batas 15 menit; selain itu rencana ditulis tiap pergantian jam."""
    soon = trade is not None or planner._fresh
    return next_boundary(now, scenario.CANDLE_S if soon else H, PLAN_DELAY)


def _planner_status(s: Session, runner, now: int) -> dict:
    planner = getattr(runner, "planner", None)
    info = planner_info(s, planner, now)
    trade = None if planner is None else runner.planner_broker.active_trade()
    next_ts = None
    if planner is not None and (info["enabled"] or trade is not None):
        next_ts = planner_next_ts(planner, trade, now)
    if trade is not None:
        note = (f"mengikuti {follow.FOLLOW_TEXT[trade.category]} dengan trailing stop, {trade.side} #{trade.id}"
                if trade.category in FOLLOW_CATEGORIES
                else f"menjaga posisi {trade.side} #{trade.id}")
    elif not info["switched_on"]:
        note = "belum dinyalakan"
    elif planner is None:
        note = "tidak tersedia"
    elif not info["enabled"]:
        note = "bot nonaktif"
    elif (blocked := planner_blocked(s, planner, now)) is not None:
        note = f"entry ditahan. {blocked}"
    elif info["scenarios"]:
        note = f"memantau {len(info['scenarios'])} skenario"
    else:
        note = "menunggu rencana berikutnya"
    return {"enabled": info["enabled"], "switched_on": info["switched_on"], "next_ts": next_ts, "note": note,
            "ai_busy": None if planner is None else planner.current}


# ---- Lonjakan (akun SPK), tanpa AI ---------------------------------------------------------------
def spike_info(s: Session, runner) -> dict:
    settings = load_settings(s)
    return {"enabled": getattr(runner, "follow", None) is not None and settings.bot_enabled and settings.spike_enabled,
            "switched_on": settings.spike_enabled, "version": version_info(s, follow.ACCOUNT)}


def spike_day(s: Session, now: int) -> tuple[BotSettings, DayState]:
    return follow.account_settings(load_settings(s)), load_day_state(s, follow.ACCOUNT, now)


def spike_blocked(s: Session, now: int) -> str | None:
    settings, day = spike_day(s, now)
    return _brake_text(day, settings, now, follow.SPIKE_CATEGORY)


def spike_trade(runner) -> Trade | None:
    return None if getattr(runner, "follow", None) is None else runner.follow_broker.active_trade()


def _spike_status(s: Session, runner, now: int) -> dict:
    info, trade = spike_info(s, runner), spike_trade(runner)
    if trade is not None:
        note = f"mengikuti {follow.FOLLOW_TEXT[trade.category]} dengan trailing stop, {trade.side} #{trade.id}"
    elif not info["switched_on"]:
        note = "belum dinyalakan"
    elif getattr(runner, "follow", None) is None:
        note = "tidak tersedia"
    elif not info["enabled"]:
        note = "bot nonaktif"
    elif (blocked := spike_blocked(s, now)) is not None:
        note = f"entry ditahan. {blocked}"
    else:
        note = "menunggu lonjakan atau tembus volume kuat"
    return {"enabled": info["enabled"], "switched_on": info["switched_on"], "note": note,
            "next_ts": next_boundary(now, scenario.CANDLE_S, PLAN_DELAY) if info["enabled"] or trade is not None else None}


def build_status(s: Session, runner, now: int) -> dict:
    settings = load_settings(s)
    stream = runner.stream
    last_tick = stream.last_tick_ts
    feed = {"source": "WebSocket" if stream.connected else "REST", "connected": bool(stream.connected),
            "last_tick_age_s": now - last_tick if last_tick else None}

    ai_trade = runner.ai_broker.active_trade()
    next_ts = next_boundary(now, H, STEP_DELAY)
    watch: list[str] = []
    if ai_trade is not None and ai_trade.status == "OPEN":
        next_ai = {"ts": next_ts, "agent": "Position Manager", "trade_id": ai_trade.id, "blocked": None,
                   "note": f"evaluasi posisi {ai_trade.side} #{ai_trade.id}"}
        watch.append(f"Pantau darurat posisi #{ai_trade.id}: gerak melawan, dekat SL, lonjakan volume 5m")
    elif ai_trade is not None:
        next_ai = {"ts": None, "agent": None, "trade_id": ai_trade.id, "blocked": None,
                   "note": f"menunggu order {ai_trade.side} #{ai_trade.id} terisi"}
    else:
        blocked = None
        if not settings.bot_enabled:
            blocked = "bot nonaktif (Setting)"
        else:
            brake = brakes_block(load_day_state(s, "AI", now), settings, next_ts, "FIRST")
            if brake is not None:
                reason = brake[0]
                blocked = f"Daily Brake: {BRAKE_LABEL.get(reason, reason)}"
        next_ai = {"ts": next_ts, "agent": "Entry Agent", "trade_id": None, "blocked": blocked,
                   "note": "cari setup entry"}
        pr = getattr(runner.ai, "pending_reentry", None)
        if pr and not pr.get("used") and settings.bot_enabled:
            until = pr["ts"] + settings.reentry_window_minutes * 60
            if now < until:
                watch.append(f"Re-entry {pr['side']} bila stop-hunt di {pr['sl_price']:,.1f} pulih, "
                             f"sampai {_hm(until)} WIB")
    day = load_day_state(s, "AI", now)
    if day.last_sl_ts is not None:
        cool_until = day.last_sl_ts + settings.sl_cooldown_minutes * 60
        if now < cool_until:
            watch.append(f"Cooldown setelah SL sampai {_hm(cool_until)} WIB (entry pertama ditahan)")

    t1_trade = runner.t1_broker.active_trade()
    t1 = {"next_ts": next_boundary(now, 4 * H, STEP_DELAY),
          "note": f"posisi {t1_trade.side} {t1_trade.status.lower()}" if t1_trade is not None else "tanpa posisi"}
    t1l_broker = getattr(runner, "t1l_broker", None)
    t1l_trade = t1l_broker.active_trade() if t1l_broker is not None else None
    t1l = {"next_ts": t1["next_ts"],
           "note": f"posisi {t1l_trade.side} {t1l_trade.status.lower()}" if t1l_trade is not None else "tanpa posisi"}

    return {
        "now": now,
        "bot_enabled": settings.bot_enabled,
        "feed": feed,
        "ai_busy": getattr(runner.ai, "current", None),
        "next_ai": next_ai,
        "watch": watch,
        "t1": t1,
        "t1l": t1l,
        "last": {agent: last_decision(s, agent) for agent in AGENTS},
        "llm_today": _llm_today(s, now),
        "planner": _planner_status(s, runner, now),
        "spike": _spike_status(s, runner, now),
    }
