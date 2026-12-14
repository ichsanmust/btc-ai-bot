from bot.__main__ import startup_warnings
from bot.config import Env
from bot.settings_store import save_settings


def test_warns_on_missing_user_key_and_model(session):
    w = startup_warnings(Env(_env_file=None), session)
    assert len(w) == 3
    assert any("user" in m for m in w) and any("NANOGPT_API_KEY" in m for m in w)
    assert any("LLM_MODEL" in m for m in w)


def test_no_llm_warnings_when_configured_and_no_secret_in_text(session):
    w = startup_warnings(Env(_env_file=None, nanogpt_api_key="sk-secret-xyz", llm_model="m"), session)
    assert not any("NANOGPT_API_KEY" in m or "LLM_MODEL" in m for m in w)
    assert all("sk-secret-xyz" not in m for m in w)
    save_settings(session, {"llm_model": "from-settings"})
    w = startup_warnings(Env(_env_file=None, nanogpt_api_key="k"), session)
    assert not any("LLM_MODEL" in m for m in w)
