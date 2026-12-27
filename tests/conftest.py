import pytest
from sqlalchemy.pool import StaticPool

from bot.db import init_db, make_engine, make_session_factory

NOW = 1_797_000_000


@pytest.fixture(autouse=True)
def llm_key_file(tmp_path, monkeypatch):
    """Kunci enkripsi API key di folder sementara, bukan data/llm.key."""
    path = tmp_path / "llm-key" / "llm.key"
    monkeypatch.setattr("bot.secret_box.KEY_FILE", path)
    return path


@pytest.fixture(autouse=True)
def no_llm_retry_wait(monkeypatch):
    monkeypatch.setattr("bot.ai.agents.RETRY_WAIT_S", 0, raising=False)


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
