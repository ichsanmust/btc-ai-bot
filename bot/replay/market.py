"""ReplayMarketView: MarketView dari candle historis (pengganti LiveMarketView di replay)."""
from __future__ import annotations

import bisect
import math

from bot.engine.runner import N_1D, N_1H, N_4H, N_ATR
from bot.market.context import build_market_context
from bot.market.indicators import atr_simple
from bot.market.types import Candle, Funding
from bot.replay.data import Series

_STEP = {"5m": 300, "15m": 900, "1h": 3600, "4h": 4 * 3600, "1d": 86400}
_FUNDING_PERIOD = 8 * 3600


def _aggregate_15m(c5m: list[Candle]) -> list[Candle]:
    """Candle 15m dari tiga candle 5m; kelompok yang tidak lengkap dibuang (dianggap celah data)."""
    groups: dict[int, list[Candle]] = {}
    for c in c5m:
        groups.setdefault(c.time // 900 * 900, []).append(c)
    return [Candle(t, g[0].open, max(c.high for c in g), min(c.low for c in g), g[-1].close, sum(c.volume for c in g))
            for t, g in groups.items() if len(g) == 3]


class ReplayMarketView:
    """Candle tutup per `now` saja, seperti LiveMarketView. `price` diisi driver di setiap tick."""

    def __init__(self, series: Series, mmr: float):
        self.series = series
        self.mmr = mmr
        self.price = math.nan
        self._atr = math.nan
        self._candles = {"5m": series.c5m, "15m": _aggregate_15m(series.c5m), "1h": series.c1h, "4h": series.c4h, "1d": series.c1d}
        self._times = {k: [c.time for c in v] for k, v in self._candles.items()}
        self._funding_ts = [t for t, _ in series.funding]

    def closed(self, tf: str, now: int, n: int) -> list[Candle]:
        """Maksimal n candle terakhir yang sudah tutup pada `now` (time + step <= now)."""
        end = bisect.bisect_right(self._times[tf], now - _STEP[tf])
        return self._candles[tf][max(0, end - n):end]

    def _funding(self, now: int) -> Funding:
        i = bisect.bisect_right(self._funding_ts, now)
        rate = self.series.funding[i - 1][1] if i else 0.0
        if i < len(self._funding_ts):
            nxt = self._funding_ts[i]
        else:
            nxt = (self._funding_ts[-1] if self._funding_ts else now) + _FUNDING_PERIOD
        return Funding(rate=rate, next_settle_ts=nxt)

    def _cache_atr(self, c1h: list[Candle]) -> None:
        atr = atr_simple(c1h, 14)
        self._atr = atr[-1] if atr and atr[-1] is not None else math.nan

    def refresh_atr(self, now: int) -> None:
        self._cache_atr(self.closed("1h", now, N_ATR))

    async def context(self, now: int) -> dict:
        c1h = self.closed("1h", now, N_1H)
        c4h = self.closed("4h", now, N_4H)
        c1d = self.closed("1d", now, N_1D)
        self._cache_atr(c1h)
        return build_market_context(c1h, c4h, c1d, self.price, now, self._funding(now), [])

    def atr1h(self) -> float:
        return self._atr
