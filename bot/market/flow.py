"""Delta (CVD) pasar spot dari data publik Binance: MEXC tidak memisahkan volume beli dan jual di candle-nya. Hanya info
untuk AI Perencana. Tanpa kunci API dan tanpa data pribadi. Gagal atau lambat berarti None, bot tetap jalan."""
import asyncio
import logging
import math
from collections.abc import Callable

import httpx

log = logging.getLogger(__name__)

BASE = "https://data-api.binance.vision"  # bisa diganti di Setting bila diblokir
TIMEOUT_S = 3  # untuk seluruh permintaan
STEP = 900
WINDOWS = {"1h": 4, "4h": 16, "24h": 96}  # jumlah candle 15 menit


def _delta(rows: list, start: int) -> dict[str, float]:
    """Persen (beli taker - jual taker) dari volume total. ValueError bila candle-nya tidak lengkap atau tidak wajar."""
    if [int(r[0]) for r in rows] != [(start + i * STEP) * 1000 for i in range(max(WINDOWS.values()))]:
        raise ValueError("candle tidak lengkap")
    volume, buy = [float(r[5]) for r in rows], [float(r[9]) for r in rows]
    out = {k: round(100 * (2 * sum(buy[-n:]) / sum(volume[-n:]) - 1), 1) for k, n in WINDOWS.items()}
    if not all(math.isfinite(v) and -100 <= v <= 100 for v in out.values()):
        raise ValueError("angka tidak wajar")
    return out


class BinanceFlow:
    def __init__(self, http: httpx.AsyncClient | None = None, base: Callable[[], str] = lambda: BASE):
        self._base = base
        self._http = http or httpx.AsyncClient(timeout=TIMEOUT_S)

    async def delta_pct(self, now: int) -> dict[str, float] | None:
        """Delta 1, 4, dan 24 jam dari candle 15 menit yang sudah tutup pada `now`."""
        n, end = max(WINDOWS.values()), now // STEP * STEP
        start = end - n * STEP
        params = {"symbol": "BTCUSDT", "interval": "15m", "startTime": start * 1000, "endTime": end * 1000 - 1, "limit": n}
        try:
            async with asyncio.timeout(TIMEOUT_S):
                r = await self._http.get(self._base() + "/api/v3/klines", params=params)
            r.raise_for_status()
            return _delta(r.json(), start)
        except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, LookupError, ArithmeticError) as e:
            log.warning("delta Binance tidak tersedia: %s %s", type(e).__name__, e)
            return None
