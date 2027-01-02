"""python -m bot.watch: a separate process that asks the bot's /api/health every minute and tells the owner on
Telegram when it stays unhealthy. It never writes anything: no database rows, no orders, no restarts."""
from __future__ import annotations

import asyncio
import logging
import time

import httpx
from sqlalchemy.pool import NullPool

from bot import env_settings
from bot.config import get_env, require_mysql
from bot.db import make_engine, make_session_factory
from bot.notifier import Notifier
from bot.timeutil import fmt_wib

log = logging.getLogger("bot.watch")
CHECK_EVERY_S = 60
FAILS_BEFORE_ALERT = 3  # restart saat update selesai di bawah satu menit, jadi tidak dilaporkan
CREDENTIALS_EVERY_S = 600


async def probe(http: httpx.AsyncClient, url: str) -> str | None:
    """None while healthy, else the problem in plain words."""
    try:
        r = await http.get(url)
    except httpx.HTTPError:
        return "tidak menjawab"
    try:
        h = r.json()
        status = h["status"]
    except (ValueError, KeyError, TypeError):
        return f"tidak menjawab dengan benar (HTTP {r.status_code})"
    if status == "ok":
        return None
    if not h.get("db"):
        return "database tidak bisa dibaca"
    if not h.get("loops_ok"):
        return "salah satu tugas berkalanya berhenti"
    return "data harga telat" if h.get("feed_late") else "data harga berhenti masuk"


class Watch:
    def __init__(self, notifier):
        self.notifier = notifier
        self.fails = 0
        self.since = 0
        self.alerted = False

    async def step(self, problem: str | None, now: int) -> None:
        if problem is None:
            if self.alerted and not await self.notifier.send(f"Bot normal lagi\nBermasalah sejak: {fmt_wib(self.since)}"):
                return  # coba lagi di pengecekan berikutnya
            self.fails, self.alerted = 0, False
            return
        if self.fails == 0:
            self.since = now
        self.fails += 1
        if not self.alerted and self.fails >= FAILS_BEFORE_ALERT:
            self.alerted = await self.notifier.send(
                f"Bot bermasalah: {problem}\nSejak: {fmt_wib(self.since)}\n"
                "Selama ini SL dan TP mungkin tidak dipantau. Cek VPS atau halaman Dashboard.")


def credentials(session_factory, env, known: tuple[str, str]) -> tuple[str, str]:
    """Telegram token and chat id as saved in Setting. Kept in memory only, for when the database is what broke."""
    try:
        with session_factory() as s:
            have = env_settings.stored(s)
    except Exception as e:
        log.warning("setting Telegram tidak terbaca: %s", type(e).__name__)
        return known if any(known) else (env.telegram_bot_token, env.telegram_chat_id)
    return (have.get("telegram_bot_token", env.telegram_bot_token), have.get("telegram_chat_id", env.telegram_chat_id))


async def run() -> None:
    env = get_env()
    sf = make_session_factory(make_engine(require_mysql(env.database_url), poolclass=NullPool))
    notifier = Notifier("", "")
    watch = Watch(notifier)
    known, read_at = ("", ""), -CREDENTIALS_EVERY_S
    url = f"http://127.0.0.1:{env.app_port}/api/health"
    async with httpx.AsyncClient(timeout=10) as http:
        while True:
            try:
                if time.monotonic() - read_at >= CREDENTIALS_EVERY_S or not all(known):
                    known, read_at = await asyncio.to_thread(credentials, sf, env, known), time.monotonic()
                    notifier.configure(*known)
                problem = await probe(http, url)
                if problem:
                    log.warning("bot: %s", problem)
                await watch.step(problem, int(time.time()))
            except Exception:
                log.exception("pengecekan gagal")
            await asyncio.sleep(CHECK_EVERY_S)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(run())
