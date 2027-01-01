"""Lonjakan (akun SPK): code follows a price spike or a strong breakout of the 24h range at market, without asking the
AI, and leaves through a trailing stop. A spike also closes an opposite position of AI Perencana."""
from __future__ import annotations

import logging
from dataclasses import replace

from bot.engine import scenario
from bot.engine.breakout import Breakout
from bot.engine.pair import PairRunner
from bot.engine.spike import RecentSpike, against_spike
from bot.guard_text import format_number, guard_lines
from bot.models import FOLLOW_CATEGORIES, Account
from bot.risk_guard import check_spike_entry
from bot.settings_store import BotSettings, get_state, load_settings, set_state

log = logging.getLogger(__name__)

SPIKE_HOLD_H = 72            # paling lama posisi ikut lonjakan
SPIKE_LATE_S = 180           # setelah candle-nya tutup selama ini, lonjakan tidak dikejar lagi
SPIKE_EVERY_S = 4 * 3600     # satu entry ikut lonjakan per arah

NAME = "Lonjakan"
ACCOUNT = "SPK"
SPIKE_CATEGORY = "SPIKE"
VOLUME_CATEGORY = "VOLUME"  # ikut tembus rentang 24 jam dengan volume kuat
FOLLOW_TEXT = {SPIKE_CATEGORY: "lonjakan", VOLUME_CATEGORY: "tembus volume kuat"}
# bot_state; nama lama dipertahankan supaya jeda yang sudah berjalan tetap berlaku
SPIKES_SEEN = "planner_spikes"      # {arah: waktu} lonjakan terakhir yang dianggap sinyal, atau entry VOLUME
VOLUMES_SEEN = "planner_volumes"    # {arah: waktu} tembus volume kuat terakhir, juga yang dilewati
CHECKED_15M = "spike_15m_ts"        # candle 15 menit terakhir yang sudah diperiksa
SPIKE_SIDE = {"LONG": "UP", "SHORT": "DOWN"}


def account_settings(st: BotSettings) -> BotSettings:
    """Setting seperti dilihat akun Lonjakan: batasnya sendiri di tempat batas akun AI, sisanya sama."""
    return replace(st, bot_enabled=st.bot_enabled and st.spike_enabled, risk_per_trade_pct=st.spike_risk_pct,
                   max_entries_per_day=st.spike_max_entries, max_losing_streak=st.spike_max_losing_streak)


class FollowRunner(PairRunner):
    """No agents: prices, messages, Daily Brake, and the manual close come from AIRunner. `planner`: the AI Perencana
    runner whose position an opposite spike closes."""

    account = ACCOUNT
    partner = "AIP"
    switch = "spike_enabled"
    off_reason = "spike_disabled"

    def __init__(self, session_factory, broker, notifier, hub, market, env, trace=None, planner: PairRunner | None = None):
        super().__init__(session_factory, broker, None, None, notifier, hub, market, env, trace)
        self.planner = planner

    def _settings(self, s) -> BotSettings:
        return account_settings(load_settings(s))

    # ---- triggers --------------------------------------------------------
    async def on_hour_close(self, now: int, price: float) -> None:
        raise NotImplementedError("Lonjakan memakai on_15m_close dan on_5m_trail")

    async def on_5m_close(self, c5_closed, now: int, price: float) -> None:
        """No volume emergency: only the trailing stop ends these trades."""

    async def on_15m_close(self, now: int, price: float) -> None:
        boundary = now // scenario.CANDLE_S * scenario.CANDLE_S
        if self._off() is None:
            spike = self._new_spike(boundary)
            broke = self._new_breakout(boundary) if spike is None else None
            if spike is not None:
                await self._follow(spike, SPIKE_CATEGORY, price, now)
            elif broke is not None:
                await self._follow(broke, VOLUME_CATEGORY, price, now)
        self._remember(CHECKED_15M, boundary)
        await self._warn_total(now)

    def missed_15m(self, now: int) -> bool:
        """The newest 15m close was not checked: the bot was down at that moment."""
        with self.session_factory() as s:
            done = get_state(s, CHECKED_15M)
        return done is not None and done < now // scenario.CANDLE_S * scenario.CANDLE_S

    # ---- signals ---------------------------------------------------------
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

    # ---- entry -----------------------------------------------------------
    def _order(self, signal: RecentSpike | Breakout, price: float, now: int, partner_closes: bool):
        """(rejection code, its detail, limit newly reached, order, note about a smaller size) for following the
        signal right now."""
        off = self._off()
        if off is not None:
            return off, None, False, None, None
        reason, detail, new_brake = self._brake(SPIKE_CATEGORY, now)
        if reason is not None:
            return reason, detail, new_brake, None, None
        bad = against_spike(signal.followed_side, self.market.spike(now), now)
        if bad is not None:
            return *bad, False, None, None
        with self.session_factory() as s:
            balance = s.get(Account, self.account).balance
            settings, note = self._limited(s, self._settings(s), partner_closes)
        if settings is None:
            return "combined_risk", note, False, None, None
        g = check_spike_entry(signal.followed_side, price, signal.atr, balance, settings, self.market.mmr,
                              self.env.liq_buffer_pct)
        return g.reason, g.detail, False, g.order, note

    async def _follow(self, signal: RecentSpike | Breakout, category: str, price: float, now: int) -> None:
        """Follow at market. Positions against a spike, here and in AI Perencana, are closed first, but only when the
        new entry is allowed. No await between the checks, the closes, and the open."""
        now, price = self._latest(now, price)
        side, what, spike = signal.followed_side, FOLLOW_TEXT[category], category == SPIKE_CATEGORY
        own = self.broker.active_trade()
        planned = None if self.planner is None else self.planner.broker.active_trade()
        for t in (own, planned if planned is not None and planned.category in FOLLOW_CATEGORIES else None):
            if t is not None and (not spike or t.status != "OPEN" or t.side == side):
                return  # sudah ikut geraknya; yang di AI Perencana berasal dari sebelum akun ini ada
        if now - signal.ts > SPIKE_LATE_S:  # misalnya bot baru dimulai ulang: geraknya bisa sudah selesai
            self._activity(NAME, f"{what.capitalize()} {side} tidak diikuti, pemeriksaannya terlambat", now)
            return
        flip_planned = spike and planned is not None and planned.status == "OPEN" and planned.side != side
        closing = [(eng, t) for eng, t, go in ((self, own, own is not None), (self.planner, planned, flip_planned)) if go]
        msgs, trade = [], None
        try:
            reason, detail, new_brake, order, note = self._order(signal, price, now, flip_planned)
            if reason is None and closing:
                for eng, t in closing:
                    ev = eng.broker.close(t.id, price, now, reason="SPIKE_FLIP", actor=NAME)
                    msgs.append((eng, eng._event_msgs([ev])))
                reason, detail, new_brake, order, note = self._order(signal, price, now, flip_planned)  # sesudah ditutup
            if reason is None:
                try:
                    trade = self.broker.open(order, category, SPIKE_HOLD_H, now, price=price, trail=True, note=note,
                                             ai_reason=f"{self._why(signal)}, langsung diikuti kode tanpa AI. Keluar "
                                                       "lewat trailing stop.")
                except RuntimeError:
                    reason = "trade_active"
            if trade is not None and not spike:  # jeda 4 jam dihitung bersama lonjakan
                try:  # posisinya sudah terbuka: catatan yang gagal tidak boleh menahan kabarnya
                    with self.session_factory() as s:
                        set_state(s, SPIKES_SEEN, (get_state(s, SPIKES_SEEN) or {}) | {SPIKE_SIDE[side]: signal.ts})
                except Exception:
                    log.exception("%s write failed", SPIKES_SEEN)
        finally:  # posisi yang sudah ditutup selalu dikabarkan, juga bila langkah sesudahnya gagal
            for eng, closed in msgs:
                eng.publish_position()
                await eng._emit(closed)
        if trade is None:
            self._activity("Risk Guard", "\n".join([f"{NAME} {side}: entry ikut {what} ditolak",
                                                   *guard_lines(reason, detail)]), now, "warn",
                           guard_reason=reason, guard_detail=detail)
            await self._brake_notice(reason, new_brake, now, detail)
            return
        self._trace("event", "rule", f"{NAME} masuk {side} mengikuti {what}", now)
        await self._announce(trade, note, now)

    @staticmethod
    def _why(signal: RecentSpike | Breakout) -> str:
        word = "naik" if signal.followed_side == "LONG" else "turun"
        if isinstance(signal, RecentSpike):
            return f"Lonjakan {word}"
        edge = "high" if signal.followed_side == "LONG" else "low"
        return (f"Harga menembus {edge} 24 jam {format_number(signal.level)} dengan volume {signal.volume:.1f}\u00d7 "
                "rata-rata 7 hari")
