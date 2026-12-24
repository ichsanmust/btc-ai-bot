"""python -m bot.cli set-password --username <u>"""
import argparse
import getpass
import sys
import time

from bot.auth import set_password
from bot.config import get_env, require_mysql
from bot.db import make_engine, make_session_factory, run_migrations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bot.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("set-password", help="create or replace the login user")
    sp.add_argument("--username", required=True)
    args = parser.parse_args(argv)
    url = require_mysql(get_env().database_url)

    pw = getpass.getpass("Password: ")
    if pw != getpass.getpass("Confirm password: "):
        print("Passwords do not match.", file=sys.stderr)
        return 1
    run_migrations(url)
    engine = make_engine(url)
    try:
        with make_session_factory(engine)() as s:
            set_password(s, args.username, pw, int(time.time()))
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(f"Password set for {args.username}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
