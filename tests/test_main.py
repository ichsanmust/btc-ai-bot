import pytest

from bot import llm_connections
from bot.__main__ import startup_warnings
from bot.config import Env


def test_warns_on_missing_user_and_connection(session):
    w = startup_warnings(session)
    assert len(w) == 2
    assert any("user" in m for m in w) and any("koneksi LLM" in m for m in w)


def test_no_llm_warning_when_active_connection_is_readable(session, llm_key_file):
    llm_connections.init_from_env(session, Env(_env_file=None, nanogpt_api_key="sk-secret-xyz", llm_model="m"))
    assert not any("LLM" in m for m in startup_warnings(session))
    llm_key_file.unlink()
    w = startup_warnings(session)
    assert any("tidak terbaca" in m for m in w) and all("sk-secret-xyz" not in m for m in w)


@pytest.mark.parametrize("url", ["", "sqlite:///data/bot.db"])
def test_bot_and_cli_refuse_non_mysql_database(url, monkeypatch):
    import bot.__main__ as m
    from bot import cli
    for mod in (m, cli):
        monkeypatch.setattr(mod, "get_env", lambda: Env(_env_file=None, database_url=url))
    monkeypatch.setattr(m, "build_app", lambda *a: pytest.fail("bot tetap start"))
    monkeypatch.setattr(cli.getpass, "getpass", lambda *a: pytest.fail("password diminta"))
    with pytest.raises(SystemExit, match="harus MySQL"):
        m.main()
    with pytest.raises(SystemExit, match="harus MySQL"):
        cli.main(["set-password", "--username", "owner"])


def test_mysql_url_accepted():
    from bot.config import require_mysql
    assert require_mysql("mysql+pymysql://u:p@127.0.0.1:3306/db").startswith("mysql")
