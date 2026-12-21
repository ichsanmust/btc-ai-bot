"""Spot Binance BTCUSDT klines from the public market-data endpoint (no key, no user data)."""
from __future__ import annotations

import asyncio

import httpx

from bot.market.types import Candle

BASE = "https://data-api.binance.vision"
SYMBOL = "BTCUSDT"
STEP = {"1w": 604800, "1d": 86400, "4h": 14400, "1h": 3600}
START_TS = 1502928000  # 2017-08-17 UTC, first BTCUSDT candle on Binance
WEEK_START_TS = 1502668800  # 2017-08-14 Monday: the first weekly candle opens before START_TS
LIMIT = 1000
RETRIES = 3


class BinanceError(Exception):
    pass


def parse_binance(rows: list[list]) -> list[Candle]:
    return [Candle(int(r[0]) // 1000, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]))
            for r in rows]


class BinanceKlines:
    def __init__(self, base: str = BASE, http: httpx.AsyncClient | None = None):
        self._base = base.rstrip("/")
        self._http = http or httpx.AsyncClient(timeout=15)

    async def fetch(self, interval: str, start: int | None, limit: int = LIMIT) -> list[Candle]:
        """Candles from `start` (unix s); start=None gives the latest `limit`, running candle included."""
        params = {"symbol": SYMBOL, "interval": interval, "limit": limit}
        if start is not None:
            params["startTime"] = start * 1000
        last: Exception | None = None
        for attempt in range(RETRIES):
            try:
                r = await self._http.get(self._base + "/api/v3/klines", params=params)
                r.raise_for_status()
                rows = r.json()
                if not isinstance(rows, list):
                    raise ValueError("unexpected body")
                return parse_binance(rows)
            except (httpx.HTTPError, ValueError, TypeError, IndexError) as e:
                last = e
                if attempt < RETRIES - 1:
                    await asyncio.sleep(0.5 * 2 ** attempt)
        raise BinanceError(f"Binance klines {interval} failed: {type(last).__name__}") from last

    async def aclose(self) -> None:
        await self._http.aclose()
