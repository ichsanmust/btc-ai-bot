from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


def make_engine(url: str, **kwargs):
    return create_engine(url, hide_parameters=True, future=True, pool_pre_ping=not url.startswith("sqlite"), **kwargs)


def make_session_factory(engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def seed_defaults(session: Session, now: int) -> None:
    """Idempotent: first PaperPeriod and the AI/T1/T1L (T1-LONG)/AIP (AI Perencana)/SPK (Lonjakan) accounts."""
    from bot.models import Account, PaperPeriod
    from bot.settings_store import load_settings

    equity = load_settings(session).paper_start_equity
    if session.query(PaperPeriod).first() is None:
        session.add(PaperPeriod(started_ts=now))
    for name in ("AI", "T1", "T1L", "AIP", "SPK"):
        if session.get(Account, name) is None:
            session.add(Account(name=name, balance=equity))
    session.commit()


def init_db(engine, now: int) -> None:
    """Tests/dev only: create_all + seed."""
    import bot.models  # noqa: F401

    Base.metadata.create_all(engine)
    with make_session_factory(engine)() as s:
        seed_defaults(s, now)


def run_migrations(url: str, now: int | None = None) -> None:
    """alembic upgrade head, then seed."""
    import time

    from alembic import command
    from alembic.config import Config

    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    command.upgrade(cfg, "head")
    engine = make_engine(url)
    try:
        with make_session_factory(engine)() as s:
            seed_defaults(s, int(time.time()) if now is None else now)
    finally:
        engine.dispose()
