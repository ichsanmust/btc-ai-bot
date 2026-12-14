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
