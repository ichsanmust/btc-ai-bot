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
