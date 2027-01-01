"""Versi AI Perencana: pemilik memulai versi baru setelah mengubah caranya. Berhenti total dan rapor dihitung lagi dari
nol; trade lama, saldo, Daily Brake, dan akun lain tidak berubah. Trade ikut versi yang berjalan saat trade itu dibuat."""
from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from bot.models import Trade
from bot.settings_store import get_state, put_state

ACCOUNT = "AIP"
STARTS = "planner_versions"  # bot_state: waktu mulai versi 2 dan seterusnya; versi 1 mulai saat akun dibuat
STOP_NOTIFIED = "planner_stop_notified"      # bot_state: sudah dikabarkan untuk versi yang berjalan
REVIEW_NOTIFIED = "planner_review_notified"


class VersionEmpty(Exception):
    pass


def starts(session: Session) -> list[int]:
    """Start of every version, oldest first."""
    return [0, *(get_state(session, STARTS) or [])]


def current(session: Session) -> tuple[int, int]:
    """(number, start) of the running version."""
    all_starts = starts(session)
    return len(all_starts), all_starts[-1]


def start_at(all_starts: list[int], ts: int) -> int:
    """Start of the version that ran at `ts`."""
    return max(x for x in all_starts if x <= ts)


def results(session: Session) -> tuple[int, float]:
    """(closed trades, their total R) of the running version."""
    n, total = (session.query(func.count(Trade.id), func.sum(Trade.r_multiple))
                .filter(Trade.account == ACCOUNT, Trade.status == "CLOSED", Trade.created_ts >= starts(session)[-1]).one())
    return n, round(total or 0.0, 6)


def start_new_version(session: Session, now: int, commit: bool = True) -> int:
    """The new number. Refused while the running version has no trade: nothing to keep apart, or a second click."""
    all_starts = starts(session)
    used = session.query(func.count(Trade.id)).filter(Trade.account == ACCOUNT, Trade.created_ts >= all_starts[-1]).scalar()
    if not used:
        raise VersionEmpty(f"versi {len(all_starts)} belum punya trade")
    for key in (STOP_NOTIFIED, REVIEW_NOTIFIED):
        put_state(session, key, None)
    put_state(session, STARTS, [*all_starts[1:], now])
    if commit:
        session.commit()
    return len(all_starts) + 1
