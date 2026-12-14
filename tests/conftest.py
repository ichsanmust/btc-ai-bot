import pytest
from sqlalchemy.pool import StaticPool

from bot.db import init_db, make_engine, make_session_factory

NOW = 1_797_000_000


@pytest.fixture
def session_factory():
    engine = make_engine("sqlite://", poolclass=StaticPool)
    init_db(engine, NOW)
    return make_session_factory(engine)


@pytest.fixture
def session(session_factory):
    s = session_factory()
    try:
        yield s
    finally:
        s.close()
