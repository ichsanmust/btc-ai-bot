"""AI Perencana (akun AIP): the AI writes scenarios ahead of time, code watches them and enters on the 15m close that
confirms one. An open position is checked every 15 minutes and may be added to once. The AI account is not touched:
everything shared lives in AIRunner."""
from __future__ import annotations

import logging
from dataclasses import replace

from sqlalchemy import func

from bot import planner_versions, risk_guard
from bot.broker import BrokerEvent, entry_ref
from bot.engine import breakout, scenario
from bot.engine.ai_runner import AIRunner, _atr_ok, _guard_text, exit_text
from bot.engine.breakout import Breakout
from bot.engine.scenario import (
    ARMED, DROPPED, ENTERED, EXPIRED, INVALID, LIVE, REJECTED, REPLACED, Scenario, confirmed, on_missed_minute, on_price,
)
from bot.engine.spike import RecentSpike, against_spike
from bot.engine.trigger_watcher import HOUR_CLOSE
from bot.guard_text import format_number, guard_lines
from bot.market.types import Candle
from bot.models import FOLLOW_CATEGORIES, Account, PlanScenario, Trade
from bot.notifier import fmt_filled, fmt_order, fmt_rejected
from bot.risk_guard import check_add, check_plan_entry, check_scenario, check_spike_entry
from bot.settings_store import BotSettings, get_state, load_settings, set_state
from bot.trailing import apply_trailing, trail_sl

log = logging.getLogger(__name__)

STOP_TOTAL_R = -10.0         # jumlah hasil versi yang berjalan: entry berhenti, kembali nol hanya lewat versi baru
REPLAN_MOVE_ATR = 1.0        # gerak harga sejak rencana terakhir yang meminta rencana baru
REPLAN_MIN_GAP_S = 900
RECENT_S = 86400             # trade yang ditutup selama ini masih ditunjukkan ke AI saat menulis rencana
RECENT_PER_SIDE = 3
REVIEW_TRADES = 30           # trade tertutup sebelum pemilik diingatkan menilai metode ini
TARGET_RR_MARGIN = 0.2       # R:R yang diminta ke AI di atas batas, karena harga masuk bergeser

ENTRY_SLIP_ATR = 0.25        # cadangan geser: candle konfirmasi selalu tutup melewati confirm_price

SPIKE_TRAIL_R = 2.0          # jarak trailing ikut lonjakan, kali risiko awal (SL awal 2x ATR, jadi 4x ATR)
SPIKE_HOLD_H = 72            # paling lama posisi ikut lonjakan
SPIKE_LATE_S = 180           # setelah candle-nya tutup selama ini, lonjakan tidak dikejar lagi
SPIKE_EVERY_S = 4 * 3600     # satu entry ikut lonjakan per arah

M15_CLOSE = "M15_CLOSE"
PLAN_MOVE = "PLAN_MOVE"
PLAN_START = "PLAN_START"
NAME = "AI Perencana"
CATEGORY = "PLAN"
SPIKE_CATEGORY = "SPIKE"
VOLUME_CATEGORY = "VOLUME"  # ikut tembus rentang 24 jam dengan volume kuat
FOLLOW_TEXT = {SPIKE_CATEGORY: "lonjakan", VOLUME_CATEGORY: "tembus volume kuat"}
SPIKES_SEEN = "planner_spikes"      # bot_state: {arah: waktu} lonjakan terakhir yang dianggap sinyal, atau entry VOLUME
VOLUMES_SEEN = "planner_volumes"    # bot_state: {arah: waktu} tembus volume kuat terakhir, juga yang dilewati
PLAN_AT = "planner_plan_at"       # bot_state: [waktu, harga] saat rencana terakhir diminta
CHECKED_15M = "planner_15m_ts"   # bot_state: candle 15 menit terakhir yang sudah diperiksa
SPIKE_SIDE = {"LONG": "UP", "SHORT": "DOWN"}
_LEVELS = ("zone_low", "zone_high", "confirm_price", "stop_loss", "take_profit", "invalid_price")


def account_settings(st: BotSettings) -> BotSettings:
    """Setting seperti dilihat akun AIP: batasnya sendiri di tempat batas akun AI, sisanya sama."""
    return replace(st, bot_enabled=st.bot_enabled and st.planner_enabled, risk_per_trade_pct=st.planner_risk_pct,
                   max_entries_per_day=st.planner_max_entries, max_losing_streak=st.planner_max_losing_streak)


def describe(sc: Scenario | PlanScenario) -> str:
    return (f"{sc.side} zona {format_number(sc.zone_low)} sampai {format_number(sc.zone_high)}, "
            f"konfirmasi {format_number(sc.confirm_price)}")


class PlannerRunner(AIRunner):
    """Same concurrency contract as AIRunner. A confirmed scenario enters without waiting for the lock: the plan the
    AI may be writing at that moment finds the position open and is thrown away."""

    account = "AIP"
    routine = M15_CLOSE

    def __init__(self, session_factory, broker, planner_agent, position_manager, notifier, hub, market, env, trace=None):
        super().__init__(session_factory, broker, planner_agent, position_manager, notifier, hub, market, env, trace)
        self.scenarios: list[Scenario] = []
        self._plan_at: tuple[int, float] | None = None  # (ts, price) saat rencana terakhir diminta
        self._fresh = True  # minta rencana pada batas 15 menit berikutnya, tanpa menunggu pergantian jam

    # ---- settings and limits ---------------------------------------------
    def _settings(self, s) -> BotSettings:
        return account_settings(load_settings(s))

    def _off(self) -> str | None:
        """Why this account may not add risk now, or None."""
        with self.session_factory() as s:
            st = load_settings(s)
        return "bot_disabled" if not st.bot_enabled else None if st.planner_enabled else "planner_disabled"

    def _results(self) -> tuple[int, float]:
        """(closed trades, their total R) of the running version."""
        with self.session_factory() as s:
            return planner_versions.results(s)

    def _brake(self, category: str, now: int) -> tuple[str | None, dict | None, bool]:
        total = self._results()[1]
        if total <= STOP_TOTAL_R:  # dikabarkan sekali oleh _milestones
            return "planner_stop", {"total_r": total, "limit_r": STOP_TOTAL_R}, False
        return super()._brake(category, now)

    async def _milestones(self, now: int) -> None:
        """Telegram once each per version: the total stop, and enough trades to judge the method."""
        n, total = self._results()
        due = []
        with self.session_factory() as s:
            planned = s.query(func.count(Trade.id)).filter(
                Trade.account == self.account, Trade.status == "CLOSED", Trade.category == CATEGORY,
                Trade.created_ts >= planner_versions.current(s)[1]).scalar()
            for hit, key, text, level in (
                (total <= STOP_TOTAL_R, planner_versions.STOP_NOTIFIED,
                 f"{NAME} berhenti membuka posisi\nTotal hasil {total:+.2f}R dari {n} trade, batasnya "
                 f"{STOP_TOTAL_R:g}R. Posisi terbuka tetap dijaga.", "warn"),
                (planned >= REVIEW_TRADES, planner_versions.REVIEW_NOTIFIED,
                 f"{NAME} sudah {planned} trade skenario tertutup, total versi ini {total:+.2f}R\nSaatnya menilai: diteruskan atau dihentikan. "
                 "Angkanya ada di halaman Performa.", "info"),
            ):
                if hit and not get_state(s, key):
                    set_state(s, key, now)
                    due.append((text, level))
        for text, level in due:
            await self._say(NAME, text, now, level)

    # ---- triggers --------------------------------------------------------
    async def on_hour_close(self, now: int, price: float) -> None:
        raise NotImplementedError("AI Perencana memakai on_15m_close dan on_hour_trail")

    async def on_5m_close(self, c5_closed: list[Candle], now: int, price: float) -> None:
        """No volume emergency: the 15-minute check covers it."""

    async def on_hour_trail(self, now: int) -> None:
        atr = self.market.atr1h()
        if _atr_ok(atr) and self._follow_trade() is None:
            ev = apply_trailing(self.broker, atr, now)
            if ev is not None:
                await self._handle_events([ev])

    def _follow_trade(self) -> Trade | None:
        t = self.broker.active_trade()
        return t if t is not None and t.category in FOLLOW_CATEGORIES else None

    async def on_5m_trail(self, now: int) -> None:
        """A trade that follows a spike or a strong breakout: the stop stays SPIKE_TRAIL_R times the first risk behind the best price."""
        t = self._follow_trade()
        if t is None or t.trail_best is None:
            return
        sl = trail_sl(t.side, t.sl_current, t.trail_best, abs(entry_ref(t) - t.sl_initial), SPIKE_TRAIL_R)
        if sl != t.sl_current:
            self.broker.set_sl(t.id, sl, now, actor="Trailing Stop")
            self.publish_position()  # tanpa baris Aktivitas: terlalu sering

    def _dispatch_emergency(self, t: Trade, trigger: str, price: float, now: int) -> None:
        if t.category not in FOLLOW_CATEGORIES:  # keluar hanya lewat SL yang mengikuti harga
            super()._dispatch_emergency(t, trigger, price, now)

    async def on_tick(self, price: float, now: int) -> None:
        await super().on_tick(price, now)
        for sc in list(self.scenarios):
            self._report(sc, on_price(sc, price, now), now)
        if self._plan_at is None or self._busy.locked() or self.broker.active_trade() is not None:
            return
        if any(sc.state == ARMED for sc in self.scenarios):
            return  # menunggu candle konfirmasi: rencana baru di saat ini bisa menghapus entry yang sudah sah
        ts, ref = self._plan_at
        atr = self.market.atr1h()
        if now - ts >= REPLAN_MIN_GAP_S and _atr_ok(atr) and abs(price - ref) > REPLAN_MOVE_ATR * atr:
            self._plan_at = (now, price)
            self._spawn(self._locked(self._plan(PLAN_MOVE, price, now)))

    async def on_15m_close(self, c15_closed: list[Candle], now: int, price: float) -> None:
        hour_turn = now % 3600 < scenario.CANDLE_S
        boundary = now // scenario.CANDLE_S * scenario.CANDLE_S
        entered = False
        await self._milestones(now)
        off, spike = self._off(), self._new_spike(boundary)
        broke = self._new_breakout(boundary) if spike is None else None
        if off is not None:
            self.drop_scenarios(_guard_text(off, None), now)
        elif self.broker.active_trade() is None:
            now, price = self._latest(now, price)
            self._end_against_spike(now)
            entered = (spike is not None and await self._follow(spike, SPIKE_CATEGORY, price, now)) \
                or (broke is not None and await self._follow(broke, VOLUME_CATEGORY, price, now)) \
                or await self._confirm(c15_closed, now, price)
        elif spike is not None:
            entered = await self._follow(spike, SPIKE_CATEGORY, price, now)
        if entered:
            self._remember(CHECKED_15M, boundary)
            return
        async with self._busy:
            now, price = self._latest(now, price)
            t = self.broker.active_trade()
            if t is not None:
                if t.status == "OPEN" and t.category not in FOLLOW_CATEGORIES:
                    await self._manage(t.id, M15_CLOSE, price, now)
            elif off is None and (hour_turn or self._fresh):
                await self._plan(HOUR_CLOSE if hour_turn else PLAN_START, price, now)
        self._remember(CHECKED_15M, boundary)  # terakhir: cek yang terputus oleh restart diulang

    # ---- scenarios -------------------------------------------------------
    def _save(self, sc: Scenario, now: int, end_reason: str | None = None, trade_id: int | None = None) -> None:
        """Write the scenario's state; one that has ended also leaves the watch list."""
        with self.session_factory() as s:
            row = s.get(PlanScenario, sc.row_id)
            row.state, row.touched_ts, row.renewed_ts = sc.state, sc.touched_ts, sc.renewed_ts
            if sc.state not in LIVE:
                row.ended_ts, row.end_reason, row.trade_id = now, end_reason, trade_id
            s.commit()
        if sc.state not in LIVE:
            self.scenarios = [x for x in self.scenarios if x is not sc]
        self.publish_plan()

    def _end(self, sc: Scenario, state: str, now: int, reason: str | None = None, trade_id: int | None = None) -> None:
        sc.state = state
        self._save(sc, now, reason, trade_id)

    def _report(self, sc: Scenario, new: str | None, now: int) -> None:
        """Store and announce a state the price itself changed."""
        if new is None:
            return
        text, reason = {
            ARMED: ("harga masuk zona, menunggu konfirmasi 15 menit", None),
            INVALID: (f"batal, harga menembus {format_number(sc.invalid_price)}", "harga batal tertembus"),
            EXPIRED: ("kedaluwarsa", "waktunya habis"),
            DROPPED: ("dihapus, konfirmasinya terlewat saat harga tidak terpantau", "konfirmasi terlewat"),
        }[new]
        self._save(sc, now, reason)
        self._activity(NAME, f"{describe(sc)}: {text}", now, kind="scenario")

    def drop_scenarios(self, reason: str, now: int) -> None:
        """Forget every live scenario, also those a previous run left in the database, and ask for a new plan at the
        next 15-minute boundary."""
        self._fresh, self._plan_at = True, None
        for sc in self.scenarios:
            sc.state = DROPPED
        had, self.scenarios = len(self.scenarios), []
        with self.session_factory() as s:
            n = s.query(PlanScenario).filter(PlanScenario.state.in_(LIVE)).update(
                {"state": DROPPED, "ended_ts": now, "end_reason": reason[:255]}, synchronize_session=False)
            s.commit()
        if had or n:
            self.publish_plan()
            self._activity(NAME, f"Skenario dihapus: {reason}", now, kind="scenario")

    def _refused(self, sc: Scenario, reason: str, detail: dict | None, now: int) -> None:
        self._activity("Risk Guard", "\n".join([f"{NAME}: skenario {describe(sc)} ditolak", *guard_lines(reason, detail)]),
                       now, "warn", guard_reason=reason, guard_detail=detail, kind="scenario")

    def _end_against_spike(self, now: int) -> None:
        """Before the confirming candle is read: a scenario against a fresh spike ends. With none left, a new plan is
        asked for at this same 15-minute boundary."""
        spike, ended = self.market.spike(now), False
        for sc in list(self.scenarios):
            bad = against_spike(sc.side, spike, now)
            if bad is not None:
                self._end(sc, REJECTED, now, bad[0])
                self._refused(sc, *bad, now)
                ended = True
        if ended and not self.scenarios:
            self._fresh = True

    def _remember(self, key: str, value) -> None:
        """Only helps the next start, so a failed write must not stop the decision under way."""
        try:
            with self.session_factory() as s:
                set_state(s, key, value)
        except Exception:
            log.exception("%s write failed", key)

    def restore_scenarios(self) -> None:
        """At start: watch the live scenarios of the previous run again. Prices missed meanwhile come in through
        replay_scenarios, before any live price."""
        with self.session_factory() as s:
            rows = s.query(PlanScenario).filter(PlanScenario.state.in_(LIVE)).order_by(PlanScenario.id).all()
            used = {x for x, in s.query(Trade.entry_decision_id).filter(
                Trade.account == self.account, Trade.entry_decision_id.in_([r.decision_id for r in rows]))} if rows else set()
            plan_at = get_state(s, PLAN_AT)
        if not rows:
            return
        if used or self.broker.active_trade() is not None:  # berhenti tepat setelah entry, sebelum sempat dicatat
            self.drop_scenarios("rencananya sudah dipakai untuk entry", max(r.renewed_ts for r in rows))
            return
        self.scenarios = [Scenario(side=r.side, **{k: getattr(r, k) for k in _LEVELS}, reason=r.reason, ts=r.ts,
                                   renewed_ts=r.renewed_ts, state=r.state, touched_ts=r.touched_ts, row_id=r.id,
                                   decision_id=r.decision_id) for r in rows]
        self._plan_at = tuple(plan_at) if plan_at else None
        self._fresh = False

    def replay_scenarios(self, candles: list[Candle], now: int) -> None:
        """Run the 1m candles of a stretch without live prices through every scenario."""
        if not self.scenarios:
            return
        last_close = now // scenario.CANDLE_S * scenario.CANDLE_S
        for c in candles:
            for sc in list(self.scenarios):
                self._report(sc, on_missed_minute(sc, c, last_close), min(c.time + 60, now))
        if not self.scenarios:
            self._fresh, self._plan_at = True, None

    def missed_15m(self, now: int) -> bool:
        """The newest 15m close was not (completely) checked: the bot was down at that moment."""
        with self.session_factory() as s:
            done = get_state(s, CHECKED_15M)
        return bool(self.scenarios) if done is None else done < now // scenario.CANDLE_S * scenario.CANDLE_S

    def replay_start(self, start: int) -> int:
        """First minute replay_scenarios needs: `start`, or the minute that ended at the first unchecked 15m close."""
        with self.session_factory() as s:
            done = get_state(s, CHECKED_15M)
        if done is None or not self.scenarios:
            return start
        return min(start, max(done + scenario.CANDLE_S - 60, min(sc.ts for sc in self.scenarios) // 60 * 60))

    def scenario_list(self, now: int) -> list[dict]:
        """For the prompt and the web pages."""
        return [{"side": sc.side, **{k: getattr(sc, k) for k in _LEVELS}, "state": sc.state, "reason": sc.reason,
                 "age_minutes": max(0, now - sc.ts) // 60,
                 "expires_in_minutes": max(0, sc.renewed_ts + scenario.SCENARIO_TTL_S - now) // 60} for sc in self.scenarios]

    def publish_plan(self) -> None:
        now = self._last_tick[0] if self._last_tick else max((sc.renewed_ts for sc in self.scenarios), default=0)
        self.hub.publish("plan", {"account": self.account, "scenarios": self.scenario_list(now)})

    # ---- entry -----------------------------------------------------------
    async def _confirm(self, c15: list[Candle], now: int, price: float) -> bool:
        """Check the candle that just closed against every scenario, the first written one first."""
        if not c15 or not 0 <= now - (c15[-1].time + scenario.CANDLE_S) < scenario.CANDLE_S:
            return False
        for sc in list(self.scenarios):
            before = sc.state
            ok = confirmed(sc, c15[-1])
            if sc.state != before:
                self._report(sc, sc.state, now)
            if ok and not self._weak_breakout(sc, now) and await self._enter(sc, price, now):
                return True
        return False

    def _weak_breakout(self, sc: Scenario, now: int) -> bool:
        """The confirming candle left the 24h range on weak volume: the scenario ends, and with none left a new plan
        is asked for at this same boundary. Without the candles to tell, the scenario goes on."""
        broke = self.market.breakout(now)
        if broke is None or broke.followed_side != sc.side or broke.strong:
            return False
        reason, detail = "breakout_weak_volume", {"volume": round(broke.volume, 2), "min_volume": breakout.VOLUME_MIN}
        self._end(sc, REJECTED, now, reason)
        self._refused(sc, reason, detail, now)
        if not self.scenarios:
            self._fresh = True
        return True

    def _new_breakout(self, boundary: int) -> Breakout | None:
        """The strong breakout of the candle that closed at `boundary`, once per side in SPIKE_EVERY_S. One that is
        skipped holds back later breakouts only, so a spike after it may still reverse a position."""
        broke = self.market.breakout(boundary)
        if broke is None or not broke.strong or broke.atr <= 0:
            return None
        side = broke.followed_side
        with self.session_factory() as s:
            seen, spikes = get_state(s, VOLUMES_SEEN) or {}, get_state(s, SPIKES_SEEN) or {}
            if boundary - max(seen.get(side, 0), spikes.get(SPIKE_SIDE[side], 0)) < SPIKE_EVERY_S:
                return None
            set_state(s, VOLUMES_SEEN, seen | {side: boundary})
        return broke

    def _new_spike(self, boundary: int) -> RecentSpike | None:
        """The spike of the candle that closed at `boundary`, once per side in SPIKE_EVERY_S. It counts as used even
        when a limit or a position on the same side keeps it from being traded: a late entry is a different trade."""
        spike = self.market.spike(boundary)
        if spike is None or spike.ts != boundary:
            return None
        with self.session_factory() as s:
            seen = get_state(s, SPIKES_SEEN) or {}
            if boundary - seen.get(spike.side, 0) < SPIKE_EVERY_S:
                return None
            set_state(s, SPIKES_SEEN, seen | {spike.side: boundary})
        return spike

    def _follow_order(self, signal: RecentSpike | Breakout, price: float, now: int):
        """(rejection code, its detail, limit newly reached, order) for following the signal right now."""
        with self.session_factory() as s:
            settings = self._settings(s)
            balance = s.get(Account, self.account).balance
        off = self._off()
        if off is not None:
            return off, None, False, None
        reason, detail, new_brake = self._brake(CATEGORY, now)
        if reason is not None:
            return reason, detail, new_brake, None
        bad = against_spike(signal.followed_side, self.market.spike(now), now)
        if bad is not None:
            return *bad, False, None
        g = check_spike_entry(signal.followed_side, price, signal.atr, balance, settings, self.market.mmr,
                              self.env.liq_buffer_pct)
        return g.reason, g.detail, False, g.order

    async def _follow(self, signal: RecentSpike | Breakout, category: str, price: float, now: int) -> bool:
        """Follow a spike or a strong breakout at market, without asking the AI. A position against a spike is closed
        first, but only when the new entry is allowed. Same limits as a scenario; no await between the checks, close
        and open."""
        now, price = self._latest(now, price)
        side, held, what = signal.followed_side, self.broker.active_trade(), FOLLOW_TEXT[category]
        if held is not None and (category != SPIKE_CATEGORY or held.status != "OPEN" or held.side == side):
            return False  # sudah ikut geraknya
        if now - signal.ts > SPIKE_LATE_S:  # misalnya bot baru dimulai ulang: geraknya bisa sudah selesai
            self._activity(NAME, f"{what.capitalize()} {side} tidak diikuti, pemeriksaannya terlambat", now)
            return False
        msgs, trade = [], None
        reason, detail, new_brake, order = self._follow_order(signal, price, now)
        if reason is None and held is not None:
            closed = self.broker.close(held.id, price, now, reason="SPIKE_FLIP", actor=NAME)
            msgs = self._event_msgs([closed])
            reason, detail, new_brake, order = self._follow_order(signal, price, now)  # saldo dan batas sesudah ditutup
        if reason is None:
            try:
                trade = self.broker.open(order, category, SPIKE_HOLD_H, now, price=price, trail=True,
                                         ai_reason=f"{self._why(signal)}, langsung diikuti kode tanpa AI. Keluar lewat "
                                                   "trailing stop.")
            except RuntimeError:
                reason = "trade_active"
        if trade is not None:
            if category == VOLUME_CATEGORY:  # jeda 4 jam dihitung bersama lonjakan
                try:  # posisinya sudah terbuka: catatan yang gagal tidak boleh menahan kabarnya
                    with self.session_factory() as s:
                        set_state(s, SPIKES_SEEN, (get_state(s, SPIKES_SEEN) or {}) | {SPIKE_SIDE[side]: signal.ts})
                except Exception:
                    log.exception("%s write failed", SPIKES_SEEN)
            self._replaced_by(trade, f"masuk mengikuti {what}", now)
        if msgs:
            self.publish_position()
            await self._emit(msgs)
        if trade is None:
            self._activity("Risk Guard", "\n".join([f"{NAME} {side}: entry ikut {what} ditolak",
                                                   *guard_lines(reason, detail)]), now, "warn",
                           guard_reason=reason, guard_detail=detail)
            await self._brake_notice(reason, new_brake, now, detail)
            return False
        self._trace("event", "rule", f"{NAME} masuk {side} mengikuti {what}", now)
        await self._announce(trade, now)
        return True

    @staticmethod
    def _why(signal: RecentSpike | Breakout) -> str:
        word = "naik" if signal.followed_side == "LONG" else "turun"
        if isinstance(signal, RecentSpike):
            return f"Lonjakan {word}"
        edge = "high" if signal.followed_side == "LONG" else "low"
        return (f"Harga menembus {edge} 24 jam {format_number(signal.level)} dengan volume {signal.volume:.1f}\u00d7 "
                "rata-rata 7 hari")

    def _replaced_by(self, trade: Trade, why: str, now: int) -> None:
        """The other scenarios end. The position is already open, so a failed write must not hold back its message."""
        try:
            for other in list(self.scenarios):
                self._end(other, REPLACED, now, why)
        except Exception:
            log.exception("scenario bookkeeping failed after entry #%d", trade.id)
            self.scenarios = []

    async def _announce(self, trade: Trade, now: int) -> None:
        self.publish_position()
        await self._emit([(NAME, fmt_order(trade), now, trade.id, True),
                          ("Paper Broker", fmt_filled(trade), now, trade.id, True)])

    async def _enter(self, sc: Scenario, price: float, now: int) -> bool:
        """Every limit and rule again at the live price, then broker.open with no await in between."""
        now, price = self._latest(now, price)
        quiet = self._busy.locked()  # AI sedang menulis rencana: tahap yang tampil milik pengecekan itu

        def stage(*a):
            if not quiet:
                self._trace(*a)

        stage("begin", "confirm", M15_CLOSE, now)
        try:
            with self.session_factory() as s:
                settings = self._settings(s)
                balance = s.get(Account, self.account).balance
            atr = self.market.atr1h()
            reason, detail, new_brake, trade = self._off(), None, False, None
            if reason is None:
                reason, detail, new_brake = self._brake(CATEGORY, now)
            stage("stage", "brake", "pass" if reason is None else "stop",
                  "Lolos" if reason is None else _guard_text(reason, detail), now)
            if reason is None:
                stage("stage", "confirm", "pass", f"{sc.side} terkonfirmasi", now)
                if not _atr_ok(atr):
                    reason = "atr_unavailable"
                else:
                    g = check_plan_entry(sc, price, atr, balance, settings, self.market.mmr, self.env.liq_buffer_pct,
                                         self.broker.fees)
                    reason, detail = g.reason, g.detail
                if reason is None:
                    try:
                        trade = self.broker.open(g.order, CATEGORY, settings.max_hold_hours, now, ai_reason=sc.reason,
                                                 decision_id=sc.decision_id, price=price)
                    except RuntimeError:
                        reason = "trade_active"
                stage("stage", "guard", "pass" if reason is None else "stop",
                      "Order dibuka" if reason is None else _guard_text(reason, detail), now)
            if trade is None:
                self._end(sc, REJECTED, now, reason)
                self._activity("Risk Guard", "\n".join([f"{NAME} {sc.side}: entry skenario ditolak",
                                                       *guard_lines(reason, detail)]), now, "warn",
                               guard_reason=reason, guard_detail=detail, kind="scenario" if quiet else None)
                await self._brake_notice(reason, new_brake, now, detail)
                return False
            try:  # posisi sudah terbuka: gagal mencatat skenario tidak boleh menahan kabarnya
                self._end(sc, ENTERED, now, trade_id=trade.id)
                for other in list(self.scenarios):
                    self._end(other, REPLACED, now, "skenario lain sudah masuk")
            except Exception:
                log.exception("scenario bookkeeping failed after entry #%d", trade.id)
                self.scenarios = []
            await self._announce(trade, now)
            return True
        finally:
            stage("end", now)

    # ---- plan ------------------------------------------------------------
    async def _plan(self, trigger: str, price: float, now: int) -> None:
        self._plan_at = (now, price)
        if self._off() is not None:
            self._plan_at = None
            return
        self._remember(PLAN_AT, [now, price])
        self._fresh = False
        self._trace("begin", "plan", trigger, now)
        answered = False
        try:
            answered = await self._plan_steps(trigger, price, now)
        finally:
            if not answered and not self.scenarios:
                self._fresh = True  # tanpa rencana sama sekali: coba lagi 15 menit lagi
            self._trace("end", self._latest(now, price)[0])

    async def _plan_steps(self, trigger: str, price: float, now: int) -> bool:
        """False when there is no usable answer, so a plan is still needed."""
        reason, detail, new = self._brake(CATEGORY, now)
        if reason is not None:
            text = _guard_text(reason, detail)
            self._trace("stage", "brake", "stop", text, now)
            if not new:
                self._trace("event", "rule", f"Batas entry {NAME}: {text}", now)
            await self._brake_notice(reason, new, now, detail)
            return True
        self._trace("stage", "brake", "pass", "Lolos", now)
        self._trace("stage", "data", "run", "", now)
        told, gaps, waiting = self.market.spike(now), self.gaps, [sc for sc in self.scenarios if sc.state == scenario.WAITING]
        context = await self._context(self.entry_agent, "PLAN", trigger, now)
        await self.market.load_range(now)
        self._trace("stage", "data", "pass", "Lengkap", now)
        with self.session_factory() as s:
            model = self._model(self._settings(s))
        self._trace("stage", "plan", "run", "", now)
        d, did = await self._ask(NAME, trigger, model, now, None, self.entry_agent.decide(
            context=context, status=self._plan_status(now, price), scenarios=self.scenario_list(now), trigger=trigger,
            model=model, ts=lambda: self._latest(now, price)[0]))
        await self._check_failures(self.entry_agent, NAME)
        await self.wait_price()
        now, price = self._latest(now, price)
        if d is None:  # rencana lama tetap berlaku sampai waktunya habis
            self._trace("stage", "plan", "stop", "AI gagal menjawab", now)
            self._activity(NAME, "AI gagal menjawab", now, "warn")
            return False
        late = self._off() or (self.gap_reason if self.gaps != gaps else None) \
            or ("trade_active" if self.broker.active_trade() is not None else None)
        if late is None and trigger == PLAN_MOVE and d.action != "KEEP" and any(sc.state == ARMED for sc in waiting):
            late = "scenario_armed"  # AI belum tahu zonanya sudah disentuh
        if late is not None:
            self.entry_agent.mark(did, "REJECTED", late)
            self._trace("stage", "plan", "stop", _guard_text(late, None), now)
            if late in ("price_gap", "period_started"):
                self._fresh = True  # ditanya lagi di batas 15 menit berikutnya
            if late in ("bot_disabled", "planner_disabled"):
                self.drop_scenarios(_guard_text(late, None), now)
            return False
        if d.action == "KEEP" and self.scenarios:
            for sc in list(self.scenarios):
                sc.renewed_ts = now
                self._save(sc, now)
            self._trace("stage", "plan", "pass", "KEEP", now)
            self._trace("event", "ai", f"{NAME} meneruskan rencana. {d.reason}", now)
            return True
        if d.action == "KEEP":  # skenarionya berakhir saat AI menjawab
            self._trace("stage", "plan", "stop", "Skenario lama sudah berakhir", now)
            self._activity(NAME, "Skenario lama berakhir saat AI menjawab, rencana diminta lagi", now)
            return False
        if d.action == "NONE":
            for sc in list(self.scenarios):
                self._end(sc, DROPPED, now, "AI tidak melihat peluang")
            self._trace("stage", "plan", "stop", "NONE", now)
            self._activity(NAME, f"Tidak ada peluang. {d.reason}", now)
            return True
        self._trace("stage", "plan", "pass", "REPLACE", now)
        self._replace_plan(d, did, price, now)
        spike = self.market.spike(now)
        if not self.scenarios and spike is not None and (told is None or told.side != spike.side):
            self._fresh = True  # ditolak karena lonjakan yang belum diketahui AI: ditanya lagi di batas 15 menit berikutnya
        return True

    def _plan_status(self, now: int, price: float) -> dict:
        """Bot status for a plan: where the price is in the last 24 hours, and the recent trades per side with where
        they entered, in place of the plain last_trades."""
        fetched, (now, price) = now, self._latest(now, price)  # candle rentang diambil pada `fetched`
        with self.session_factory() as s:
            closed = (s.query(Trade).filter(Trade.account == self.account, Trade.status == "CLOSED",
                                            Trade.category == CATEGORY, Trade.closed_ts >= now - RECENT_S)
                      .order_by(Trade.closed_ts.desc(), Trade.id.desc()).all())
        recent = {"LONG": [], "SHORT": []}
        for t in closed:
            if len(recent[t.side]) < RECENT_PER_SIDE:
                at = self.market.range_24h(t.filled_ts, entry_ref(t))
                recent[t.side].append({
                    "closed_minutes_ago": (now - t.closed_ts) // 60, "entry": round(entry_ref(t), 1),
                    "r": None if t.r_multiple is None else round(t.r_multiple, 2), "exit_reason": exit_text(t),
                    "entry_position_pct": at and at["position_pct"]})
        status = self._status(now, CATEGORY)
        del status["last_trades"]
        spike = self.market.spike(now)
        return status | {"range_24h": self.market.range_24h(fetched, price), "recent_by_side": recent,
                         "spike": None if spike is None else spike.status(now)}

    def _replace_plan(self, d, did: int, price: float, now: int) -> None:
        """Old scenarios out, the ones that pass Risk Guard in. No await: no price can come in between."""
        with self.session_factory() as s:
            settings = self._settings(s)
        for sc in list(self.scenarios):
            self._end(sc, REPLACED, now, "rencana baru")
        atr, spike, rejected, kept = self.market.atr1h(), self.market.spike(now), [], []
        for x in d.scenarios:
            sc = Scenario(side=x.side, **{k: getattr(x, k) for k in _LEVELS}, reason=x.reason, ts=now, renewed_ts=now,
                          decision_id=did)
            bad = check_scenario(sc, price, atr, settings, self.broker.fees) or against_spike(sc.side, spike, now)
            if bad is not None:
                sc.state = REJECTED
                rejected.append((sc, *bad))
            with self.session_factory() as s:
                row = PlanScenario(decision_id=did, ts=now, renewed_ts=now, side=sc.side, reason=sc.reason,
                                   state=sc.state, ended_ts=now if bad else None, end_reason=bad[0] if bad else None,
                                   **{k: getattr(sc, k) for k in _LEVELS})
                s.add(row)
                s.commit()
                sc.row_id = row.id
            if bad is None:
                kept.append(sc)
        self.scenarios = kept
        if kept:
            self._fresh = False  # diminta oleh skenario yang dihapus selagi rencana ini ditulis
        self.publish_plan()
        first = rejected[0][1:] if rejected else (None, None)
        self.entry_agent.mark(did, "ACCEPTED" if kept else "REJECTED", *(() if kept else first))
        self._trace("stage", "guard", "pass" if kept else "stop",
                    f"{len(kept)} skenario dipantau" if kept else _guard_text(*first), now)
        if kept:
            self._activity(NAME, "\n".join(["Rencana baru: " + "; ".join(describe(sc) for sc in kept), d.reason]), now)
        for sc, reason, detail in rejected:
            self._refused(sc, reason, detail, now)

    # ---- position --------------------------------------------------------
    def _apply(self, trade_id: int, d, did: int, trigger: str, price: float,
               now: int) -> tuple[str | None, dict | None, BrokerEvent | None]:
        if d.action != "ADD":
            return super()._apply(trade_id, d, did, trigger, price, now)
        t = self.broker.active_trade()
        if t is None or t.id != trade_id or t.status != "OPEN":
            return "trade_closed", None, None
        off = self._off()
        if off is not None:  # menambah posisi berarti menambah ukuran, sama seperti entry
            return off, None, None
        rejected, order = self._check_add(t, price)
        if rejected is not None:
            return rejected[0], rejected[1], None
        try:
            return None, None, self.broker.add(t.id, price, order.new_sl, order.leverage, order.liq_price, now,
                                               decision_id=did)
        except ValueError:
            return "trade_closed", None, None

    def _check_add(self, t: Trade, price: float):
        with self.session_factory() as s:
            settings = self._settings(s)
            balance = s.get(Account, self.account).balance
        return check_add(t, price, self.market.atr1h(), balance, settings, self.market.mmr, self.env.liq_buffer_pct,
                         self.broker.fees)

    def period_started(self, now: int) -> None:
        super().period_started(now)
        self.drop_scenarios("periode paper baru dimulai", now)

    def _set_pending(self, value: dict) -> None:
        """No re-entry after a stop hunt: a new position always needs a new plan."""

    async def _rejected(self, decision, reason: str, now: int, trade_id: int | None = None,
                        detail: dict | None = None, side: str | None = None) -> None:
        """Every 15 minutes is too often for Telegram: activity only."""
        self._activity("Risk Guard", fmt_rejected(decision, reason, trade_id=trade_id, detail=detail, side=side,
                                                  account=self.account), now, "warn", trade_id,
                       guard_reason=reason, guard_detail=detail)

    async def _check_failures(self, agent, name: str) -> None:
        await super()._check_failures(agent, name if name == NAME else f"{name} {NAME}")

    # ---- prompt ----------------------------------------------------------
    async def _market_context(self, now: int) -> dict:
        return await self.market.plan_context(now)

    def _risk_rules(self, settings: BotSettings) -> dict:
        atr = self.market.atr1h()
        ok = atr is not None and _atr_ok(atr)
        fees, target = self.broker.fees, round(settings.min_rr + TARGET_RR_MARGIN, 2)

        def dist(k: float) -> float | None:
            return round(k * atr, 2) if ok else None

        out = {"min_net_rr": settings.min_rr, "target_net_rr": target, "atr14_1h": dist(1),
               "sl_dist_min": dist(risk_guard.SL_MIN_ATR), "sl_dist_max": dist(risk_guard.SL_MAX_ATR - ENTRY_SLIP_ATR),
               "zone_max_width": dist(risk_guard.ZONE_MAX_ATR),
               "tighten_min_dist": dist(risk_guard.TIGHTEN_MIN_ATR),
               "fee_pct_per_side": {"taker": fees.taker_pct, "maker": fees.maker_pct, "slippage": fees.slippage_pct}}
        if self._last_tick is not None:
            price, taker = self._last_tick[1], (fees.taker_pct + fees.slippage_pct) / 100
            slip = ENTRY_SLIP_ATR * atr if ok else 0.0  # menambah risiko dan sekaligus mengurangi jarak ke TP
            out["tp_extra_dist"] = round(price * (2 * target * taker + taker + fees.maker_pct / 100)
                                         + slip * (target + 1), 2)
        return out

    def _position(self, t: Trade, price: float, now: int) -> dict:
        ref = entry_ref(t)
        d = 1 if t.side == "LONG" else -1
        blocked, _ = self._check_add(t, price)
        return super()._position(t, price, now) | {
            "entry": ref, "avg_entry": t.fill_price, "r_now": round(d * (price - ref) / abs(ref - t.sl_initial), 2),
            "r_total_net": round(self.broker.unrealized_r(t, price), 2), "added": t.added_ts is not None,
            "add_blocked": None if blocked is None else _guard_text(*blocked)}
