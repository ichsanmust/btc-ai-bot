"""Database files under database/: dumps for init/, dated change files for update/.

    .venv/bin/python scripts/db.py backup                      # init/<stamp>_schema.sql + init/<stamp>_full.sql.gz
    .venv/bin/python scripts/db.py backup --full-only --out data/backups
    .venv/bin/python scripts/db.py new tambah_kolom_x --revision 0006   # schema change, SQL taken from Alembic
    .venv/bin/python scripts/db.py new koreksi_fee                      # data change, fill in the SQL yourself
    .venv/bin/python scripts/db.py status                      # what is pending on this database
    .venv/bin/python scripts/db.py apply                       # run the pending files, oldest first

*_full.sql.gz holds secrets (Telegram token, password hash, encrypted API keys): never commit it.
The key that opens the API keys is data/llm.key; it is not in any dump and has to be copied separately.
Alembic stays the one that changes the schema; its files in update/ are a readable record, and `apply`
brings the database to their revision with Alembic. Data files are executed here, once each, and
remembered in the table db_updates."""
from __future__ import annotations

import argparse
import gzip
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import sqlalchemy as sa  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from bot.config import get_env, require_mysql  # noqa: E402

INIT = ROOT / "database" / "init"
UPDATE = ROOT / "database" / "update"
WIB = timezone(timedelta(hours=7))
NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{4}_[a-z0-9_]+\.sql$")
REVISION_RE = re.compile(r"^-- revision: (\w+)\s*$", re.M)
# These commit implicitly (or explicitly) in MySQL, so a failure halfway could not be rolled back.
NOT_IN_DATA_RE = re.compile(r"(?:^|;)\s*(ALTER|CREATE|DROP|TRUNCATE|RENAME|COMMIT|ROLLBACK|BEGIN|START)\b",
                            re.I | re.M)


def stamp(now: datetime | None = None) -> str:
    return (now or datetime.now(WIB)).strftime("%Y-%m-%d_%H%M")


def _alembic_config(url: str):
    from alembic.config import Config

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


# ---- backup ------------------------------------------------------------------
def _mysqldump() -> str:
    path = shutil.which("mysqldump") or "/usr/local/mysql/bin/mysqldump"
    if not Path(path).exists():
        raise SystemExit("mysqldump tidak ditemukan (pasang klien MySQL)")
    return path


def _dump(url, *args: str) -> bytes:
    """Password goes through a 0600 temp file, never the command line."""
    with tempfile.NamedTemporaryFile("w", suffix=".cnf") as cnf:
        cnf.write(f'[client]\nhost={url.host}\nport={url.port or 3306}\nuser={url.username}\n'
                  f'password="{url.password}"\n')
        cnf.flush()
        r = subprocess.run([_mysqldump(), f"--defaults-extra-file={cnf.name}", "--single-transaction",
                            "--no-tablespaces", "--skip-comments", *args], capture_output=True)
    if r.returncode or not r.stdout:
        raise SystemExit(f"mysqldump gagal: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout


def _write_private(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def backup(url_text: str, out: Path, full_only: bool = False) -> list[Path]:
    url = make_url(url_text)
    out.mkdir(parents=True, exist_ok=True, mode=0o755 if out == INIT else 0o700)
    name = stamp()
    schema = re.sub(rb" AUTO_INCREMENT=\d+", b"", _dump(url, "--no-data", url.database))
    made = []
    if not full_only:
        version = _dump(url, "--no-create-info", url.database, "alembic_version")
        path = out / f"{name}_schema.sql"
        path.write_bytes(schema + version)
        made.append(path)
    # login sessions stay out: a restored copy asks everyone to log in again
    data = _dump(url, "--no-create-info", f"--ignore-table={url.database}.user_sessions", url.database)
    path = out / f"{name}_full.sql.gz"
    _write_private(path, gzip.compress(schema + data))
    made.append(path)
    return made


# ---- update files --------------------------------------------------------------
def new_file(name: str, revision: str | None, folder: Path = UPDATE, now: datetime | None = None) -> Path:
    path = folder / f"{stamp(now)}_{name}.sql"
    if not NAME_RE.match(path.name):
        raise SystemExit("nama hanya boleh huruf kecil, angka, dan garis bawah")
    if revision:
        body = f"-- {name}\n-- revision: {revision}\n-- Catatan migrasi Alembic; dijalankan lewat Alembic, " \
               f"bukan dengan mengimpor file ini.\n\n{_migration_sql(revision)}"
    else:
        body = f"-- {name}\n-- Hanya INSERT/UPDATE/DELETE. Dijalankan sekali dalam satu transaksi.\n\n"
    with path.open("x") as f:
        f.write(body)
    return path


def _migration_sql(revision: str) -> str:
    import contextlib
    import io

    from alembic import command
    from alembic.script import ScriptDirectory

    # offline mode: the URL only selects the MySQL dialect, nothing connects
    cfg = _alembic_config("mysql+pymysql://offline@127.0.0.1/offline")
    down = ScriptDirectory.from_config(cfg).get_revision(revision).down_revision or "base"
    buf = io.StringIO()
    cfg.output_buffer = buf
    with contextlib.redirect_stdout(buf):
        command.upgrade(cfg, f"{down}:{revision}", sql=True)
    return buf.getvalue().strip() + "\n"


def update_files(folder: Path = UPDATE) -> list[Path]:
    files = sorted(folder.glob("*.sql"))
    bad = [f.name for f in files if not NAME_RE.match(f.name)]
    if bad:
        raise SystemExit(f"nama file salah (harus YYYY-MM-DD_HHMM_nama.sql): {', '.join(bad)}")
    return files


def applied(engine) -> set[str]:
    if not sa.inspect(engine).has_table("db_updates"):
        return set()
    with engine.connect() as c:
        return set(c.scalars(sa.text("SELECT filename FROM db_updates")))


def _run_sql(conn, sql: str) -> None:
    """Run a multi-statement file (see _engine) on this connection; the caller owns the transaction."""
    with conn.connection.cursor() as cur:
        cur.execute(sql)
        while cur.nextset():  # raises when a later statement failed
            pass


def _engine(url: str):
    from pymysql.constants import CLIENT

    return sa.create_engine(url, connect_args={"client_flag": CLIENT.MULTI_STATEMENTS})


def apply(engine, url: str, folder: Path = UPDATE, run_sql=_run_sql, out=print) -> int:
    """Run pending files oldest first; stops at the first failure. Returns how many ran."""
    from alembic import command

    done = applied(engine)
    pending = [f for f in update_files(folder) if f.name not in done]
    texts = {f: f.read_text() for f in pending}
    for f, sql in texts.items():   # check everything before touching the database
        if not REVISION_RE.search(sql) and (m := NOT_IN_DATA_RE.search(sql)):
            raise SystemExit(f"{f.name}: {m.group(1).upper()} tidak boleh di file data; "
                             "perubahan struktur lewat migrasi Alembic (--revision)")
    if not pending:
        out("tidak ada update database yang tertunda")
        return 0
    with engine.begin() as c:
        c.execute(sa.text("CREATE TABLE IF NOT EXISTS db_updates "
                          "(filename VARCHAR(190) PRIMARY KEY, applied_ts BIGINT NOT NULL)"))
    for f, sql in texts.items():
        m = REVISION_RE.search(sql)
        if m:
            command.upgrade(_alembic_config(url), m.group(1))
        with engine.begin() as c:   # the data change and its record commit together
            if not m:
                run_sql(c, sql)
            c.execute(sa.text("INSERT INTO db_updates (filename, applied_ts) VALUES (:f, :t)"),
                      {"f": f.name, "t": int(time.time())})
        out(f"selesai: {f.name}")
    return len(pending)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Backup dan update database (lihat database/README.md)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup", help="dump skema dan isi")
    b.add_argument("--out", type=Path, default=INIT)
    b.add_argument("--full-only", action="store_true", help="tanpa file skema")
    n = sub.add_parser("new", help="buat file update bertanggal")
    n.add_argument("name")
    n.add_argument("--revision", help="revisi Alembic untuk perubahan struktur")
    sub.add_parser("status", help="daftar update yang belum dijalankan")
    sub.add_parser("apply", help="jalankan update yang tertunda")
    a = ap.parse_args(argv)

    if a.cmd == "new":
        print(new_file(a.name, a.revision))
        return 0
    url = require_mysql(get_env().database_url)
    if a.cmd == "backup":
        for p in backup(url, a.out, a.full_only):
            print(f"{p}  ({p.stat().st_size / 1024:.0f} KB)")
        return 0
    engine = _engine(url)
    try:
        if a.cmd == "status":
            done = applied(engine)
            for f in update_files():
                print("selesai " if f.name in done else "TERTUNDA", f.name)
            return 0
        apply(engine, url)
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
