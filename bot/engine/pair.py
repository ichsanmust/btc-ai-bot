"""What AI Perencana (AIP) and Lonjakan (SPK) share: each has its own switch, limits, and versions, and together they
stay under one limit on open risk."""
from __future__ import annotations

import logging
from dataclasses import replace

from bot import planner_versions
from bot.broker import ACTIVE, entry_ref
from bot.engine.ai_runner import AIRunner
from bot.models import FOLLOW_CATEGORIES, Account, Trade
from bot.notifier import ACCOUNT_NAME, fmt_filled, fmt_order
from bot.risk_guard import entry_risk_pct, open_risk_pct
from bot.settings_store import BotSettings, get_state, load_settings, set_state
from bot.trailing import trail_sl

log = logging.getLogger(__name__)

WARN_TOTAL_R = -10.0   # jumlah hasil satu versi yang dikabarkan sekali ke Telegram; bot tetap membuka posisi
SPIKE_TRAIL_R = 2.0    # jarak trailing ikut lonjakan, kali risiko awal (SL awal 2x ATR, jadi 4x ATR)


def reduced_text(note: dict) -> str:
    """`note`: from PairRunner._limited, for a position made smaller by the shared limit."""
    other = f", {ACCOUNT_NAME[note['other']]} sedang berisiko {note['other_pct']:.2f}%" if note["other_pct"] else ""
    return (f"Ukuran dikurangi: risiko {note['risk_pct']:.2f}% dari {note['own_pct']:g}%. Batas gabungan "
            f"{note['limit_pct']:g}%{other}.")


class PairRunner(AIRunner):
    partner: str  # akun yang berbagi batas risiko gabungan
    switch: str  # Setting yang menyalakan akun ini
    off_reason: str

    # ---- settings and limits ---------------------------------------------
    def _off(self) -> str | None:
        """Why this account may not add risk now, or None."""
        with self.session_factory() as s:
            st = load_settings(s)
        return "bot_disabled" if not st.bot_enabled else None if getattr(st, self.switch) else self.off_reason

    def _results(self) -> tuple[int, float]:
        """(closed trades, their total R) of the running version."""
        with self.session_factory() as s:
            return planner_versions.results(s, self.account)

    def _limited(self, s, settings: BotSettings, partner_closes: bool = False) -> tuple[BotSettings | None, dict | None]:
        """Settings with the risk a new position may take next to the partner's open one. (None, detail): too little
        is left. A detail next to settings: the position is smaller than usual. `partner_closes`: its position is
        closed right before this entry, so its risk is gone."""
        t = None if partner_closes else (s.query(Trade).filter(
            Trade.account == self.partner, Trade.status.in_(ACTIVE)).order_by(Trade.id.desc()).first())
        account = s.get(Account, self.partner)
        other = 0.0 if t is None or account is None else open_risk_pct(t, account.balance)
        own, limit = settings.risk_per_trade_pct, settings.combined_risk_pct
        risk = entry_risk_pct(own, other, limit)
        detail = {"other": self.partner, "other_pct": round(other, 4), "limit_pct": limit}
        if risk is None:
            return None, detail
        if risk >= own:
            return settings, None
        return replace(settings, risk_per_trade_pct=risk), detail | {"risk_pct": risk, "own_pct": own}

    async def _warn_total(self, now: int) -> None:
        """Telegram once per version: the total loss is large. Nothing stops."""
        n, total = self._results()
        if total > WARN_TOTAL_R:
            return
        with self.session_factory() as s:
            key = planner_versions.warn_key(self.account)
            if get_state(s, key):
                return
            number = planner_versions.current(s, self.account)[0]
            set_state(s, key, now)
        await self._say(self.label, f"{self.label}: total versi {number} sudah {total:+.2f}R dari {n} trade\nBot tetap "
                        "membuka posisi, hanya Daily Brake yang menahan entry. Saatnya menilai: diteruskan, diubah, "
                        "atau dimatikan di Setting.", now, "warn")

    def _remember(self, key: str, value) -> None:
        """Only helps the next start, so a failed write must not stop the decision under way."""
        try:
            with self.session_factory() as s:
                set_state(s, key, value)
        except Exception:
            log.exception("%s write failed", key)

    # ---- positions that follow a move ------------------------------------
    def _follow_trade(self) -> Trade | None:
        t = self.broker.active_trade()
        return t if t is not None and t.category in FOLLOW_CATEGORIES else None

    async def on_5m_trail(self, now: int) -> None:
        """A trade that follows a spike or a strong breakout: the stop stays SPIKE_TRAIL_R times the first risk behind
        the best price. In AI Perencana only for trades from before Lonjakan had its own account."""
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

    def _set_pending(self, value: dict) -> None:
        """No re-entry after a stop hunt: a new position always needs a new plan or a new move."""

    async def _announce(self, trade: Trade, note: dict | None, now: int) -> None:
        self.publish_position()
        order = fmt_order(trade) if note is None else f"{fmt_order(trade)}\n{reduced_text(note)}"
        await self._emit([(self.label, order, now, trade.id, True),
                          ("Paper Broker", fmt_filled(trade), now, trade.id, True)])
