import json
from contextlib import contextmanager
from dataclasses import dataclass, fields, replace

from sqlalchemy.orm import Session

from bot.models import Account, BotState, PaperPeriod, Setting, Trade


@dataclass
class BotSettings:
    bot_enabled: bool = True
    risk_per_trade_pct: float = 1.0
    max_entries_per_day: int = 5
    max_losing_streak: int = 3
    max_daily_loss_pct: float = 5.0
    min_rr: float = 1.5
    max_hold_hours: int = 24
    sl_cooldown_minutes: int = 120
    reentry_window_minutes: int = 120
    max_leverage: int = 20
    llm_model: str = ""
    paper_start_equity: float = 1000.0
    planner_enabled: bool = False  # akun AI Perencana (AIP)
    planner_risk_pct: float = 1.0
    planner_max_entries: int = 4
    planner_max_losing_streak: int = 3
    spike_enabled: bool = False  # akun Lonjakan (SPK)
    spike_risk_pct: float = 1.0
    spike_max_entries: int = 4
    spike_max_losing_streak: int = 3
    combined_risk_pct: float = 1.5  # risiko terbuka AIP dan SPK bersama


_RANGES = {
    "risk_per_trade_pct": (0.1, 5),
    "max_entries_per_day": (1, 20),
    "max_losing_streak": (1, 10),
    "max_daily_loss_pct": (1, 20),
    "min_rr": (1, 5),
    "max_hold_hours": (1, 72),
    "sl_cooldown_minutes": (0, 1440),
    "reentry_window_minutes": (0, 720),
    "max_leverage": (1, 100),
    "paper_start_equity": (100, 1_000_000),
    "planner_risk_pct": (0.1, 5),
    "planner_max_entries": (1, 20),
    "planner_max_losing_streak": (1, 10),
    "spike_risk_pct": (0.1, 5),
    "spike_max_entries": (1, 20),
    "spike_max_losing_streak": (1, 10),
    "combined_risk_pct": (0.1, 10),
}
_BOOL_FIELDS = {"bot_enabled", "planner_enabled", "spike_enabled"}
_SHARED_RISK = ("planner_risk_pct", "spike_risk_pct")  # risiko per trade akun yang berbagi combined_risk_pct
_INT_FIELDS = {f.name for f in fields(BotSettings) if f.type in (int, "int")}


def _validate(key: str, value):
    if key in _BOOL_FIELDS:
        if not isinstance(value, bool):
            raise ValueError(f"{key}: harus boolean")
        return value
    if key == "llm_model":
        if not isinstance(value, str) or len(value) > 100:
            raise ValueError("llm_model: harus teks maks 100 karakter")
        return value
    lo, hi = _RANGES[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key}: harus angka")
    if key in _INT_FIELDS:
        if int(value) != value:
            raise ValueError(f"{key}: harus bilangan bulat")
        value = int(value)
    else:
        value = float(value)
    if not lo <= value <= hi:
        raise ValueError(f"{key}: di luar rentang {lo}-{hi}")
    return value


def _check_combined(now: BotSettings, clean: dict) -> None:
    """The first position must never be made smaller by the shared limit. Checked only when one of these numbers
    changes, so an older value never blocks the other settings."""
    if not clean.keys() & {"combined_risk_pct", *_SHARED_RISK}:
        return
    value = {k: clean.get(k, getattr(now, k)) for k in ("combined_risk_pct", *_SHARED_RISK)}
    highest = max(value[k] for k in _SHARED_RISK)
    if value["combined_risk_pct"] < highest:
        raise ValueError(f"combined_risk_pct: {value['combined_risk_pct']:g}% lebih kecil dari risiko per trade AI "
                         f"Perencana atau Lonjakan ({highest:g}%)")


_ONCE = "read_once"


@contextmanager
def read_once(session: Session):
    """Di dalam blok ini, bacaan lewat `once` dengan kunci yang sama hanya sekali ke database. Khusus halaman yang
    hanya membaca: perubahan selama blok berjalan tidak terlihat."""
    session.info[_ONCE] = {}
    try:
        yield session
    finally:
        session.info.pop(_ONCE, None)


def once(session: Session, key, load):
    seen = session.info.get(_ONCE)
    if seen is None:
        return load()
    if key not in seen:
        seen[key] = load()
    return seen[key]


def load_settings(session: Session) -> BotSettings:
    return replace(once(session, "settings", lambda: _load_settings(session)))


def _load_settings(session: Session) -> BotSettings:
    s = BotSettings()
    names = {f.name for f in fields(BotSettings)}
    for row in session.query(Setting):
        if row.key in names:
            setattr(s, row.key, json.loads(row.value))
    return s


def save_settings(session: Session, changes: dict) -> BotSettings:
    names = {f.name for f in fields(BotSettings)}
    clean = {}
    for key, value in changes.items():
        if key not in names:
            raise ValueError(f"{key}: pengaturan tidak dikenal")
        clean[key] = _validate(key, value)
    _check_combined(load_settings(session), clean)
    for key, value in clean.items():
        row = session.get(Setting, key)
        if row is None:
            session.add(Setting(key=key, value=json.dumps(value)))
        else:
            row.value = json.dumps(value)
    session.commit()
    return load_settings(session)


def get_state(session: Session, key: str, default=None):
    raw = once(session, ("state", key), lambda: getattr(session.get(BotState, key), "value", None))
    return default if raw is None else json.loads(raw)


def put_state(session: Session, key: str, value) -> None:
    """Like set_state, without the commit: part of a larger transaction."""
    row = session.get(BotState, key)
    if row is None:
        session.add(BotState(key=key, value=json.dumps(value)))
    else:
        row.value = json.dumps(value)
    session.flush()


def set_state(session: Session, key: str, value) -> None:
    put_state(session, key, value)
    session.commit()


class PeriodBlocked(Exception):
    pass


def current_period(session: Session) -> PaperPeriod:
    return session.query(PaperPeriod).order_by(PaperPeriod.id.desc()).first()


def start_new_period(session: Session, now: int, commit: bool = True) -> PaperPeriod:
    busy = session.query(Trade).filter(Trade.status.in_(["PENDING", "OPEN"])).count()
    if busy:
        raise PeriodBlocked(f"ada {busy} trade PENDING/OPEN; tutup dulu sebelum periode baru")
    equity = load_settings(session).paper_start_equity
    period = PaperPeriod(started_ts=now)
    session.add(period)
    for acc in session.query(Account):
        acc.balance = equity
    from bot.daily_brake import reset_brakes  # daily_brake imports this module

    # old-period trades from today no longer hold the Daily Brake, also those ended at this very second
    reset_brakes(session, now + 1, commit=False)
    if commit:
        session.commit()
    else:
        session.flush()
    return period
