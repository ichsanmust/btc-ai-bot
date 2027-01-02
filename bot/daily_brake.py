"""Daily Brake: anti-overtrading limits per WIB day, checked before every new entry."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from bot.models import Account, Trade
from bot.settings_store import BotSettings, get_state, once, put_state
from bot.timeutil import wib_day_start


@dataclass
class DayState:
    entries: int
    losing_streak: int
    realized_pnl_usdt: float
    start_equity: float
    last_sl_ts: int | None


RESET_KEY = "brake_reset_ts"
NOTIFIED_KEY = "brakes_notified"
AI_ACCOUNTS = ("AI", "AIP", "SPK")  # akun yang memakai Daily Brake


def _key(name: str, account: str) -> str:
    """Kunci bot_state per akun; akun AI memakai nama lama. Harus sama dengan AIRunner._key."""
    return name if account == "AI" else f"{name}_{account}"


def reset_brakes(session: Session, now: int, accounts: tuple[str, ...] = AI_ACCOUNTS, commit: bool = True) -> None:
    """Manual reset (paper test): only trades after `now` count toward the brakes and the SL cooldown of `accounts`.
    Clears their once-per-day brake notices so a brake hit again today is announced again."""
    for account in accounts:
        put_state(session, _key(RESET_KEY, account), now)
        put_state(session, _key(NOTIFIED_KEY, account), None)
    if commit:
        session.commit()


def load_day_state(session: Session, account: str, now: int) -> DayState:
    return once(session, ("day", account, now), lambda: _load_day_state(session, account, now))


def _load_day_state(session: Session, account: str, now: int) -> DayState:
    reset_ts = get_state(session, _key(RESET_KEY, account))
    day0 = max(wib_day_start(now), reset_ts or 0)
    entries = (
        session.query(Trade).filter(Trade.account == account, Trade.created_ts >= day0).count()
    )
    closed = (
        session.query(Trade)
        .filter(Trade.account == account, Trade.status == "CLOSED", Trade.closed_ts >= day0)
        .order_by(Trade.closed_ts.desc(), Trade.id.desc())
        .all()
    )
    streak = 0
    for t in closed:
        if t.r_multiple is None or t.r_multiple >= 0:
            break
        streak += 1
    realized = sum(t.realized_pnl_usdt for t in closed)
    last_sl = (
        session.query(Trade.closed_ts)
        .filter(Trade.account == account, Trade.exit_reason == "SL", Trade.closed_ts.isnot(None),
                Trade.r_multiple < 0,  # SL yang sudah digeser dan berakhir untung bukan kerugian
                Trade.closed_ts >= (reset_ts or 0))
        .order_by(Trade.closed_ts.desc())
        .first()
    )
    balance = session.get(Account, account).balance
    return DayState(entries, streak, realized, balance - realized, last_sl[0] if last_sl else None)


def brakes_block(day: DayState, s: BotSettings, now: int, category: str) -> tuple[str, dict] | None:
    """None if a new entry is allowed, else (reason, detail with the numbers behind it)."""
    if day.entries >= s.max_entries_per_day:
        return "max_entries", {"entries": day.entries, "max": s.max_entries_per_day}
    if day.losing_streak >= s.max_losing_streak:
        return "losing_streak", {"streak": day.losing_streak, "max": s.max_losing_streak}
    if -day.realized_pnl_usdt >= day.start_equity * s.max_daily_loss_pct / 100:
        pnl_pct = day.realized_pnl_usdt / day.start_equity * 100 if day.start_equity else None
        return "daily_loss", {"pnl_pct": pnl_pct, "max_pct": s.max_daily_loss_pct}
    if (
        category == "FIRST"
        and day.last_sl_ts is not None
        and now - day.last_sl_ts < s.sl_cooldown_minutes * 60
    ):
        return "sl_cooldown", {"remaining_s": s.sl_cooldown_minutes * 60 - (now - day.last_sl_ts),
                               "cooldown_min": s.sl_cooldown_minutes}
    return None
