"""Status card (Dashboard): what the bot is doing now and what it checks next. Read-only, no secrets."""
from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from bot.daily_brake import brakes_block, load_day_state
from bot.ai.agents import NO_DATA_MODEL, NOT_LLM
from bot.models import AIDecision
from bot.settings_store import load_settings
from bot.timeutil import fmt_wib, next_boundary, wib_day_start

H = 3600
STEP_DELAY = 5  # BotRunner runs the 1h and 4h steps 5 s after the boundary
AGENTS = ("Entry Agent", "Position Manager")
BRAKE_LABEL = {
    "max_entries": "batas entry harian tercapai",
    "losing_streak": "batas rugi beruntun tercapai",
    "daily_loss": "batas rugi harian tercapai",
    "sl_cooldown": "cooldown setelah SL",
}


def _hm(ts: int) -> str:
    return fmt_wib(ts)[11:16]


def _last_decision(s: Session, agent: str, account: str = "AI") -> dict | None:
    d = s.query(AIDecision).filter(AIDecision.agent == agent, AIDecision.account == account).order_by(AIDecision.ts.desc(), AIDecision.id.desc()).first()
    if d is None:
        return None
    return {"ts": d.ts, "action": d.action, "status": d.status, "trigger": d.trigger, "latency_ms": d.latency_ms,
            "no_data": d.model == NO_DATA_MODEL}


def _llm_today(s: Session, now: int) -> dict:
    day0 = wib_day_start(now)
    q = s.query(AIDecision).filter(AIDecision.ts >= day0, AIDecision.model.notin_(NOT_LLM))
    calls = q.count()
    failed = q.filter(AIDecision.status == "FAILED").count()
    avg = s.query(func.avg(AIDecision.latency_ms)).filter(AIDecision.ts >= day0,
                                                          AIDecision.latency_ms.isnot(None)).scalar()
    return {"calls": calls, "failed": failed, "avg_latency_ms": int(round(avg)) if avg is not None else None}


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
        "last": {agent: _last_decision(s, agent) for agent in AGENTS},
        "llm_today": _llm_today(s, now),
    }
