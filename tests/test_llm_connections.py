"""Koneksi LLM di database: enkripsi API key, koneksi aktif, dan penyalinan sekali dari .env."""
import stat

import pytest

from bot import llm_connections as lc
from bot import secret_box
from bot.ai.llm import AnthropicClient, LLMClient, LLMError, LLMResult
from bot.config import Env
from bot.models import LLMConnection
from bot.settings_store import load_settings, save_settings

KEY = "sk-nano-SECRET-123"
QWEN = {"name": "NanoGPT - Qwen", "kind": "openai", "base_url": "https://nano-gpt.com/api/v1/chat/completions",
        "model": "qwen/q", "thinking": "auto", "api_key": KEY}
CLAUDE = {"name": "Claude", "kind": "anthropic", "base_url": "https://api.anthropic.com/v1/messages",
          "model": "claude-haiku-5-5", "thinking": "off", "api_key": "sk-ant-SECRET-9"}


def test_key_is_encrypted_with_a_private_key_file(session, llm_key_file):
    c = lc.save(session, QWEN)
    assert KEY not in c.api_key_enc and secret_box.decrypt(c.api_key_enc) == KEY
    assert stat.S_IMODE(llm_key_file.stat().st_mode) == 0o600
    assert KEY not in str(lc.public(session))


def test_lost_or_different_key_file_is_reported_not_crashing(session, llm_key_file):
    c = lc.save(session, QWEN)
    lc.activate(session, c.id)
    llm_key_file.unlink()
    assert lc.public(session)[0]["key_ok"] is False
    assert not llm_key_file.exists()  # membaca tidak membuat kunci baru
    with pytest.raises(lc.NotReady, match="isi ulang"):
        lc.client_for(c)
    lc.save(session, {**QWEN, "api_key": "sk-new-12345"}, c.id)
    assert lc.public(session)[0]["key_ok"] is True


def test_client_type_and_urls(session):
    a, b = lc.save(session, QWEN), lc.save(session, CLAUDE)
    ca, cb = lc.client_for(a), lc.client_for(b)
    assert type(ca) is LLMClient and ca.base_url == QWEN["base_url"] and ca.thinking == "auto"
    assert type(cb) is AnthropicClient and cb.base_url == "https://api.anthropic.com" and cb.thinking == "off"
    c = lc.save(session, {**QWEN, "name": "DI", "base_url": "https://api.deepinfra.com/v1/openai/"})
    assert c.base_url == "https://api.deepinfra.com/v1/openai/chat/completions"


@pytest.mark.parametrize("field,value", [
    ("name", " "), ("name", "x" * 61), ("kind", "gemini"), ("base_url", "http://x.com/v1"), ("base_url", "https://u:p@x.com"),
    ("base_url", "https://x.com/a b"), ("base_url", "https://:p@x.com"), ("base_url", "https://\u2603.com"),
    ("base_url", "https://[v1.a]"), ("base_url", "https://a\u200bb.com"), ("base_url", None), ("model", ""), ("thinking", True), ("api_key", ""), ("api_key", "ada spasi di sini")])
def test_invalid_fields_name_the_field(session, field, value):
    with pytest.raises(ValueError, match=f"^{field}: ") as ei:
        lc.save(session, {**QWEN, field: value})
    assert KEY not in str(ei.value) and session.query(LLMConnection).count() == 0


def test_edit_keeps_key_but_never_sends_it_to_another_server(session):
    c = lc.save(session, QWEN)
    lc.save(session, {**QWEN, "model": "qwen/r", "api_key": ""}, c.id)
    assert secret_box.decrypt(c.api_key_enc) == KEY
    with pytest.raises(ValueError, match="^api_key: "):
        lc.save(session, {**QWEN, "base_url": "https://evil.example/v1", "api_key": ""}, c.id)
    session.rollback()
    assert session.get(LLMConnection, c.id).base_url == QWEN["base_url"]


def test_names_are_unique_and_active_cannot_be_deleted(session):
    a, b = lc.save(session, QWEN), lc.save(session, CLAUDE)
    with pytest.raises(ValueError, match="^name: "):
        lc.save(session, {**CLAUDE, "name": "nanogpt - QWEN"})
    lc.activate(session, a.id)
    with pytest.raises(ValueError, match="sedang dipakai"):
        lc.delete(session, a.id)
    lc.delete(session, b.id)
    assert [c["name"] for c in lc.public(session)] == ["NanoGPT - Qwen"]


async def test_active_llm_switches_without_restart(session_factory, monkeypatch):
    async def chat(self, model, system, user):
        return LLMResult(f"{type(self).__name__}:{model}", 1, 1, 1)
    monkeypatch.setattr(LLMClient, "chat", chat)
    monkeypatch.setattr(AnthropicClient, "chat", chat)
    llm = lc.ActiveLLM(session_factory)
    with pytest.raises(LLMError, match="belum ada koneksi"):
        await llm.chat("", "s", "u")
    with session_factory() as s:
        a, b = lc.save(s, QWEN), lc.save(s, CLAUDE)
        lc.activate(s, a.id)
        assert load_settings(s).llm_model == "qwen/q"
        assert (await llm.chat("qwen/q", "s", "u")).text == "LLMClient:qwen/q"
        lc.activate(s, b.id)
        assert load_settings(s).llm_model == "claude-haiku-5-5"
        assert (await llm.chat("claude-haiku-5-5", "s", "u")).text == "AnthropicClient:claude-haiku-5-5"
        with pytest.raises(LLMError, match="baru saja diganti"):
            await llm.chat("qwen/q", "s", "u")


def test_env_values_become_the_first_connection_once(session):
    env = Env(_env_file=None, nanogpt_api_key=KEY, llm_model="env-model",
              llm_base_url="https://api.nano-gpt.com/api/subscription/v1/chat/completions")
    save_settings(session, {"llm_model": "qwen/qwen3.5-397b-a17b"})
    lc.init_from_env(session, env)
    lc.init_from_env(session, env)
    (c,) = lc.public(session)
    assert c["name"] == "NanoGPT - qwen3.5-397b-a17b" and c["active"] and c["thinking"] == "auto"
    client = lc.client_for(lc.find(session))
    assert client.base_url == env.llm_base_url and client._api_key == KEY
    assert load_settings(session).llm_model == "qwen/qwen3.5-397b-a17b"


def test_no_env_key_means_no_connection(session):
    lc.init_from_env(session, Env(_env_file=None, llm_model="m"))
    assert lc.public(session) == [] and lc.active_id(session) is None


def test_open_from_db_by_name(session, tmp_path):
    from bot.db import init_db, make_engine, make_session_factory
    url = f"sqlite:///{tmp_path / 'k.db'}"
    engine = make_engine(url)
    init_db(engine, 1)
    with make_session_factory(engine)() as s:
        lc.activate(s, lc.save(s, QWEN).id)
        lc.save(s, CLAUDE)
    assert lc.open_from_db(url)[0].model == "qwen/q"
    c, client = lc.open_from_db(url, "claude")
    assert (c.name, c.model, type(client)) == ("Claude", "claude-haiku-5-5", AnthropicClient)
    with pytest.raises(lc.NotReady, match="tidak ada"):
        lc.open_from_db(url, "x")


def test_broken_key_file_gives_a_message_not_a_crash(session, llm_key_file):
    env = Env(_env_file=None, nanogpt_api_key=KEY, llm_model="m")
    llm_key_file.parent.mkdir()
    llm_key_file.write_bytes(b"")
    lc.init_from_env(session, env)  # start bot tidak boleh gagal
    assert lc.active_id(session) is None
    with pytest.raises(lc.NotReady, match="rusak; hapus"):
        lc.save(session, QWEN)
    session.rollback()
    llm_key_file.unlink()
    llm_key_file.mkdir()  # tidak bisa dibaca sebagai file (OSError), seperti milik root
    with pytest.raises(lc.NotReady, match="tidak bisa dibaca"):
        lc.save(session, QWEN)
    session.rollback()
    llm_key_file.rmdir()
    lc.init_from_env(session, env)
    assert lc.public(session)[0]["active"] and [p.name for p in llm_key_file.parent.iterdir()] == ["llm.key"]
