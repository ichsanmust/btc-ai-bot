"""REST API (spec 6.10): read endpoints for the four pages plus settings, periods and auth.
Shared objects live on app.state: session_factory, runner, hub, feed, env. No Env secret is ever returned."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import contextmanager
from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, text
from sqlalchemy.orm import defer

from bot import auth, decision_report, diagnostics, env_settings, llm_connections, planner_versions
from bot.auth import LoginFailed, LoginLocked, check_origin, require_user
from bot.broker import ACTIVE
from bot.daily_brake import AI_ACCOUNTS, load_day_state, reset_brakes
from bot.guard_text import GUARD_REASON_ID, explain_guard_reason, format_number
from bot.exits import CLOSE_KINDS
from bot.events import activity
from bot.ai.agents import TREND_FILTER_MODEL
from bot.engine import scenario
from bot.engine.ai_runner import without_unused_tp
from bot.engine.follow import NAME as SPIKE
from bot.engine.planner import NAME as PLANNER, describe
from bot.market.feed import STEP, TF
from bot.models import (FOLLOW_CATEGORIES, Account, AIDecision, Counterfactual, EquitySnapshot, PaperPeriod, PlanScenario, Trade,
                        TradeEvent)
from bot.performance import account_flows, performance_summary, period_bounds
from bot.settings_store import (PeriodBlocked, current_period, get_state, load_settings, save_settings)
from bot.timeutil import fmt_wib, wib_day_start
from bot.web.process import build_process
from bot.web.status import NO_AI_TEXT, build_status, planner_day, planner_info, spike_day, spike_info, version_info

log = logging.getLogger(__name__)

CANDLE_TTL = 30
MAX_CANDLES = 1500
DEFAULT_CANDLES = 1000
RAW_MAX = 500
EQUITY_POINTS = 1000  # per akun di grafik saldo
TEST_COOLDOWN_S = 5
_TRADE_COLUMNS = [c.name for c in Trade.__table__.columns]

router = APIRouter(prefix="/api")
authed = [Depends(require_user)]
mutating = [Depends(require_user), Depends(check_origin)]


def _now() -> int:
    return int(time.time())


# ---- serializers -------------------------------------------------------------
def trade_dict(t: Trade) -> dict:
    d = without_unused_tp({k: getattr(t, k) for k in _TRADE_COLUMNS})
    if t.status != "CLOSED":  # before CLOSED the column holds banked gross PnL, not net
        d["realized_pnl_usdt"] = None
    return d


def _loads(raw: str | None):
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def _guard_text(d: AIDecision) -> str | None:
    return explain_guard_reason(d.guard_reason, _loads(d.guard_detail)) if d.guard_reason else None


def decision_dict(d: AIDecision) -> dict:
    """For lists: no prompt, raw response capped at RAW_MAX characters. GET /decisions/{id} has both in full."""
    return {"id": d.id, "ts": d.ts, "role": d.role, "agent": d.agent, "trigger": d.trigger, "model": d.model,
            "action": d.action, "status": d.status, "guard_reason": d.guard_reason,
            "guard_detail": _loads(d.guard_detail),
            "guard_text": _guard_text(d), "parsed": _loads(d.parsed),
            "raw_response": (d.raw_response or "")[:RAW_MAX], "prompt_tokens": d.prompt_tokens,
            "completion_tokens": d.completion_tokens, "latency_ms": d.latency_ms, "trade_id": d.trade_id,
            "account": d.account}


_SCENARIO_FIELDS = ("id", "ts", "renewed_ts", "side", "zone_low", "zone_high", "confirm_price", "stop_loss",
                    "take_profit", "invalid_price", "reason", "state", "touched_ts", "ended_ts", "end_reason",
                    "trade_id")


def scenario_dict(row: PlanScenario) -> dict:
    """end_reason berupa kode penolakan, atau sudah berupa kalimat."""
    end = row.end_reason
    return {k: getattr(row, k) for k in _SCENARIO_FIELDS} | {
        "end_text": explain_guard_reason(end) if end in GUARD_REASON_ID else end}


def plan_outcomes(s, ids: list[int]) -> dict[int, dict]:
    """Nasib rencana per keputusan: jadi posisi, lalu masih menunggu, lalu yang terakhir berakhir. Skenario yang ditolak
    Risk Guard tidak ikut: bila semuanya ditolak, status keputusannya sudah REJECTED."""
    def rank(row: PlanScenario) -> tuple:
        return row.state == scenario.ENTERED, row.state in scenario.LIVE, row.ended_ts or 0, row.id

    best: dict[int, PlanScenario] = {}
    for row in s.query(PlanScenario).filter(PlanScenario.decision_id.in_(ids), PlanScenario.state != scenario.REJECTED):
        if row.decision_id not in best or rank(row) > rank(best[row.decision_id]):
            best[row.decision_id] = row
    return {k: {f: scenario_dict(row)[f] for f in ("state", "end_text", "trade_id")} for k, row in best.items()}


def kept_plans(s, keeps: list[AIDecision]) -> dict[int, dict]:
    """KEEP yang meneruskan rencana: jam rencana itu ditulis. Tanpa isi bila skenarionya sudah berakhir saat AI
    menjawab, jadi tidak ada yang diteruskan."""
    if not keeps:
        return {}
    plans = (s.query(AIDecision.id, AIDecision.ts, func.max(PlanScenario.renewed_ts))
             .join(PlanScenario, PlanScenario.decision_id == AIDecision.id)
             .filter(AIDecision.id < max(d.id for d in keeps), AIDecision.status == "ACCEPTED")
             .group_by(AIDecision.id, AIDecision.ts).order_by(AIDecision.id).all())
    out = {}
    for d in keeps:
        plan = next((p for p in reversed(plans) if p[0] < d.id), None)
        if plan is not None and plan[2] >= d.ts:  # KEEP memperpanjang skenarionya
            out[d.id] = {"state": "KEPT", "plan_at": fmt_wib(plan[1])[11:16]}
    return out


def event_dict(e: TradeEvent) -> dict:
    return {"id": e.id, "trade_id": e.trade_id, "ts": e.ts, "kind": e.kind, "actor": e.actor, "price": e.price,
            "detail": _loads(e.detail) or {}, "decision_id": e.decision_id}


def _event_text(e: TradeEvent) -> str:
    return f"{e.kind} @ {e.price:.1f}" if e.price is not None else e.kind


def _decision_activity(d: AIDecision) -> dict:
    reason = (_loads(d.parsed) or {}).get("reason") or d.guard_reason or ""
    text_ = f"{d.action} - {reason}" if reason else d.action
    level = "warn" if d.status in ("REJECTED", "FAILED") else "info"
    out = {"actor": d.agent, "text": text_, "ts": d.ts, "level": level, "trade_id": d.trade_id, "account": d.account}
    if d.guard_reason:
        out["guard_reason"] = d.guard_reason
        out["guard_text"] = _guard_text(d)
        detail = _loads(d.guard_detail)
        if detail:
            out["guard_detail"] = detail
    return out


def _scenario_activity(s, limit: int) -> list[dict]:
    """Kejadian skenario yang tidak punya baris keputusan sendiri: zona tersentuh, batal, habis, ditolak, dihapus."""
    row = PlanScenario
    touched = s.query(row).filter(row.touched_ts.isnot(None)).order_by(row.touched_ts.desc(), row.id.desc())
    ended = (s.query(row, AIDecision.status).join(AIDecision, AIDecision.id == row.decision_id)
             .filter(row.state.in_((scenario.INVALID, scenario.EXPIRED, scenario.REJECTED, scenario.DROPPED)))
             .order_by(row.ended_ts.desc(), row.id.desc()))

    def item(ts: int, text_: str, **extra) -> dict:
        return {"actor": PLANNER, "text": text_, "ts": ts, "level": "info", "trade_id": None, "account": "AIP"} | extra

    out = [item(x.touched_ts, f"{describe(x)}: harga masuk zona, menunggu konfirmasi 15 menit")
           for x in touched.limit(limit)]
    dropped = set()
    for x, plan_status in ended.limit(limit):
        if x.state == scenario.INVALID:
            out.append(item(x.ended_ts, f"{describe(x)}: batal, harga menembus {format_number(x.invalid_price)}"))
        elif x.state == scenario.EXPIRED:
            out.append(item(x.ended_ts, f"{describe(x)}: kedaluwarsa"))
        elif x.state == scenario.REJECTED:
            at_entry = x.touched_ts is not None
            if at_entry or plan_status == "ACCEPTED":  # rencana yang ditolak seluruhnya sudah punya baris keputusan
                text_ = (f"{PLANNER} {x.side}: entry skenario ditolak" if at_entry
                         else f"{PLANNER}: skenario {describe(x)} ditolak")
                out.append(item(x.ended_ts, text_, actor="Risk Guard", level="warn", guard_reason=x.end_reason,
                                guard_text=explain_guard_reason(x.end_reason)))
        elif x.end_reason != "AI tidak melihat peluang" and (x.ended_ts, x.end_reason) not in dropped:
            dropped.add((x.ended_ts, x.end_reason))  # semua skenario dihapus bersama: satu baris
            out.append(item(x.ended_ts, f"Skenario dihapus: {x.end_reason}"))
    return out


# ---- auth --------------------------------------------------------------------
class LoginBody(BaseModel):
    username: str
    password: str


class VersionBody(BaseModel):
    number: int  # versi yang ditutup, seperti yang tampil di halaman


class PeriodBody(BaseModel):
    number: int  # periode yang ditutup, seperti yang tampil di halaman


class PasswordBody(BaseModel):
    old: str
    new: str


@router.post("/login", dependencies=[Depends(check_origin)])
def post_login(body: LoginBody, request: Request):
    # Sync def on purpose: auth.login holds a threading.Lock around PBKDF2 (runs in the threadpool).
    with request.app.state.session_factory() as s:
        try:
            token = auth.login(s, body.username, body.password, _now(), request.app.state.login_limiter,
                               request.client.host if request.client else "")
        except LoginLocked:
            raise HTTPException(429, "login terkunci sementara, coba lagi nanti") from None
        except LoginFailed:
            raise HTTPException(401, "username atau password salah") from None
    resp = JSONResponse({"ok": True})
    auth.set_session_cookie(resp, token, secure=request.app.state.env.cookie_secure)
    return resp


@router.post("/logout", dependencies=[Depends(check_origin)])
def post_logout(request: Request):
    token = request.cookies.get(auth.COOKIE_NAME)
    if token:
        with request.app.state.session_factory() as s:
            auth.logout(s, token)
    resp = JSONResponse({"ok": True})
    auth.clear_session_cookie(resp)
    return resp


@router.post("/password", dependencies=[Depends(check_origin)])
def post_password(body: PasswordBody, request: Request, user=Depends(require_user)):
    with request.app.state.session_factory() as s:
        try:
            auth.change_password(s, user, body.old, body.new, _now(), request.cookies.get(auth.COOKIE_NAME))
        except LoginFailed:
            raise HTTPException(400, "password lama salah") from None
        except ValueError as e:
            raise HTTPException(422, f"new: {e}") from None
    return {"ok": True}


# ---- health ------------------------------------------------------------------
@router.get("/health")
async def get_health(request: Request):
    """Public. Never raises: 503 when the database check fails."""
    st = request.app.state
    try:
        with st.session_factory() as s:
            s.execute(text("SELECT 1"))
        db = True
    except Exception:
        log.warning("health: database check failed")
        db = False
    body = {"status": "degraded", "feed_connected": None, "last_tick_age_s": None, "loops_ok": False}
    if st.runner is not None:
        try:
            body.update(st.runner.health())
        except Exception:
            log.exception("health: runner.health() failed")
            body["status"] = "degraded"
    body["db"] = db
    if not db:
        body["status"] = "degraded"
    return JSONResponse(body, status_code=200 if db else 503)


# ---- dashboard -----------------------------------------------------------------
ACCOUNTS = ("AI", "AIP", "SPK", "T1", "T1L")  # AIP = AI Perencana, SPK = Lonjakan, T1L = T1-LONG (T1 tanpa short)

def _position(s, runner, account: str, price: float | None) -> dict | None:
    t = (s.query(Trade).filter(Trade.account == account, Trade.status.in_(ACTIVE))
         .order_by(Trade.id.desc()).first())
    if t is None:
        return None
    d = trade_dict(t)
    d["unrealized_r"] = None
    if runner is not None and price is not None and t.status == "OPEN":
        broker = {"AI": runner.ai_broker, "AIP": getattr(runner, "planner_broker", None),
                  "SPK": getattr(runner, "follow_broker", None), "T1": runner.t1_broker,
                  "T1L": getattr(runner, "t1l_broker", None)}.get(account)
        if broker is not None:
            d["unrealized_r"] = broker.unrealized_r(t, price)
    return d


def _brakes(settings, day, now: int) -> dict:
    return {
        "entries": day.entries, "max_entries": settings.max_entries_per_day,
        "losing_streak": day.losing_streak, "max_losing_streak": settings.max_losing_streak,
        "realized_today_pct": 100 * day.realized_pnl_usdt / day.start_equity if day.start_equity else 0.0,
        "max_daily_loss_pct": settings.max_daily_loss_pct,
        "reset_ts": wib_day_start(now) + 86400,
    }


def _all_brakes(s, runner, now: int) -> dict:
    """Daily Brake per akun, masing-masing dengan batas dan hitungannya sendiri."""
    return {
        "AI": _brakes(load_settings(s), load_day_state(s, "AI", now), now),
        "AIP": _brakes(*planner_day(s, getattr(runner, "planner", None), now), now),
        "SPK": _brakes(*spike_day(s, now), now),
    }


@router.get("/state", dependencies=authed)
async def get_state_(request: Request):
    st = request.app.state
    runner = st.runner
    price = getattr(runner, "price", None)
    now = _now()
    with st.session_factory() as s:
        settings = load_settings(s)
        period = current_period(s)
        return {
            "bot_enabled": settings.bot_enabled,
            "price": price,
            "feed_connected": bool(runner is not None and runner.stream.connected),
            "accounts": {name: account_flows(s, name, period.id) for name in ACCOUNTS},
            "period": {"id": period.id, "started_ts": period.started_ts},
            "positions": {name: _position(s, runner, name, price) for name in ACCOUNTS},
            "t1_arm": get_state(s, "t1_arm"),
            "t1l_arm": get_state(s, "t1l_arm"),
            "brakes": _all_brakes(s, runner, now),
            "planner": planner_info(s, getattr(runner, "planner", None), now),
            "spike": spike_info(s, runner),
        }


@router.get("/status", dependencies=authed)
async def get_status(request: Request):
    st = request.app.state
    with st.session_factory() as s:
        return build_status(s, st.runner, _now())


@router.get("/process", dependencies=authed)
async def get_process(request: Request, account: Literal["AI", "AIP", "SPK", "auto"] = "AI"):
    st = request.app.state
    with st.session_factory() as s:
        return build_process(s, st.runner, _now(), account)


@router.get("/candles", dependencies=authed)
async def get_candles(request: Request, tf: Literal["1m", "5m", "15m", "1h", "4h", "1d"] = "1h",
                      start: int | None = None, end: int | None = None,
                      limit: int = Query(DEFAULT_CANDLES, ge=1, le=MAX_CANDLES)):
    """Without start: the newest `limit` candles."""
    feed, cache = request.app.state.feed, request.app.state.candle_cache
    if feed is None:
        raise HTTPException(503, "Market Feed tidak tersedia")
    interval = TF[tf]
    step = STEP[interval]
    now = _now()
    end = (end if end is not None else now) // step * step
    start = (start if start is not None else end - (limit - 1) * step) // step * step
    start = max(start, end - (MAX_CANDLES - 1) * step)
    key = (tf, start, end)
    hit = cache.get(key)
    if hit is not None and now - hit[0] < CANDLE_TTL:
        return hit[1]
    try:
        candles = await feed.klines(interval, start, end)
    except Exception as e:
        log.warning("candles %s failed: %s", tf, type(e).__name__)
        raise HTTPException(502, "Market Feed gagal") from None
    out = [asdict(c) for c in candles if start <= c.time <= end][-MAX_CANDLES:]
    for k in [k for k, (ts, _) in cache.items() if now - ts >= CANDLE_TTL]:
        del cache[k]
    cache[key] = (now, out)
    return out


def _marker_kind(kind: str) -> str:
    if kind == "FILLED":
        return "ENTRY"
    return "EXIT" if kind in CLOSE_KINDS else "ACTION"


@router.get("/markers", dependencies=authed)
async def get_markers(request: Request, start: int, end: int, account: Literal["AI", "AIP", "SPK", "T1", "T1L"] = "AI"):
    with request.app.state.session_factory() as s:
        rows = (s.query(TradeEvent, Trade).join(Trade, Trade.id == TradeEvent.trade_id)
                .filter(Trade.account == account, TradeEvent.ts >= start, TradeEvent.ts <= end)
                .order_by(TradeEvent.ts, TradeEvent.id).all())
        return [{"time": e.ts, "kind": _marker_kind(e.kind), "side": t.side, "text": f"{e.actor}: {_event_text(e)}",
                 "trade_id": t.id, "price": e.price} for e, t in rows]


@router.get("/activity", dependencies=authed)
async def get_activity(request: Request, limit: int = Query(50, ge=1, le=200)):
    with request.app.state.session_factory() as s:
        # rencana yang diteruskan (KEEP) hanya tampil di Aktivitas live
        decisions = (s.query(AIDecision).options(*NO_AI_TEXT).filter(~((AIDecision.role == "PLAN") & (AIDecision.action == "KEEP")))
                     .order_by(AIDecision.ts.desc(), AIDecision.id.desc()).limit(limit).all())
        events = (s.query(TradeEvent, Trade.account).join(Trade, Trade.id == TradeEvent.trade_id)
                  # SL trade ikut lonjakan digeser tiap 5 menit: terlihat di chart dan Audit, bukan di sini
                  .filter(~(Trade.category.in_(FOLLOW_CATEGORIES) & (TradeEvent.kind == "SL_MOVED") & (TradeEvent.actor == "Trailing Stop")))
                  .order_by(TradeEvent.ts.desc(), TradeEvent.id.desc()).limit(limit).all())
        decision_ts = {d.id: d.ts for d in decisions}
        ranked = [((d.ts, 0), _decision_activity(d)) for d in decisions]
        for e, account in events:
            parent_ts = decision_ts.get(e.decision_id) if e.decision_id is not None else None
            sort_ts = max(e.ts, parent_ts) if parent_ts is not None else e.ts
            ranked.append(((sort_ts, 1),
                           {"actor": e.actor, "text": _event_text(e), "ts": e.ts, "level": "info",
                            "trade_id": e.trade_id, "account": account}))
        ranked += [((item["ts"], 0), item) for item in _scenario_activity(s, limit)]
    ranked.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in ranked[:limit]]


# ---- audit -------------------------------------------------------------------
@router.get("/trades", dependencies=authed)
async def get_trades(request: Request, account: Literal["AI", "AIP", "SPK", "T1", "T1L"] | None = None,
                     category: str | None = None,
                     outcome: Literal["win", "loss"] | None = None, start: int | None = None,
                     end: int | None = None, period: int | None = None, before: int | None = None,
                     page: int | None = Query(None, ge=1, le=1_000_000), limit: int = Query(100, ge=1, le=500)):
    """Newest first. before = the last trade id already shown. With page: {"items", "total"} of that page."""
    with request.app.state.session_factory() as s:
        q = s.query(Trade)
        if account:
            q = q.filter(Trade.account == account)
        if category:
            q = q.filter(Trade.category == category)
        if outcome == "win":
            q = q.filter(Trade.status == "CLOSED", Trade.r_multiple > 0)
        elif outcome == "loss":
            q = q.filter(Trade.status == "CLOSED", Trade.r_multiple <= 0)
        if start is not None:
            q = q.filter(Trade.created_ts >= start)
        if end is not None:
            q = q.filter(Trade.created_ts <= end)
        if period is not None:
            q = q.filter(Trade.period_id == period)
        if before is not None:
            q = q.filter(Trade.id < before)
        rows = q.order_by(Trade.id.desc()).limit(limit)
        if page is None:
            return [trade_dict(t) for t in rows]
        return {"items": [trade_dict(t) for t in rows.offset((page - 1) * limit)], "total": q.count()}


@router.get("/trades/{trade_id}", dependencies=authed)
async def get_trade(request: Request, trade_id: int):
    with request.app.state.session_factory() as s:
        t = s.get(Trade, trade_id)
        if t is None:
            raise HTTPException(404, "trade tidak ditemukan")
        events = s.query(TradeEvent).filter(TradeEvent.trade_id == t.id).order_by(TradeEvent.ts, TradeEvent.id)
        cond = AIDecision.trade_id == t.id
        if t.entry_decision_id is not None:
            cond = or_(cond, AIDecision.id == t.entry_decision_id)
        decisions = s.query(AIDecision).options(defer(AIDecision.prompt)).filter(cond).order_by(AIDecision.ts, AIDecision.id)
        cf = s.get(Counterfactual, t.id)
        return {
            "trade": trade_dict(t),
            "events": [event_dict(e) for e in events],
            "decisions": [decision_dict(d) for d in decisions],
            "counterfactual": None if cf is None else {
                "first_action": cf.first_action, "first_action_ts": cf.first_action_ts,
                "actual_r": cf.actual_r, "hold_r": cf.hold_r, "resolved": cf.resolved},
        }


@router.get("/decisions", dependencies=authed)
async def get_decisions(request: Request, agent: str | None = None, status: str | None = None,
                        role: str | None = None, no_trade: bool = False, skipped: bool = True,
                        before: int | None = None, limit: int = Query(100, ge=1, le=500),
                        account: Literal["AI", "AIP"] | None = None):
    """Newest first. no_trade=true: Entry Agent calls that produced no trade (NO_ACTION / REJECTED / FAILED).
    skipped=false: without the hours the trend filter skipped (the AI was not called). before = the last
    decision id already shown."""
    with request.app.state.session_factory() as s:
        q = s.query(AIDecision).options(defer(AIDecision.prompt))
        if no_trade:
            q = q.filter(AIDecision.agent == "Entry Agent",
                         AIDecision.status.in_(("NO_ACTION", "REJECTED", "FAILED")))
        if account:
            q = q.filter(AIDecision.account == account)
        if agent:
            q = q.filter(AIDecision.agent == agent)
        if status:
            q = q.filter(AIDecision.status == status)
        if role:
            q = q.filter(AIDecision.role == role)
        if not skipped:
            q = q.filter(AIDecision.model != TREND_FILTER_MODEL)
        if before is not None:
            last = s.get(AIDecision, before)
            if last is None:
                raise HTTPException(404, "keputusan tidak ditemukan")
            q = q.filter(or_(AIDecision.ts < last.ts, and_(AIDecision.ts == last.ts, AIDecision.id < last.id)))
        rows = q.order_by(AIDecision.ts.desc(), AIDecision.id.desc()).limit(limit).all()
        outcomes = plan_outcomes(s, [d.id for d in rows if d.role == "PLAN"])
        outcomes |= kept_plans(s, [d for d in rows if d.role == "PLAN" and d.action == "KEEP"])
        return [decision_dict(d) | ({"outcome": outcomes.get(d.id)} if d.role == "PLAN" else {}) for d in rows]


@router.get("/decisions/{decision_id}", dependencies=authed)
async def get_decision(request: Request, decision_id: int):
    with request.app.state.session_factory() as s:
        d = s.get(AIDecision, decision_id)
        if d is None:
            raise HTTPException(404, "keputusan tidak ditemukan")
        out = decision_dict(d) | {"raw_response": d.raw_response or "", "prompt": d.prompt or ""}
        if d.role == "PLAN":
            rows = s.query(PlanScenario).filter(PlanScenario.decision_id == d.id).order_by(PlanScenario.id)
            out["scenarios"] = [scenario_dict(x) for x in rows]
        return out


# ---- performance and periods -------------------------------------------------
def _period_id(s, period: str) -> int | None:
    """None = all periods."""
    if period == "all":
        return None
    if period == "current":
        return current_period(s).id
    if not period.isdigit():
        raise HTTPException(422, "period: harus current, all, atau id")
    if s.get(PaperPeriod, int(period)) is None:
        raise HTTPException(404, "periode tidak ditemukan")
    return int(period)


@router.get("/performance", dependencies=authed)
async def get_performance(request: Request, period: str = "current"):
    with request.app.state.session_factory() as s:
        out = performance_summary(s, _period_id(s, period))
        out["planner"]["decisions"] = decision_report.by_version(s)
        out["spike"]["moves"] = decision_report.followed_moves(s)
        return out


@router.get("/equity", dependencies=authed)
async def get_equity(request: Request, period: str = "current"):
    """Hourly paper equity (balance + open PnL) per account as [ts, usdt], thinned to EQUITY_POINTS."""
    with request.app.state.session_factory() as s:
        q = s.query(EquitySnapshot.account, EquitySnapshot.ts, EquitySnapshot.balance, EquitySnapshot.unrealized)
        start, end = period_bounds(s, _period_id(s, period))
        if start is not None:
            q = q.filter(EquitySnapshot.ts >= start)
        if end is not None:
            q = q.filter(EquitySnapshot.ts < end)
        out: dict[str, list] = {name: [] for name in ACCOUNTS}
        for account, ts, balance, unrealized in q.order_by(EquitySnapshot.ts, EquitySnapshot.id):
            if account in out:
                out[account].append([ts, round(balance + unrealized, 2)])
    for account, pts in out.items():
        every = max(1, -(-len(pts) // EQUITY_POINTS))
        out[account] = pts[::-1][::every][::-1]  # dari belakang, supaya titik terbaru selalu ikut
    return out


@router.get("/periods", dependencies=authed)
async def get_periods(request: Request):
    with request.app.state.session_factory() as s:
        return [{"id": p.id, "started_ts": p.started_ts}
                for p in s.query(PaperPeriod).order_by(PaperPeriod.id.desc())]


ACCOUNT_NAMES = {"AI": "AI", "AIP": PLANNER, "SPK": SPIKE, "T1": "T1", "T1L": "T1-LONG"}


@router.post("/periods", dependencies=mutating, status_code=201)
async def post_period(request: Request, body: PeriodBody):
    """Mulai bersama: tutup semua posisi dan order di harga live, lalu periode baru untuk semua akun. Halaman yang
    masih menampilkan periode lama ditolak."""
    st = request.app.state

    def check() -> None:
        with st.session_factory() as s:
            running = current_period(s).id
            if body.number != running:
                raise HTTPException(409, f"sekarang sudah periode #{running}")

    check()
    runner = st.runner
    if runner is None or not runner.synced():
        raise HTTPException(409, NO_LIVE_PRICE)
    await _live_price(runner)  # juga tanpa posisi: level T1 tidak boleh terisi oleh harga sebelum tombol ditekan
    check()  # permintaan lain bisa selesai lebih dulu selama menunggu harga
    now = _now()
    try:
        out = runner.start_period(now, runner.price)
    except PeriodBlocked as e:
        raise HTTPException(409, str(e)) from None
    with st.session_factory() as s:
        equity = load_settings(s).paper_start_equity
    lines = [f"Periode paper #{out['id']} dimulai dari web",
             f"Saldo AI, {PLANNER}, {SPIKE}, T1, dan T1-LONG kembali ke {format_number(equity)} USDT. Daily Brake dihitung dari awal."]
    for x in out["ended"]:
        what = f"{ACCOUNT_NAMES[x['account']]} {x['side']} #{x['trade_id']}"
        lines.append(f"{what}: order dibatalkan" if x["r"] is None
                     else f"{what}: ditutup, " + f"{x['r']:+.2f}R".replace("-", "\u2212"))
    lines += [f"{ACCOUNT_NAMES[a]} versi {n} dimulai." for a, n in out["versions"].items()]
    text = "\n".join(lines)
    st.hub.publish("activity", activity("Paper Broker", text, now, "warn"))
    try:
        await runner.notifier.send(text)
    except Exception:  # Telegram trouble must not fail the new period
        log.warning("period notice failed", exc_info=True)
    return out


NO_LIVE_PRICE = "harga live belum tersedia, coba lagi sebentar"
LIVE_PRICE_TIMEOUT_S = 8  # tutup manual dan periode baru menunggu harga live berikutnya paling lama selama ini


async def _live_price(runner) -> None:
    """Harga terakhir bisa berumur sampai 60 detik; SL dan TP di harga baru diperiksa lebih dulu."""
    try:
        await asyncio.wait_for(runner.wait_price(), LIVE_PRICE_TIMEOUT_S)
    except TimeoutError:
        raise HTTPException(409, "harga live sedang tidak masuk, coba lagi sebentar") from None


async def _ai_trade(request: Request, trade_id: int):
    """(BotRunner, engine of the trade's account), once an AI account's trade may be changed by hand. The baselines run
    on fixed rules only."""
    runner = request.app.state.runner
    with request.app.state.session_factory() as s:
        t = s.get(Trade, trade_id)
        if t is None:
            raise HTTPException(404, "trade tidak ditemukan")
        account = t.account
    if account not in AI_ACCOUNTS or (runner is not None and account not in runner.ai_engines()):
        raise HTTPException(409, "hanya posisi AI, AI Perencana, dan Lonjakan yang bisa diubah manual")
    if runner is None or runner.price is None or not runner.synced():
        raise HTTPException(409, NO_LIVE_PRICE)
    await _live_price(runner)
    return runner, runner.ai_engines()[account]


@router.post("/trades/{trade_id}/close", dependencies=mutating)
async def post_trade_close(request: Request, trade_id: int):
    runner, engine = await _ai_trade(request, trade_id)
    try:
        await engine.close_manual(trade_id, runner.price, _now())
    except ValueError:
        raise HTTPException(409, "posisi sudah tidak terbuka") from None
    return {"ok": True}


@router.post("/trades/{trade_id}/cancel", dependencies=mutating)
async def post_trade_cancel(request: Request, trade_id: int):
    _, engine = await _ai_trade(request, trade_id)
    try:
        await engine.cancel_manual(trade_id, _now())
    except ValueError:
        raise HTTPException(409, "order sudah terisi atau selesai") from None
    return {"ok": True}


BRAKE_RESET_TEXT = {
    "AI": "Daily Brake AI di-reset dari web\nEntry, rugi berturut, rugi harian, dan cooldown SL dihitung ulang dari "
          "sekarang.",
    **{a: f"Daily Brake {name} di-reset dari web\nEntry, rugi berturut, dan rugi harian dihitung ulang dari sekarang."
       for a, name in (("AIP", PLANNER), ("SPK", SPIKE))},
}


@router.post("/brakes/reset", dependencies=mutating)
async def post_brakes_reset(request: Request, account: str):
    """Satu akun saja; akun yang lain tidak berubah."""
    if account not in AI_ACCOUNTS:
        raise HTTPException(422, "account: harus AI, AIP, atau SPK")
    st = request.app.state
    now = _now()
    with st.session_factory() as s:
        reset_brakes(s, now, (account,))
        brakes = _all_brakes(s, st.runner, now)
    st.hub.publish("activity", activity("Daily Brake", BRAKE_RESET_TEXT[account], now, "warn", account=account))
    try:
        await st.runner.notifier.send(BRAKE_RESET_TEXT[account])
    except Exception:  # Telegram trouble must not fail the reset
        log.warning("brake reset notice failed", exc_info=True)
    return brakes


@router.post("/versions", dependencies=mutating, status_code=201)
async def post_version(request: Request, body: VersionBody, account: Literal["AIP", "SPK"]):
    """Mulai versi baru AI Perencana atau Lonjakan: hasil dan rapornya dihitung lagi dari nol. Halaman yang masih
    menampilkan versi lama ditolak."""
    st = request.app.state
    now, name = _now(), ACCOUNT_NAMES[account]
    with st.session_factory() as s:
        running = planner_versions.current(s, account)[0]
        if body.number != running:
            raise HTTPException(409, f"sekarang sudah versi {running}")
        trades, total = planner_versions.results(s, account)
        try:
            number = planner_versions.start_new_version(s, now, account=account)
        except planner_versions.VersionEmpty as e:
            raise HTTPException(409, str(e)) from None
        out = version_info(s, account)
    total_text = f"{total:+.2f}".replace("-", "\u2212")
    text = (f"{name} versi {number} dimulai dari web\nVersi {number - 1}: {trades} trade, {total_text}R. Posisi yang "
            f"masih terbuka tetap dijaga dan hasilnya masuk versi {number - 1}.")
    st.hub.publish("activity", activity(name, text, now, "warn", account=account))
    try:
        await st.runner.notifier.send(text)
    except Exception:  # Telegram trouble must not fail the new version
        log.warning("version notice failed", exc_info=True)
    return out


# ---- settings ----------------------------------------------------------------
def _sync_rules(request: Request) -> None:
    runner = request.app.state.runner
    if runner is not None:
        runner.sync_rules()


@router.get("/settings", dependencies=authed)
async def get_settings(request: Request):
    with request.app.state.session_factory() as s:
        return asdict(load_settings(s)) | env_settings.public(s, request.app.state.env)


@router.post("/settings", dependencies=mutating)
async def post_settings(request: Request, changes: dict):
    st = request.app.state
    if "llm_model" in changes:  # mengikuti koneksi aktif
        raise HTTPException(422, "llm_model: diatur lewat koneksi AI")
    with st.session_factory() as s:
        try:  # keduanya divalidasi sebelum ada yang disimpan
            infra = env_settings.validate({k: v for k, v in changes.items() if k in env_settings.KEYS})
            saved = save_settings(s, {k: v for k, v in changes.items() if k not in env_settings.KEYS})
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        if infra:
            env_settings.save(s, infra)
            st.runner.apply_env_settings(infra)
        _sync_rules(request)  # sesudah env live diperbarui
        return asdict(saved) | env_settings.public(s, st.env)


# ---- connection tests (Setting page) ----------------------------------------
def _cooldown(request: Request, name: str) -> None:
    last = request.app.state.diag_last
    now = time.monotonic()
    if now - last.get(name, -TEST_COOLDOWN_S) < TEST_COOLDOWN_S:
        raise HTTPException(429, f"tunggu {TEST_COOLDOWN_S} detik sebelum tes lagi")
    last[name] = now


@router.post("/test/telegram", dependencies=mutating)
async def post_test_telegram(request: Request):
    _cooldown(request, "telegram")
    env = request.app.state.env
    return await diagnostics.check_telegram(env.telegram_bot_token, env.telegram_chat_id)


# ---- koneksi LLM (halaman Setting) -------------------------------------------
@contextmanager
def _llm_errors():
    try:
        yield
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    except llm_connections.NotReady as e:
        raise HTTPException(409, str(e)) from None


@router.get("/llm", dependencies=authed)
async def get_llm(request: Request):
    with request.app.state.session_factory() as s:
        return llm_connections.public(s)


@router.post("/llm", dependencies=mutating, status_code=201)
async def post_llm(request: Request, data: dict):
    with request.app.state.session_factory() as s, _llm_errors():
        llm_connections.save(s, data)
        return llm_connections.public(s)


@router.put("/llm/{conn_id}", dependencies=mutating)
async def put_llm(request: Request, conn_id: int, data: dict):
    with request.app.state.session_factory() as s, _llm_errors():
        llm_connections.save(s, data, conn_id)
        _sync_rules(request)
        return llm_connections.public(s)


@router.delete("/llm/{conn_id}", dependencies=mutating)
async def delete_llm(request: Request, conn_id: int):
    with request.app.state.session_factory() as s, _llm_errors():
        llm_connections.delete(s, conn_id)
        _sync_rules(request)
        return llm_connections.public(s)


@router.post("/llm/{conn_id}/activate", dependencies=mutating)
async def post_llm_activate(request: Request, conn_id: int):
    with request.app.state.session_factory() as s, _llm_errors():
        c = llm_connections.activate(s, conn_id)
        _sync_rules(request)
        log.info("koneksi LLM aktif: %s (%s)", c.name, c.model)
        return llm_connections.public(s)


@router.post("/llm/{conn_id}/test", dependencies=mutating)
async def post_llm_test(request: Request, conn_id: int):
    _cooldown(request, "llm")
    with request.app.state.session_factory() as s, _llm_errors():
        c = llm_connections.get(s, conn_id)
        client, model = llm_connections.client_for(c), c.model
    return await diagnostics.check_llm(client, model)

