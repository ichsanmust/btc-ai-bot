"""AI account orchestration: Trigger Watcher timing -> Entry Agent / Position Manager ->
Risk Guard + Daily Brake -> Paper Broker, with Trailing Stop, Notifier and EventHub (spec 6.2-6.7)."""
from __future__ import annotations

import asyncio
import math
from typing import Protocol

from bot.broker import BrokerEvent, PaperBroker
from bot.daily_brake import brakes_block, load_day_state
from bot.engine.trigger_watcher import (
    EMERGENCY_MOVE, EMERGENCY_NEAR_SL, EMERGENCY_VOLUME, HOUR_CLOSE, STOP_HUNT,
    adverse_move, emergency_allowed, near_sl, stop_hunt, volume_spike,
)
from bot.events import EventHub, activity
from bot.market.types import Candle
from bot.models import Account, Counterfactual, Trade
from bot.notifier import (
    Notifier, fmt_brakes, fmt_closed, fmt_error, fmt_expired, fmt_filled, fmt_manage, fmt_order,
    fmt_rejected, fmt_tp_released,
)
from bot.risk_guard import EntryProposal, check_entry, check_release_tp, check_tighten_sl, release_lock_sl
from bot.settings_store import BotSettings, get_state, load_settings, set_state
from bot.timeutil import wib_day_start
from bot.trailing import apply_trailing

ACCOUNT = "AI"
TICK_WINDOW = 900  # adverse_move looks at the last 15 minutes
CLOSE_KINDS = ("SL", "TP", "TRAIL", "LIQUIDATION", "TIME", "AI_CLOSE")
_TRADE_FIELDS = ("id", "category", "side", "order_type", "status", "entry_price", "fill_price", "sl_initial",
                 "sl_current", "tp_initial", "tp", "trail_active", "qty", "qty_open", "leverage", "liq_price",
                 "risk_usdt", "created_ts", "expires_ts", "filled_ts", "deadline_ts", "partial_done",
                 "ai_reason")


class MarketView(Protocol):
    mmr: float

    async def context(self, now: int) -> dict: ...

    def atr1h(self) -> float: ...


def _atr_ok(atr: float) -> bool:
    return math.isfinite(atr) and atr > 0


class AIRunner:
    def __init__(self, session_factory, broker: PaperBroker, entry_agent, position_manager,
                 notifier: Notifier, hub: EventHub, market: MarketView, env):
        self.session_factory = session_factory
        self.broker = broker
        self.entry_agent = entry_agent
        self.position_manager = position_manager
        self.notifier = notifier
        self.hub = hub
        self.market = market
        self.env = env
        self._ticks: list[tuple[int, float]] = []
        self._last_emergency: tuple[int, int] | None = None  # (trade_id, ts)
        self._busy = asyncio.Lock()  # one agent decision at a time
        with session_factory() as s:
            self._pending = get_state(s, "pending_reentry")

    # ---- triggers -------------------------------------------------------
    async def on_hour_close(self, now: int, price: float) -> None:
        atr = self.market.atr1h()
        if _atr_ok(atr):
            ev = apply_trailing(self.broker, atr, now)
            if ev is not None:
                await self._handle_events([ev])
        async with self._busy:
            t = self.broker.active_trade()
            if t is not None and t.status == "OPEN":
                await self._manage(t, HOUR_CLOSE, price, now)
            elif t is None:
                await self._try_entry("FIRST", HOUR_CLOSE, price, now)

    async def on_tick(self, price: float, now: int) -> None:
        events = self.broker.on_tick(price, now)
        if events:
            await self._handle_events(events)
        self._ticks.append((now, price))
        self._ticks = [(ts, p) for ts, p in self._ticks if ts >= now - TICK_WINDOW]
        t = self.broker.active_trade()
        if t is not None and t.status == "OPEN":
            if adverse_move(t.side, self._ticks, price, self.market.atr1h()):
                await self._emergency(t, EMERGENCY_MOVE, price, now)
            elif near_sl(t.side, t.fill_price, t.sl_current, price):
                await self._emergency(t, EMERGENCY_NEAR_SL, price, now)
        elif t is None and self._pending is not None and not self._pending["used"]:
            await self._maybe_reentry(price, now)

    async def on_5m_close(self, c5_closed: list[Candle], now: int, price: float) -> None:
        t = self.broker.active_trade()
        if t is not None and t.status == "OPEN" and volume_spike(c5_closed):
            await self._emergency(t, EMERGENCY_VOLUME, price, now)

    async def _emergency(self, t: Trade, trigger: str, price: float, now: int) -> None:
        last = self._last_emergency[1] if self._last_emergency and self._last_emergency[0] == t.id else None
        if self._busy.locked() or not emergency_allowed(last, now):
            return
        self._last_emergency = (t.id, now)
        async with self._busy:
            await self._manage(t, trigger, price, now)

    async def _maybe_reentry(self, price: float, now: int) -> None:
        pr = self._pending
        with self.session_factory() as s:
            window = load_settings(s).reentry_window_minutes
        if self._busy.locked() or not stop_hunt(pr["side"], pr["sl_price"], pr["ts"], price, now, window):
            return
        self._set_pending(pr | {"used": True})
        async with self._busy:
            await self._try_entry("REENTRY", STOP_HUNT, price, now, sl_event=pr)

    # ---- Entry Agent -----------------------------------------------------
    async def _try_entry(self, category: str, trigger: str, price: float, now: int,
                         sl_event: dict | None = None) -> None:
        with self.session_factory() as s:
            settings = load_settings(s)
        if not settings.bot_enabled or await self._brake(category, now) is not None:
            return
        mode = "REENTRY" if category == "REENTRY" else "ENTRY"
        d, did = await self.entry_agent.decide(
            context=await self.market.context(now), status=self._status(now), mode=mode, trigger=trigger,
            model=self._model(settings), sl_event=sl_event)
        await self._check_failures(self.entry_agent, "Entry Agent")
        if d is None:
            self._activity("Entry Agent", "AI gagal menjawab", now, "warn")
            return
        self._activity("Entry Agent", f"{d.action} - {d.reason}", now)
        if d.action == "NO_TRADE":
            return
        trade, reason = await self._open(d, category, did, price, now)
        if trade is None:
            self.entry_agent.mark(did, "REJECTED", reason)
            await self._rejected("Entry Agent", d, reason, now)
        else:
            self.entry_agent.mark(did, "ACCEPTED")

    async def _open(self, d, category: str, decision_id: int, price: float,
                    now: int) -> tuple[Trade | None, str | None]:
        """Brakes + Risk Guard, then broker.open. Returns (trade, None) or (None, reason)."""
        with self.session_factory() as s:
            settings = load_settings(s)
            balance = s.get(Account, ACCOUNT).balance
        reason = "bot_disabled" if not settings.bot_enabled else await self._brake(category, now)
        if reason is not None:
            return None, reason
        atr = self.market.atr1h()
        if not _atr_ok(atr):
            return None, "atr_unavailable"
        g = check_entry(EntryProposal(d.action, d.entry, d.stop_loss, d.take_profit), price, atr, balance,
                        settings, self.market.mmr, self.env.liq_buffer_pct)
        if not g.ok:
            return None, g.reason
        t = self.broker.open(g.order, category, settings.max_hold_hours, now, ai_reason=d.reason,
                             decision_id=decision_id, price=price)
        await self._say("Entry Agent", fmt_order(t), now, trade_id=t.id)
        if t.status == "OPEN":
            await self._say("Paper Broker", fmt_filled(t), now, trade_id=t.id)
        self._publish_position()
        return t, None

    async def _brake(self, category: str, now: int) -> str | None:
        """Daily Brake check; Telegram once per reason per WIB day (remembered in bot_state)."""
        with self.session_factory() as s:
            reason = brakes_block(load_day_state(s, ACCOUNT, now), load_settings(s), now, category)
            if reason is None:
                return None
            day = wib_day_start(now)
            sent = get_state(s, "brakes_notified") or {}
            reasons = sent.get("reasons", []) if sent.get("day") == day else []
            if reason in reasons:
                return reason
            set_state(s, "brakes_notified", {"day": day, "reasons": reasons + [reason]})
        await self._say("Daily Brake", fmt_brakes(reason), now, level="warn")
        return reason

    # ---- Position Manager ------------------------------------------------
    async def _manage(self, t: Trade, trigger: str, price: float, now: int) -> None:
        with self.session_factory() as s:
            settings = load_settings(s)
        d, did = await self.position_manager.decide(
            context=await self.market.context(now), status=self._status(now),
            position=self._position(t, price, now), trigger=trigger, model=self._model(settings),
            trade_id=t.id)
        await self._check_failures(self.position_manager, "Position Manager")
        if d.action == "HOLD":
            self._activity("Position Manager", fmt_manage(t, d, trigger), now, trade_id=t.id)
            return
        cur = self.broker.active_trade()
        if cur is None or cur.id != t.id or cur.status != "OPEN":
            reason = "trade_closed"
        else:
            reason = await self._apply(cur, d, did, trigger, price, now)
        if reason is not None:
            self.position_manager.mark(did, "REJECTED", reason)
            await self._rejected("Position Manager", d, reason, now, t.id)
            return
        self.position_manager.mark(did, "ACCEPTED")
        self._counterfactual(t.id, d.action, now)
        if d.action == "CLOSE_NOW" and d.reverse is not None:
            await self._flip(d, did, price, now)

    async def _apply(self, t: Trade, d, did: int, trigger: str, price: float, now: int) -> str | None:
        """Execute an accepted-shape Position Manager action; returns a rejection reason or None."""
        atr = self.market.atr1h()
        entry = t.fill_price
        if d.action == "PARTIAL_CLOSE" and t.partial_done:
            return "partial_done"
        if d.action == "TIGHTEN_SL":
            if not _atr_ok(atr):
                return "atr_unavailable"
            reason = check_tighten_sl(t.side, entry, t.sl_initial, t.sl_current, d.new_stop_loss, price, atr,
                                      emergency=trigger != HOUR_CLOSE)
            if reason is not None:
                return reason
        if d.action == "RELEASE_TP":
            reason = check_release_tp(t.side, entry, t.sl_initial, price, t.trail_active)
            if reason is not None:
                return reason
        await self._say("Position Manager", fmt_manage(t, d, "diterima"), now, trade_id=t.id)
        if d.action == "CLOSE_NOW":
            ev = self.broker.close(t.id, price, now, decision_id=did)
        elif d.action == "PARTIAL_CLOSE":
            ev = self.broker.partial_close(t.id, price, now, decision_id=did)
        elif d.action == "TIGHTEN_SL":
            ev = self.broker.set_sl(t.id, d.new_stop_loss, now, actor="Position Manager", decision_id=did)
        else:
            new_sl = release_lock_sl(t.side, entry, t.sl_initial, t.sl_current)
            ev = self.broker.release_tp(t.id, new_sl, price, now, decision_id=did)
            await self._say("Position Manager", fmt_tp_released(self.broker.active_trade()), now, trade_id=t.id)
        await self._handle_events([ev])
        return None

    async def _flip(self, d, did: int, price: float, now: int) -> None:
        trade, reason = await self._open(d.reverse, "FLIP", did, price, now)
        if trade is None:
            self.position_manager.mark(did, "ACCEPTED", f"reverse: {reason}")
            await self._rejected("Position Manager", d.reverse, f"reverse {reason}", now)

    def _counterfactual(self, trade_id: int, action: str, now: int) -> None:
        with self.session_factory() as s:
            if s.get(Counterfactual, trade_id) is None:
                s.add(Counterfactual(trade_id=trade_id, first_action=action, first_action_ts=now))
                s.commit()

    # ---- broker events ---------------------------------------------------
    async def _handle_events(self, events: list[BrokerEvent]) -> None:
        for ev in events:
            with self.session_factory() as s:
                t = s.get(Trade, ev.trade_id)
                balance = s.get(Account, ACCOUNT).balance
            if ev.kind == "FILLED":
                await self._say(ev.actor, fmt_filled(t), ev.ts, trade_id=t.id)
            elif ev.kind == "EXPIRED":
                await self._say(ev.actor, fmt_expired(t), ev.ts, trade_id=t.id)
            elif ev.kind in CLOSE_KINDS:
                await self._say(ev.actor, fmt_closed(t, balance=balance), ev.ts, trade_id=t.id)
                if ev.kind == "SL":
                    self._set_pending({"trade_id": t.id, "side": t.side, "sl_price": t.sl_current,
                                       "ts": ev.ts, "used": False})
            else:
                self._activity(ev.actor, f"{ev.kind} @ {ev.price:.1f}", ev.ts, trade_id=t.id)
        self._publish_position()

    def _set_pending(self, value: dict) -> None:
        self._pending = value
        with self.session_factory() as s:
            set_state(s, "pending_reentry", value)

    # ---- context ---------------------------------------------------------
    def _model(self, settings: BotSettings) -> str:
        return settings.llm_model or self.env.llm_model

    def _status(self, now: int) -> dict:
        with self.session_factory() as s:
            day = load_day_state(s, ACCOUNT, now)
            balance = s.get(Account, ACCOUNT).balance
            last = (s.query(Trade).filter(Trade.account == ACCOUNT, Trade.status == "CLOSED")
                    .order_by(Trade.closed_ts.desc(), Trade.id.desc()).limit(5).all())
        return {
            "equity": round(balance, 2), "entries_today": day.entries, "losing_streak": day.losing_streak,
            "realized_today_usdt": round(day.realized_pnl_usdt, 2),
            "last_trades": [{"side": t.side, "category": t.category,
                             "r": None if t.r_multiple is None else round(t.r_multiple, 2),
                             "exit_reason": t.exit_reason} for t in last],
        }

    def _position(self, t: Trade, price: float, now: int) -> dict:
        return {
            "side": t.side, "category": t.category, "entry": t.fill_price, "sl_initial": t.sl_initial,
            "sl_current": t.sl_current, "tp": "trailing" if t.trail_active else t.tp,
            "r_now": round(self.broker.unrealized_r(t, price), 2), "age_minutes": (now - t.filled_ts) // 60,
            "deadline_ts": t.deadline_ts, "partial_done": t.partial_done, "price": price,
        }

    # ---- output ----------------------------------------------------------
    async def _check_failures(self, agent, name: str) -> None:
        if agent.consecutive_failures == 3:
            await self.notifier.send(fmt_error(f"{name} gagal menjawab 3x berturut-turut"))

    async def _rejected(self, agent: str, decision, reason: str, now: int, trade_id: int | None = None) -> None:
        await self._say("Risk Guard", fmt_rejected(agent, decision, reason), now, "warn", trade_id)

    async def _say(self, actor: str, text: str, now: int, level: str = "info", trade_id: int | None = None) -> None:
        await self.notifier.send(text)
        self._activity(actor, text, now, level, trade_id)

    def _activity(self, actor: str, text: str, now: int, level: str = "info", trade_id: int | None = None) -> None:
        self.hub.publish("activity", activity(actor, text, now, level, trade_id))

    def _publish_position(self) -> None:
        t = self.broker.active_trade()
        data = None if t is None else {k: getattr(t, k) for k in _TRADE_FIELDS}
        self.hub.publish("position", {"account": ACCOUNT, "trade": data})
