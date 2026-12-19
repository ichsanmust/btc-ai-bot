"""Background sync of Binance candles + cached cycle state for the Cycle page.

Runs beside the BotRunner, never inside it: a failure here only affects the Cycle page.
"""
from __future__ import annotations

import asyncio
import logging
import time

from bot.cycle.detect import cycle_state
from bot.cycle.source import STEP
from bot.cycle.store import last_time, load, sync_interval

log = logging.getLogger(__name__)

ORDER = ("1d", "1w", "4h", "1h")  # daily first: it drives the detection
DAILY_ALL = 100_000


class CycleService:
    def __init__(self, sf, client, every: int = 300):
        self.sf = sf
        self.client = client
        self.every = every
        self.filling = True
        self.error: str | None = None
        self._task: asyncio.Task | None = None
        self._daily_last: int | None = None
        self._state: dict | None = None
        self._state_key: tuple | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="cycle-sync")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        aclose = getattr(self.client, "aclose", None)
        if aclose is not None:
            try:
                await aclose()
            except Exception:
                pass

    async def _loop(self) -> None:
        while True:
            try:
                await self.sync_once(int(time.time()))
            except Exception:
                log.exception("cycle sync failed")
            self.filling = False
            await asyncio.sleep(self.every)

    async def sync_once(self, now: int) -> None:
        errors = []
        for iv in ORDER:
            try:
                n = await sync_interval(self.sf, self.client, iv, now)
                if n:
                    log.info("cycle: %d candle %s baru", n, iv)
            except Exception as e:
                errors.append(f"{iv}: {type(e).__name__}")
                log.warning("cycle sync %s failed: %s", iv, e)
        self.error = "; ".join(errors) or None
        self._daily_last = await asyncio.to_thread(self._last, "1d")

    def _last(self, interval: str) -> int | None:
        with self.sf() as s:
            return last_time(s, interval)

    def candles(self, interval: str, before: int | None, limit: int):
        with self.sf() as s:
            return load(s, interval, before, limit)

    def state(self, now: int) -> dict:
        with self.sf() as s:
            last = {iv: last_time(s, iv) for iv in STEP}
            key = (last["1d"], now // 86400)
            if self._state is None or self._state_key != key:
                daily = load(s, "1d", None, DAILY_ALL)
                self._state, self._state_key = cycle_state(daily, now), key
        return {**self._state, "data": {"filling": self.filling, "last": last, "error": self.error}}
