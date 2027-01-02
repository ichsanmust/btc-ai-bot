"""AI account orchestration: Trigger Watcher timing -> Entry Agent / Position Manager ->
Risk Guard + Daily Brake -> Paper Broker, with Trailing Stop, Notifier and EventHub (spec 6.2-6.7)."""
from __future__ import annotations

import asyncio
import logging
import math
from typing import Protocol

from bot.ai.agents import FAILURE_ALERT
from bot.broker import BrokerEvent, PaperBroker, entry_ref
from bot.daily_brake import brakes_block, load_day_state
from bot.engine.trigger_watcher import (
    ADVERSE_WINDOW_S,
    EMERGENCY_MOVE, EMERGENCY_NEAR_SL, EMERGENCY_VOLUME, HOUR_CLOSE, STOP_HUNT,
    PriceWindow, adverse_move, emergency_allowed, near_sl, stop_hunt, volume_against, volume_spike,
)
from bot.events import EventHub, activity
from bot.exits import CLOSE_KINDS
from bot.guard_text import guard_lines
from bot.market.types import Candle
from bot.models import FOLLOW_CATEGORIES, Account, Counterfactual, Trade
from bot.notifier import (
    ACCOUNT_NAME, Notifier, fmt_added, fmt_brakes, fmt_cancelled, fmt_closed, fmt_error, fmt_expired, fmt_filled, fmt_hold, fmt_manage,
    fmt_order, fmt_rejected, fmt_tp_released,
)
from bot.process_log import ProcessLog, trace_call
from bot.risk_guard import (
    BEP_MIN_R, MARKET_BAND_ATR, ROUTINE_TIGHTEN_MIN_R, SL_MAX_ATR, SL_MIN_ATR, TIGHTEN_MIN_ATR, EntryProposal, check_entry, check_release_tp,
    fit_tighten_sl, release_lock_sl,
)
from bot.settings_store import BotSettings, get_state, load_settings, set_state
from bot.timeutil import wib_day_start
from bot.trailing import apply_trailing

log = logging.getLogger(__name__)

ACCOUNT = "AI"
OWNER = "Pemilik"  # pelaku kejadian yang dijalankan dari Dashboard
HOUR, FIVE_MIN = 3600, 300
_TRADE_FIELDS = ("id", "category", "side", "order_type", "status", "entry_price", "fill_price", "sl_initial",
                 "sl_current", "tp_initial", "tp", "trail_active", "qty", "qty_open", "leverage", "liq_price",
                 "risk_usdt", "created_ts", "expires_ts", "filled_ts", "deadline_ts", "partial_done",
                 "ai_reason", "base_price", "added_ts")


def without_unused_tp(d: dict) -> dict:
    """Trade ikut lonjakan dan tembus volume tidak punya TP; kolom tp_initial yang wajib terisi berisi harga masuk."""
    return d | {"tp_initial": None} if d["category"] in FOLLOW_CATEGORIES else d


def _guard_text(reason: str, detail: dict | None) -> str:
    """Kalimat alasan untuk halaman Proses. Tidak boleh melempar: dipanggil di jalur keputusan."""
    try:
        return guard_lines(reason, detail)[0]
    except Exception:
        log.exception("guard text failed for %s", reason)
        return reason


class MarketView(Protocol):
    mmr: float

    async def context(self, now: int) -> dict: ...

    def atr1h(self) -> float: ...


def exit_text(t: Trade) -> str | None:
    """Why a trade closed, for the prompt. A stop that was moved into profit says so: the AI read a bare "SL" as a loss."""
    return "SL untung" if t.exit_reason == "SL" and (t.r_multiple or 0) > 0 else t.exit_reason


def _atr_ok(atr: float) -> bool:
    return math.isfinite(atr) and atr > 0


async def _no_wait() -> None:
    """Replay and tests without a live feed: the price is always current."""


class AIRunner:
    """Orchestrates one AI account: "AI" here, "AIP" in the subclass bot/engine/planner.py.

    Concurrency contract: agent decisions are serialized by one lock. `on_tick` never awaits an
    LLM call: it runs the broker, event handling and tick history inline, then dispatches emergency
    and re-entry decisions as background tasks (skipped when a decision is already running);
    `drain()` awaits them (tests, shutdown). `on_hour_close` / `on_5m_close` await their decision
    inline and wait for the lock, so the caller should run them as background tasks. After every
    LLM call the latest tick price is used, and the trade is re-checked and the broker mutated
    with no await in between.
    """

    account = ACCOUNT
    routine = HOUR_CLOSE  # pemicu cek rutin, yang aturan TIGHTEN_SL-nya lebih ketat

    def __init__(self, session_factory, broker: PaperBroker, entry_agent, position_manager,
                 notifier: Notifier, hub: EventHub, market: MarketView, env,
                 trace: ProcessLog | None = None):
        self.session_factory = session_factory
        self.broker = broker
        self.entry_agent = entry_agent
        self.position_manager = position_manager
        self.notifier = notifier
        self.hub = hub
        self.market = market
        self.env = env
        self.trace = trace if trace is not None else ProcessLog()
        self._window = PriceWindow(ADVERSE_WINDOW_S)
        self._reentry_minutes: tuple[int, int] | None = None  # (ts, setting), dibaca paling sering sekali per detik
        self._last_tick: tuple[int, float] | None = None  # (ts, price)
        self._last_emergency: tuple[int, int] | None = None  # (trade_id, ts)
        self._busy = asyncio.Lock()  # one agent decision at a time
        self.current: dict | None = None  # LLM call in flight, for the dashboard's Status card
        self._tasks: set[asyncio.Task] = set()
        self._silent: set[str] = set()  # agen yang gagalnya sudah dikabarkan
        self._no_data = False  # kegagalan data pasar sudah dikabarkan
        self.gaps = 0  # naik setiap kali jawaban AI yang sedang ditunggu harus dibuang, misalnya celah harga (BotRunner)
        self.gap_reason = "price_gap"  # kenapa terakhir kali naik
        self.price_late = lambda: False  # BotRunner memasang yang asli: harga yang datang sudah lama
        self.wait_price = _no_wait  # BotRunner memasang yang asli: tunggu harga live berikutnya
        self._trend_skip_state: tuple[str, str] | None = None  # last (trend_4h, trend_1d) skipped, for activity
        with session_factory() as s:
            self._pending = get_state(s, self._key("pending_reentry"))

    def _settings(self, s) -> BotSettings:
        """Settings this account trades with."""
        return load_settings(s)

    def _key(self, name: str) -> str:
        """bot_state key; the AI account keeps the names it had before there was a second one."""
        return name if self.account == ACCOUNT else f"{name}_{self.account}"

    # ---- triggers -------------------------------------------------------
    async def on_hour_close(self, now: int, price: float) -> None:
        atr = self.market.atr1h()
        if _atr_ok(atr):
            ev = apply_trailing(self.broker, atr, now)
            if ev is not None:
                await self._handle_events([ev])
        async with self._busy:
            now, price = self._latest(now, price)  # menunggu giliran bisa selama satu gangguan
            t = self.broker.active_trade()
            if t is not None and t.status == "OPEN":
                await self._manage(t.id, HOUR_CLOSE, price, now)
            elif t is None:
                await self._try_entry("FIRST", HOUR_CLOSE, price, now)

    async def on_tick(self, price: float, now: int) -> None:
        self._last_tick = (now, price)
        events = self.broker.on_tick(price, now)
        if events:
            await self._handle_events(events)
        self._window.add(now, price)
        if self._busy.locked() or self.price_late():  # AI tidak ditanya dari harga lama
            return
        t = self.broker.active_trade()
        if t is not None and t.status == "OPEN":
            recent = self._window.extremes(t.filled_ts)  # harga sebelum posisi ada tidak dihitung
            if adverse_move(t.side, recent, price, self.market.atr1h()):
                self._dispatch_emergency(t, EMERGENCY_MOVE, price, now)
            elif near_sl(t.side, entry_ref(t), t.sl_current, price):
                self._dispatch_emergency(t, EMERGENCY_NEAR_SL, price, now)
        elif t is None and self._pending is not None and not self._pending["used"]:
            pr = self._pending
            if self._reentry_minutes is None or self._reentry_minutes[0] != now:
                with self.session_factory() as s:
                    self._reentry_minutes = (now, self._settings(s).reentry_window_minutes)
            window = self._reentry_minutes[1]
            if stop_hunt(pr["side"], pr["sl_price"], pr["ts"], price, now, window):
                self._set_pending(pr | {"used": True})
                self._spawn(self._locked(self._try_entry("REENTRY", STOP_HUNT, price, now, sl_event=pr)))

    async def on_5m_close(self, c5_closed: list[Candle], now: int, price: float) -> None:
        """Volume emergency. At the turn of the hour it is left to the hourly check, which asks at the same moment."""
        if now % HOUR < FIVE_MIN:
            return
        t = self.broker.active_trade()
        if t is None or t.status != "OPEN" or not volume_spike(c5_closed) \
                or not volume_against(t.side, c5_closed[-1]) or not self._emergency_ok(t.id, now):
            return
        async with self._busy:
            now, price = self._latest(now, price)
            await self._manage(t.id, EMERGENCY_VOLUME, price, now)

    async def drain(self) -> None:
        """Await background decisions dispatched by on_tick."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
            await asyncio.sleep(0)  # tugas yang sudah selesai baru dihapus di putaran berikutnya

    async def cancel(self) -> None:
        """Shutdown: end the decisions drain() could not wait for."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _emergency_ok(self, trade_id: int, now: int) -> bool:
        """Emergency min gap per open trade; records the call when allowed."""
        last = self._last_emergency
        if self._busy.locked() or not emergency_allowed(last[1] if last and last[0] == trade_id else None, now):
            return False
        self._last_emergency = (trade_id, now)
        return True

    def _dispatch_emergency(self, t: Trade, trigger: str, price: float, now: int) -> None:
        if self._emergency_ok(t.id, now):
            self._spawn(self._locked(self._manage(t.id, trigger, price, now)))

    async def _locked(self, coro) -> None:
        if self._busy.locked():  # another decision started before this task ran
            coro.close()
            return
        async with self._busy:
            await coro

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("AI decision task failed", exc_info=task.exception())

    def _latest(self, now: int, price: float) -> tuple[int, float]:
        """Freshest (ts, price): the last tick if it is not older than the trigger."""
        if self._last_tick is not None and self._last_tick[0] >= now:
            return self._last_tick
        return now, price

    # ---- Entry Agent -----------------------------------------------------
    async def _try_entry(self, category: str, trigger: str, price: float, now: int,
                         sl_event: dict | None = None) -> None:
        with self.session_factory() as s:
            settings = self._settings(s)
        if not settings.bot_enabled:
            return
        self._trace("begin", "entry", trigger, now)
        try:
            await self._entry_steps(settings, category, trigger, price, now, sl_event)
        finally:
            self._trace("end", self._latest(now, price)[0])

    async def _entry_steps(self, settings: BotSettings, category: str, trigger: str, price: float, now: int,
                           sl_event: dict | None) -> None:
        self._trace("stage", "brake", "run", "", now)
        reason, detail, new = self._brake(category, now)
        if reason is not None:
            text = _guard_text(reason, detail)
            self._trace("stage", "brake", "stop", text, now)
            if not new:  # the first block of the day is announced by _brake_notice
                self._trace("event", "rule", f"Daily Brake menahan entry: {text}", now)
            await self._brake_notice(reason, new, now, detail)
            return
        self._trace("stage", "brake", "pass", "Lolos", now)
        mode = "REENTRY" if category == "REENTRY" else "ENTRY"
        self._trace("stage", "data", "run", "", now)
        gaps = self.gaps
        context = await self._context(self.entry_agent, mode, trigger, now)
        self._trace("stage", "data", "pass", "Lengkap", now)
        tf = context["trend_filter"]
        if tf["allowed"] is None:
            self._trace("stage", "trend", "stop", f"4h {tf['trend_4h']}, 1d {tf['trend_1d']} tidak searah", now)
            self._skip_trend(tf, mode, trigger, now)
            return
        self._trend_skip_state = None
        self._trace("stage", "trend", "pass", f"Hanya {tf['allowed']}", now)
        model = self._model(settings)
        self._trace("stage", "entry", "run", "", now)
        d, did = await self._ask("Entry Agent", trigger, model, now, None, self.entry_agent.decide(
            context=context, status=self._status(now, category), mode=mode, trigger=trigger,
            model=model, sl_event=sl_event, ts=lambda: self._latest(now, price)[0]))
        await self._check_failures(self.entry_agent, "Entry Agent")
        await self.wait_price()  # order hanya boleh dibuat pada harga live, bukan harga dari sebelum putus
        now, price = self._latest(now, price)
        if d is None:
            self._trace("stage", "entry", "stop", "AI gagal menjawab", now)
            self._activity("Entry Agent", "AI gagal menjawab", now, "warn")
            return
        self._trace("stage", "entry", "stop" if d.action == "NO_TRADE" else "pass", d.action, now)
        self._activity("Entry Agent", f"{d.action} - {d.reason}", now)
        if d.action == "NO_TRADE":
            return
        self._trace("stage", "guard", "run", "", now)
        if d.action != tf["allowed"]:
            detail = {"action": d.action, "allowed": tf["allowed"], "trend_4h": tf["trend_4h"],
                      "trend_1d": tf["trend_1d"]}
            self.entry_agent.mark(did, "REJECTED", "trend_mismatch", detail)
            self._trace("stage", "guard", "stop", _guard_text("trend_mismatch", detail), now)
            await self._rejected(d, "trend_mismatch", now, detail=detail)
            return
        if self.gaps != gaps:
            trade, reason, detail = None, self.gap_reason, None
            self._trace("stage", "guard", "stop", _guard_text(reason, detail), now)
        else:
            trade, reason, detail = await self._open(d, category, did, price, now)
        if trade is None:
            self.entry_agent.mark(did, "REJECTED", reason, detail)
            await self._rejected(d, reason, now, detail=detail)
        else:
            self.entry_agent.mark(did, "ACCEPTED")

    def _skip_trend(self, tf: dict, mode: str, trigger: str, now: int) -> None:
        """Trend 4h/1d not aligned: log NO_TRADE without calling the LLM; activity only when the state changes."""
        reason = f"Filter tren: 4h {tf['trend_4h']}, 1d {tf['trend_1d']} tidak searah, Entry Agent tidak dipanggil"
        self.entry_agent.record_skip(mode, trigger, reason, now)
        state = (tf["trend_4h"], tf["trend_1d"])
        if state != self._trend_skip_state:
            self._trend_skip_state = state
            self._activity("Entry Agent", reason, now)
        else:
            self._trace("event", "rule", reason, now)

    async def _open(self, d, category: str, decision_id: int, price: float,
                    now: int) -> tuple[Trade | None, str | None, dict | None]:
        """Brakes + Risk Guard, then broker.open with no await in between; notifies afterwards.
        Returns (trade, None, None) or (None, reason, detail)."""
        now, price = self._latest(now, price)
        with self.session_factory() as s:
            settings = self._settings(s)
            balance = s.get(Account, self.account).balance
        reason, detail, new_brake = (("bot_disabled", None, False) if not settings.bot_enabled
                                     else self._brake(category, now))
        atr = self.market.atr1h()
        if reason is None and not _atr_ok(atr):
            reason = "atr_unavailable"
        if reason is None:
            g = check_entry(EntryProposal(d.action, d.entry, d.stop_loss, d.take_profit), price, atr, balance,
                            settings, self.market.mmr, self.env.liq_buffer_pct)
            reason, detail = g.reason, g.detail
        if reason is None:
            try:
                t = self.broker.open(g.order, category, settings.max_hold_hours, now, ai_reason=d.reason,
                                     decision_id=decision_id, price=price)
            except RuntimeError:
                reason = "trade_active"
        if reason is not None:
            self._trace("stage", "guard", "stop", _guard_text(reason, detail), now)
            await self._brake_notice(reason, new_brake, now, detail)
            return None, reason, detail
        self._trace("stage", "guard", "pass", "Order dibuka", now)
        if self._pending is not None and not self._pending["used"]:
            self._set_pending(self._pending | {"used": True})
        msgs = [("Entry Agent", fmt_order(t), now, t.id, True)]
        if t.status == "OPEN":
            msgs.append(("Paper Broker", fmt_filled(t), now, t.id, True))
        self.publish_position()
        await self._emit(msgs)
        return t, None, None

    def _brake(self, category: str, now: int) -> tuple[str | None, dict | None, bool]:
        """Daily Brake check -> (reason, detail, first time today). Remembered in bot_state per WIB day."""
        with self.session_factory() as s:
            brake = brakes_block(load_day_state(s, self.account, now), self._settings(s), now, category)
            if brake is None:
                return None, None, False
            reason, detail = brake
            day = wib_day_start(now)
            sent = get_state(s, self._key("brakes_notified")) or {}
            reasons = sent.get("reasons", []) if sent.get("day") == day else []
            if reason in reasons:
                return reason, detail, False
            set_state(s, self._key("brakes_notified"), {"day": day, "reasons": reasons + [reason]})
            return reason, detail, True

    async def _brake_notice(self, reason: str, new: bool, now: int, detail: dict | None = None) -> None:
        if new:
            await self._say("Daily Brake", fmt_brakes(reason, detail, **self._named()), now, level="warn")

    # ---- Position Manager ------------------------------------------------
    async def _manage(self, trade_id: int, trigger: str, price: float, now: int) -> None:
        t = self.broker.active_trade()
        if t is None or t.id != trade_id or t.status != "OPEN":
            return
        self._trace("begin", "manage", trigger, now)
        try:
            while await self._manage_steps(t, trigger, price, now):  # jawaban sudah basi: tanya lagi
                now, price = self._latest(now, price)
                t = self.broker.active_trade()
        finally:
            self._trace("end", self._latest(now, price)[0])

    async def _manage_steps(self, t: Trade, trigger: str, price: float, now: int) -> bool:
        """True: prices stopped since the question and the position is still open, so ask again."""
        with self.session_factory() as s:
            settings = self._settings(s)
        model = self._model(settings)
        self._trace("stage", "data", "run", "", now)
        gaps = self.gaps
        context = await self._context(self.position_manager, "MANAGE", trigger, now, t.id)
        self._trace("stage", "data", "pass", "Lengkap", now)
        self._trace("stage", "manage", "run", "", now)
        d, did = await self._ask("Position Manager", trigger, model, now, t.id, self.position_manager.decide(
            context=context, status=self._status(now, "FLIP"),
            position=self._position(t, price, now), trigger=trigger, model=model,
            trade_id=t.id, ts=lambda: self._latest(now, price)[0]))
        await self._check_failures(self.position_manager, "Position Manager")
        await self.wait_price()
        now, price = self._latest(now, price)
        failed = self.position_manager.consecutive_failures > 0
        if self.gaps != gaps and not failed:
            still = self.broker.active_trade()
            if still is not None and still.id == t.id:
                self.position_manager.mark(did, "REJECTED", self.gap_reason)
                return True
        self._trace("stage", "manage", "stop" if failed else "pass", "AI gagal menjawab" if failed else d.action, now)
        if d.action == "HOLD":
            self._activity("Position Manager", fmt_hold(t, d, trigger), now, trade_id=t.id)
            return False
        self._trace("stage", "guard", "run", "", now)
        reason, detail, ev = self._apply(t.id, d, did, trigger, price, now)
        if reason is not None:
            self.position_manager.mark(did, "REJECTED", reason, detail)
            self._trace("stage", "guard", "stop", _guard_text(reason, detail), now)
            await self._rejected(d, reason, now, t.id, detail=detail, side=t.side)
            return False
        self._trace("stage", "guard", "pass", "Aksi dijalankan", now)
        # Build every message from a snapshot before the first await: a tick may close the trade later.
        msgs = [("Position Manager", fmt_manage(t, d, sl=ev.price), now, t.id, True)]
        if d.action == "RELEASE_TP":
            msgs.append(("Position Manager", fmt_tp_released(self.broker.active_trade()), now, t.id, True))
        msgs += self._event_msgs([ev])
        self.position_manager.mark(did, "ACCEPTED")
        self._counterfactual(t.id, d.action, now)
        self.publish_position()
        await self._emit(msgs)
        return False

    def _apply(self, trade_id: int, d, did: int, trigger: str, price: float,
               now: int) -> tuple[str | None, dict | None, BrokerEvent | None]:
        """Re-check the trade, guard and mutate the broker synchronously (no await).
        Returns (rejection reason, detail, None) or (None, None, broker event)."""
        t = self.broker.active_trade()
        if t is None or t.id != trade_id or t.status != "OPEN":
            return "trade_closed", None, None
        atr = self.market.atr1h()
        entry = entry_ref(t)
        if d.action == "PARTIAL_CLOSE" and t.partial_done:
            return "partial_done", None, None
        if d.action == "TIGHTEN_SL":
            if not _atr_ok(atr):
                return "atr_unavailable", None, None
            sl, rejected = fit_tighten_sl(t.side, entry, t.sl_initial, t.sl_current, d.new_stop_loss, price, atr,
                                          emergency=trigger != self.routine)
            if rejected is not None:
                return rejected[0], rejected[1], None
        if d.action == "RELEASE_TP":
            rejected = check_release_tp(t.side, entry, t.sl_initial, price, t.trail_active)
            if rejected is not None:
                return rejected[0], rejected[1], None
        try:
            if d.action == "CLOSE_NOW":
                return None, None, self.broker.close(t.id, price, now, decision_id=did)
            if d.action == "PARTIAL_CLOSE":
                return None, None, self.broker.partial_close(t.id, price, now, decision_id=did)
            if d.action == "TIGHTEN_SL":
                return None, None, self.broker.set_sl(t.id, sl, now, actor="Position Manager", decision_id=did,
                                                      asked=d.new_stop_loss)
            new_sl = release_lock_sl(t.side, entry, t.sl_initial, t.sl_current)
            return None, None, self.broker.release_tp(t.id, new_sl, price, now, decision_id=did)
        except ValueError:  # closed underneath us
            return "trade_closed", None, None

    def _counterfactual(self, trade_id: int, action: str, now: int) -> None:
        with self.session_factory() as s:
            if s.get(Counterfactual, trade_id) is None:
                s.add(Counterfactual(trade_id=trade_id, first_action=action, first_action_ts=now))
                s.commit()

    # ---- owner, from the Dashboard ---------------------------------------
    async def close_manual(self, trade_id: int, price: float, now: int) -> None:
        """Raises ValueError when the position is no longer open. An AI answer still under way finds it closed."""
        await self._handle_events([self.broker.close(trade_id, price, now, reason="MANUAL", actor=OWNER)])

    async def cancel_manual(self, trade_id: int, now: int) -> None:
        await self._handle_events([self.broker.cancel(trade_id, now, OWNER)])

    def period_started(self, now: int) -> None:
        """A new paper period was saved: forget the re-entry, and throw away the answer the AI is working on."""
        self.gaps, self.gap_reason = self.gaps + 1, "period_started"
        self._pending = None

    # ---- broker events ---------------------------------------------------
    async def _handle_events(self, events: list[BrokerEvent]) -> None:
        msgs = self._event_msgs(events)
        self.publish_position()
        await self._emit(msgs)

    def _event_msgs(self, events: list[BrokerEvent]) -> list[tuple]:
        """Synchronous: build (actor, text, ts, trade_id, telegram) per event; record pending_reentry."""
        msgs = []
        for ev in events:
            with self.session_factory() as s:
                t = s.get(Trade, ev.trade_id)
                balance = s.get(Account, self.account).balance
            if ev.kind == "FILLED":
                msgs.append((ev.actor, fmt_filled(t), ev.ts, t.id, True))
            elif ev.kind == "EXPIRED":
                msgs.append((ev.actor, fmt_expired(t), ev.ts, t.id, True))
            elif ev.kind == "CANCELLED":
                msgs.append((ev.actor, fmt_cancelled(t), ev.ts, t.id, True))
            elif ev.kind == "ADDED":
                msgs.append((ev.actor, fmt_added(t, ev.price), ev.ts, t.id, True))
            elif ev.kind in CLOSE_KINDS:
                msgs.append((ev.actor, fmt_closed(t, balance=balance), ev.ts, t.id, True))
                locked = t.sl_current >= t.fill_price if t.side == "LONG" else t.sl_current <= t.fill_price
                if ev.kind == "SL" and not locked:  # SL yang sudah melewati harga masuk bukan stop hunt
                    self._set_pending({"trade_id": t.id, "side": t.side, "sl_price": t.sl_current,
                                       "ts": ev.ts, "used": False})
            else:
                msgs.append((ev.actor, f"{ev.kind} @ {ev.price:.1f}", ev.ts, t.id, False))
        return msgs

    async def _emit(self, msgs: list[tuple]) -> None:
        for actor, text, ts, trade_id, telegram in msgs:
            if telegram:
                await self.notifier.send(text)
            self._activity(actor, text, ts, trade_id=trade_id, kind="order")

    def _set_pending(self, value: dict) -> None:
        self._pending = value
        with self.session_factory() as s:
            set_state(s, self._key("pending_reentry"), value)

    @property
    def pending_reentry(self) -> dict | None:
        return self._pending

    async def _ask(self, agent: str, trigger: str, model: str, now: int, trade_id: int | None, call):
        """Await one agent decision while exposing it as `current` (published as a `process` event)."""
        self.current = {"agent": agent, "trigger": trigger, "model": model, "started_ts": now, "trade_id": trade_id}
        self.hub.publish("process", {"ai": self.current, "account": self.account})
        self._trace("event", "ai", f"{agent} dipanggil", now)
        try:
            return await call
        finally:
            self.current = None
            self.hub.publish("process", {"ai": None, "account": self.account})

    # ---- context ---------------------------------------------------------
    @property
    def label(self) -> str:
        return ACCOUNT_NAME.get(self.account, self.account)

    def _named(self) -> dict:
        return {} if self.account == ACCOUNT else {"account": self.account}

    async def _market_context(self, now: int) -> dict:
        return await self.market.context(now)

    async def _context(self, agent, role: str, trigger: str, now: int, trade_id: int | None = None) -> dict:
        """Market Context; a failed fetch is logged as a FAILED decision and announced once per outage."""
        try:
            context = await self._market_context(now)
        except Exception as e:
            self._trace("stage", "data", "stop", "Data pasar gagal diambil", now)
            agent.record_no_data(role, trigger, f"Data pasar gagal diambil: {e}", now, trade_id)
            if not self._no_data:
                self._no_data = True
                await self.notifier.send(fmt_error(f"data pasar gagal diambil, cek {self.label} dilewati"))
            raise
        if self._no_data:
            self._no_data = False
            await self.notifier.send(f"Data pasar pulih, cek {self.label} jalan lagi")
        return context

    def _model(self, settings: BotSettings) -> str:
        return settings.llm_model  # ditulis bersama koneksi LLM aktif

    def _risk_rules(self, settings: BotSettings) -> dict:
        """Live Risk Guard numbers for the prompt (USDT price distances from ATR14 1h)."""
        atr = self.market.atr1h()
        ok = atr is not None and _atr_ok(atr)

        def dist(k: float) -> float | None:
            return round(k * atr, 2) if ok else None

        return {"min_rr": settings.min_rr, "target_rr_min": round(settings.min_rr + 0.2, 2),
                "atr14_1h": round(atr, 2) if ok else None,
                "sl_dist_min": dist(SL_MIN_ATR), "sl_dist_max": dist(SL_MAX_ATR), "market_band": dist(MARKET_BAND_ATR),
                "tighten_min_dist": dist(TIGHTEN_MIN_ATR)}

    def _status(self, now: int, category: str) -> dict:
        """Bot status for the prompt. `category`: entry category checked by Daily Brake (FLIP for the PM: skips the
        SL cooldown; no FLIP order is ever opened)."""
        with self.session_factory() as s:
            settings = self._settings(s)
            day = load_day_state(s, self.account, now)
            balance = s.get(Account, self.account).balance
            last = (s.query(Trade).filter(Trade.account == self.account, Trade.status == "CLOSED")
                    .order_by(Trade.closed_ts.desc(), Trade.id.desc()).limit(5).all())
        brake = brakes_block(day, settings, now, category)
        daily_brake = {"active": brake is not None, "max_entries_per_day": settings.max_entries_per_day,
                       "max_losing_streak": settings.max_losing_streak,
                       "max_daily_loss_pct": settings.max_daily_loss_pct}
        if brake is not None:
            daily_brake["reason"] = brake[0]
        return {
            "equity": round(balance, 2), "entries_today": day.entries, "losing_streak": day.losing_streak,
            "realized_today_usdt": round(day.realized_pnl_usdt, 2),
            "last_trades": [{"side": t.side, "category": t.category,
                             "r": None if t.r_multiple is None else round(t.r_multiple, 2),
                             "exit_reason": exit_text(t)} for t in last],
            "risk_rules": self._risk_rules(settings),
            "daily_brake": daily_brake,
        }

    def _routine_tighten_range(self, t: Trade, price: float) -> list[float] | None:
        """Valid [min, max] price interval for routine HOUR_CLOSE TIGHTEN_SL: None below +1R open profit,
        else SL locking > +0.5R and >= 0.3x ATR from price (same rules as check_tighten_sl)."""
        atr = self.market.atr1h()
        ref = entry_ref(t)
        risk = abs(ref - t.sl_initial)
        if not _atr_ok(atr) or risk <= 0:
            return None
        r_now = ((price - ref) if t.side == "LONG" else (ref - price)) / risk
        if r_now < ROUTINE_TIGHTEN_MIN_R:
            return None
        lock = (BEP_MIN_R + 0.01) * risk
        if t.side == "LONG":
            lo = max(t.sl_current + 0.1, ref + lock)
            hi = price - 0.31 * atr
        else:
            lo = price + 0.31 * atr
            hi = min(t.sl_current - 0.1, ref - lock)
        if lo > hi:
            return None
        return [round(lo, 1), round(hi, 1)]

    def _position(self, t: Trade, price: float, now: int) -> dict:
        return {
            "side": t.side, "category": t.category, "entry": t.fill_price, "sl_initial": t.sl_initial,
            "sl_current": t.sl_current, "tp": "trailing" if t.trail_active else t.tp,
            "r_now": round(self.broker.unrealized_r(t, price), 2), "age_minutes": (now - t.filled_ts) // 60,
            "deadline_ts": t.deadline_ts, "partial_done": t.partial_done, "price": price,
            "routine_tighten_sl_range": self._routine_tighten_range(t, price),
        }

    # ---- output ----------------------------------------------------------
    async def _check_failures(self, agent, name: str) -> None:
        if agent.consecutive_failures == FAILURE_ALERT:
            await self.notifier.send(fmt_error(f"{name} gagal menjawab {FAILURE_ALERT}x berturut-turut"))
            self._silent.add(name)
        elif agent.consecutive_failures == 0 and name in self._silent:
            self._silent.discard(name)
            await self.notifier.send(f"{name} menjawab lagi")

    async def _rejected(self, decision, reason: str, now: int, trade_id: int | None = None,
                        detail: dict | None = None, side: str | None = None) -> None:
        await self._say("Risk Guard", fmt_rejected(decision, reason, trade_id=trade_id, detail=detail, side=side,
                                                        **self._named()),
                        now, "warn", trade_id, guard_reason=reason, guard_detail=detail)

    async def _say(self, actor: str, text: str, now: int, level: str = "info", trade_id: int | None = None,
                   guard_reason: str | None = None, guard_detail: dict | None = None) -> None:
        await self.notifier.send(text)
        self._activity(actor, text, now, level, trade_id, guard_reason=guard_reason, guard_detail=guard_detail)

    def _activity(self, actor: str, text: str, now: int, level: str = "info", trade_id: int | None = None,
                  guard_reason: str | None = None, guard_detail: dict | None = None, kind: str | None = None) -> None:
        self.hub.publish("activity", activity(actor, text, now, level, trade_id, guard_reason=guard_reason,
                                              guard_detail=guard_detail, account=self.account))
        kind = kind or ("rule" if actor in ("Risk Guard", "Daily Brake") else "ai")
        self._trace("event", kind, ". ".join(text.split("\n")[:1 if kind == "order" else 2]), now)

    def _trace(self, method: str, *args) -> None:
        trace_call(self.trace, method, *args, self.account)

    def publish_position(self) -> None:
        t = self.broker.active_trade()
        data = None if t is None else without_unused_tp({k: getattr(t, k) for k in _TRADE_FIELDS})
        self.hub.publish("position", {"account": self.account, "trade": data})
