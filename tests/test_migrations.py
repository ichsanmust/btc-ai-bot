from sqlalchemy import create_engine, inspect

from bot.db import Base, run_migrations
import bot.models  # noqa: F401


def test_migration_matches_models(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    run_migrations(url, now=1_797_000_000)
    insp = inspect(create_engine(url))
    assert set(Base.metadata.tables) <= set(insp.get_table_names())
    for name, table in Base.metadata.tables.items():
        assert {c["name"] for c in insp.get_columns(name)} == {c.name for c in table.columns}
        assert ({(i["name"], *i["column_names"]) for i in insp.get_indexes(name)}
                == {(i.name, *(c.name for c in i.columns)) for i in table.indexes}), name
    run_migrations(url, now=1_797_000_001)  # idempotent


def test_column_types_double_and_bigint(tmp_path):
    from sqlalchemy import BigInteger, Double, Float

    for table in Base.metadata.tables.values():
        for c in table.columns:
            assert not (type(c.type) is Float), f"{table.name}.{c.name} is single-precision"
            if c.name == "ts" or c.name.endswith("_ts") or c.name == "locked_until":
                assert isinstance(c.type, BigInteger), f"{table.name}.{c.name}"
    assert isinstance(bot.models.Trade.__table__.c.fill_price.type, Double)
    # migration emits the same types
    from alembic.migration import MigrationContext  # noqa: F401
    url = f"sqlite:///{tmp_path / 't.db'}"
    run_migrations(url, now=1)
    src = open("migrations/versions/0001_initial.py").read()
    assert "sa.Float()" not in src and "created_ts', sa.BigInteger()" in src


def test_0002_adds_guard_detail(tmp_path):
    url = f"sqlite:///{tmp_path / 'g.db'}"
    run_migrations(url, now=1)
    cols = {c["name"]: c for c in inspect(create_engine(url)).get_columns("ai_decisions")}
    assert "guard_detail" in cols and cols["guard_detail"]["nullable"]
    from alembic.script import ScriptDirectory
    from alembic.config import Config
    cfg = Config("alembic.ini")
    cfg.set_main_option("script_location", "migrations")
    rev = ScriptDirectory.from_config(cfg).get_revision("0002")
    assert rev.down_revision == "0001"


def test_0004_drops_only_market_candles(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    url = f"sqlite:///{tmp_path / 'd.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("script_location", "migrations")
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "0003")
    engine = create_engine(url)
    before = set(inspect(engine).get_table_names())
    with engine.begin() as c:
        c.execute(text("insert into market_candles values ('1d', 1, 1, 1, 1, 1, 1)"))
        c.execute(text("insert into bot_state (`key`, value) values ('x', '1')"))
    command.upgrade(cfg, "head")
    assert before - set(inspect(engine).get_table_names()) == {"market_candles"}
    with engine.connect() as c:
        assert c.execute(text("select value from bot_state where `key` = 'x'")).scalar() == "1"
    command.downgrade(cfg, "0003")
    assert set(inspect(engine).get_table_names()) == before


def test_0006_marks_old_decisions_as_ai_and_can_go_back(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    url = f"sqlite:///{tmp_path / 'p.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("script_location", "migrations")
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "0005")
    engine = create_engine(url)
    before = {t: {c["name"] for c in inspect(engine).get_columns(t)} for t in inspect(engine).get_table_names()}
    with engine.begin() as c:
        c.execute(text("insert into ai_decisions (ts, role, agent, `trigger`, model, prompt, raw_response, action, status)"
                       " values (1, 'ENTRY', 'Entry Agent', 'HOUR_CLOSE', 'm', '', '', 'NO_TRADE', 'NO_ACTION')"))
    command.upgrade(cfg, "0006")
    with engine.connect() as c:
        assert c.execute(text("select account from ai_decisions")).scalar() == "AI"
    assert "plan_scenarios" in inspect(engine).get_table_names()
    command.downgrade(cfg, "0005")
    after = {t: {c["name"] for c in inspect(engine).get_columns(t)} for t in inspect(engine).get_table_names()}
    assert after == before


def test_0007_adds_only_the_report_tables(tmp_path):
    from alembic import command
    from alembic.config import Config

    url = f"sqlite:///{tmp_path / 'r.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("script_location", "migrations")
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "0006")
    engine = create_engine(url)
    before = set(inspect(engine).get_table_names())
    command.upgrade(cfg, "0007")
    assert set(inspect(engine).get_table_names()) - before == {"report_trades", "report_moves"}
    command.downgrade(cfg, "0006")
    assert set(inspect(engine).get_table_names()) == before


def test_0008_marks_old_moves_as_ai_perencana(tmp_path):
    from alembic import command
    from alembic.config import Config

    url = f"sqlite:///{tmp_path / 'm.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("script_location", "migrations")
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "0007")
    engine = create_engine(url)
    with engine.begin() as c:
        c.exec_driver_sql("INSERT INTO report_moves (ts, start_ts, side, pct, kind, result) VALUES (2, 1, 'LONG', 4.5, 'SLOW', 'MISSED')")
    command.upgrade(cfg, "0008")
    with engine.connect() as c:
        assert c.exec_driver_sql("SELECT account, pct FROM report_moves").all() == [("AIP", 4.5)]
    command.downgrade(cfg, "0007")
    assert "account" not in {c["name"] for c in inspect(engine).get_columns("report_moves")}
