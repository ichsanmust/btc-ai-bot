"""Background sync of Binance candles + cached cycle state for the Cycle page.

Runs beside the BotRunner, never inside it: a failure here only affects the Cycle page.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import asdict

from bot.cycle.alerts import alert_events
from bot.cycle.detect import cycle_state
from bot.cycle.source import STEP
from bot.cycle.store import last_time, load, sync_interval
from bot.settings_store import get_state, load_settings, set_state

log = logging.getLogger(__name__)

ORDER = ("1d", "1w", "4h", "1h")  # daily first: it drives the detection
DAILY_ALL = 100_000
LIVE_TTL = 5      # seconds: the page polls about every 10 s, many tabs share one Binance call
LIVE_LIMIT = 3   # running candle + the closed ones the 5-minute sync may not have stored yet
SENT_KEY = "cycle_alerts_sent"
RECENT = 3 * 86400   # a new key for an older event (rule change, downtime) is marked, not sent


class CycleService:
    def __init__(self, sf, client, every: int = 300, notifier=None):
        self.sf = sf
        self.client = client
        self.notifier = notifier
        self._alert_day: int | None = None   # last daily candle the alerts were checked for
        self.every = every
        self.filling = True
        self.error: str | None = None
        self._task: asyncio.Task | None = None
        self._state: dict | None = None
        self._state_key: tuple | None = None
        self._live: dict[str, tuple[int, dict]] = {}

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
            try:
                await self._maybe_alert(int(time.time()))
            except Exception:
                log.exception("cycle alerts failed")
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

    async def _maybe_alert(self, now: int) -> None:
        """Alerts only when a new closed daily candle arrived (signals change once a day)."""
        last = await asyncio.to_thread(self._last_daily)
        if last is None or last == self._alert_day:
            return
        await self.check_alerts(now)
        self._alert_day = last   # only after success: a failed check retries on the next loop

    def _last_daily(self) -> int | None:
        with self.sf() as s:
            return last_time(s, "1d")

    async def check_alerts(self, now: int) -> int:
        """Send the events not sent yet; returns how many were sent.

        First run (no stored keys) and switch off: mark the events as sent without sending, so a
        restart or switching the alerts on never replays old signals."""
        if self.notifier is None:
            return 0
        state = await asyncio.to_thread(self.state, now)
        if not state.get("ready"):
            return 0
        events = alert_events(state)

        def load_sent():
            with self.sf() as s:
                return get_state(s, SENT_KEY), load_settings(s).cycle_alert_telegram
        sent, on = await asyncio.to_thread(load_sent)
        first = sent is None
        known = set(sent or [])
        new = [(k, t, ts) for k, t, ts in events if k not in known]
        count = 0
        if not first and on:
            for k, text, ts in new:
                if ts is not None and ts >= now - RECENT:
                    await self.notifier.send(text)
                    count += 1
        if new or first:
            keys = [k for k, _, _ in events]   # every event key derives from history: bounded, never trimmed

            def save():
                with self.sf() as s:
                    set_state(s, SENT_KEY, keys)
            await asyncio.to_thread(save)
        return count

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

    async def live(self, interval: str, now: int) -> dict:
        """Latest candles from Binance for the chart only (never stored, never used for detection)."""
        hit = self._live.get(interval)
        if hit is not None and now - hit[0] < LIVE_TTL:
            return hit[1]
        step = STEP[interval]
        try:
            got = await self.client.fetch(interval, None, LIVE_LIMIT)
            out = {"candles": [{**asdict(c), "running": c.time + step > now} for c in got], "error": None}
        except Exception as e:
            out = {"candles": [], "error": type(e).__name__}
        self._live[interval] = (now, out)
        return out
