import pytest

from bot.config import Env
from scripts import seed_demo
from scripts.seed_demo import is_demo_db


@pytest.mark.parametrize("url,ok", [
    ("sqlite:///data/demo.db", True),
    ("sqlite:////tmp/bot-demo/x.db", True),
    ("sqlite:///data/bot.db", False),
    ("postgresql://u:p@host/demo", False),
    ("mysql+pymysql://u:p@h/btc_demo", False),
])
def test_is_demo_db(url, ok):
    assert is_demo_db(url) is ok


def test_main_refuses_non_demo_db_before_prompting(monkeypatch, capsys):
    url = "mysql+pymysql://u:hunter2@h/btcbot"
    monkeypatch.setattr(seed_demo, "get_env", lambda: Env(_env_file=None, database_url=url))
    monkeypatch.setattr(seed_demo.getpass, "getpass", lambda *a: pytest.fail("prompted"))
    monkeypatch.setattr(seed_demo, "run_migrations", lambda *a: pytest.fail("migrated"))
    assert seed_demo.main([]) == 1
    err = capsys.readouterr().err
    assert "--yes" in err and "hunter2" not in err


def test_main_yes_flag_bypasses_check(monkeypatch):
    url = "mysql+pymysql://u:p@h/btcbot"
    monkeypatch.setattr(seed_demo, "get_env", lambda: Env(_env_file=None, database_url=url))
    monkeypatch.setenv("DEMO_PASSWORD", "x")
    reached = []

    def stop(u):
        reached.append(u)
        raise SystemExit(0)

    monkeypatch.setattr(seed_demo, "run_migrations", stop)
    with pytest.raises(SystemExit):
        seed_demo.main(["--yes"])
    assert reached == [url]
