"""Versi AI Perencana dan Lonjakan: pemilik memulai versi baru setelah mengubah cara akun itu. Hanya memisahkan hasil
dan rapor; trade lama, saldo, Daily Brake, dan akun lain tidak berubah. Trade ikut versi yang berjalan saat dibuat."""
from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from bot.models import Trade
from bot.settings_store import get_state, once, put_state

ACCOUNT = "AIP"
_PREFIX = {"AIP": "planner", "SPK": "spike"}  # awalan kunci bot_state


class VersionEmpty(Exception):
    pass


def starts_key(account: str = ACCOUNT) -> str:
    """bot_state: when versions 2 and up started; version 1 started with the account."""
    return f"{_PREFIX[account]}_versions"


def warn_key(account: str = ACCOUNT) -> str:
    """bot_state: the running version's total loss was announced."""
    return f"{_PREFIX[account]}_warn_notified"


def review_key(account: str = ACCOUNT) -> str:
    return f"{_PREFIX[account]}_review_notified"


def starts(session: Session, account: str = ACCOUNT) -> list[int]:
    """Start of every version, oldest first."""
    return [0, *(get_state(session, starts_key(account)) or [])]


def current(session: Session, account: str = ACCOUNT) -> tuple[int, int]:
    """(number, start) of the running version."""
    all_starts = starts(session, account)
    return len(all_starts), all_starts[-1]


def start_at(all_starts: list[int], ts: int) -> int:
    """Start of the version that ran at `ts`."""
    return max(x for x in all_starts if x <= ts)


def results(session: Session, account: str = ACCOUNT) -> tuple[int, float]:
    """(closed trades, their total R) of the running version."""
    n, total = (session.query(func.count(Trade.id), func.sum(Trade.r_multiple))
                .filter(Trade.account == account, Trade.status == "CLOSED",
                        Trade.created_ts >= starts(session, account)[-1]).one())
    return n, round(total or 0.0, 6)


def trades_made(session: Session, account: str = ACCOUNT) -> int:
    """Trades of the running version, also the open one."""
    return once(session, ("trades_made", account), lambda: session.query(func.count(Trade.id)).filter(
        Trade.account == account, Trade.created_ts >= starts(session, account)[-1]).scalar())


def start_new_version(session: Session, now: int, commit: bool = True, account: str = ACCOUNT) -> int:
    """The new number. Refused while the running version has no trade: nothing to keep apart, or a second click."""
    all_starts = starts(session, account)
    if not trades_made(session, account):
        raise VersionEmpty(f"versi {len(all_starts)} belum punya trade")
    for key in (warn_key(account), review_key(account)):
        put_state(session, key, None)
    put_state(session, starts_key(account), [*all_starts[1:], now])
    if commit:
        session.commit()
    return len(all_starts) + 1
