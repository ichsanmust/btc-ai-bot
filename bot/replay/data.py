"""Data historis Binance untuk replay: muat, samarkan, dan pecah jadi tick."""
from __future__ import annotations

import bisect
import gzip
import json
import random
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from bot.market.types import Candle

WEEK = 604800
WARMUP_4H = 800  # sama dengan N_EMA di bot/engine/runner.py
TAIL_SECONDS = 74 * 3600  # 72 jam batas tahan + 1 jam setelah jendela, dengan sisa 1 jam
TICKS_PER_CANDLE = 30
TICK_SECONDS = 10

SKIP_HINT = "Data Binance belum ada: salin data/btc_klines/binance dari project lama ke data/binance"

# (file, nama field, lama satu candle dalam detik)
_CANDLE_FILES = {
    "c5m": ("BTC_USDT_Min5.json.gz", 300),
    "c1h": ("BTC_USDT_Min60.json.gz", 3600),
    "c4h": ("BTC_USDT_Hour4.json.gz", 4 * 3600),
    "c1d": ("BTC_USDT_Day1.json.gz", 86400),
}
_FUNDING_FILE = "BTCUSDT_funding.json.gz"
_FUNDING_PERIOD = 8 * 3600


class DataMissing(Exception):
    """File data tidak ada atau rentang waktu tidak tertutup data."""


@dataclass(frozen=True)
class Mask:
    time_shift: int
    price_factor: float

    @classmethod
    def none(cls) -> "Mask":
        return cls(0, 1.0)

    @classmethod
    def random(cls, seed: int, start_ts: int) -> "Mask":
        """Pergeseran kelipatan 7 hari sehingga start jatuh di 2031-2033; faktor harga 0.85-1.15."""
        rng = random.Random(f"{seed}:{start_ts}")
        lo = int(datetime(2031, 1, 1, tzinfo=timezone.utc).timestamp())
        hi = int(datetime(2033, 11, 1, tzinfo=timezone.utc).timestamp())
        target = rng.randrange(lo, hi)
        weeks = -(-(target - start_ts) // WEEK)  # pembulatan ke atas
        return cls(weeks * WEEK, rng.uniform(0.85, 1.15))


@dataclass
class Series:
    c5m: list[Candle]
    c1h: list[Candle]
    c4h: list[Candle]
    c1d: list[Candle]
    funding: list[tuple[int, float]]


def _read_json(path: Path):
    if not path.exists():
        raise DataMissing(f"{SKIP_HINT} (tidak ada: {path})")
    with gzip.open(path, "rt") as f:
        return json.load(f)


def _slice_candles(rows: list[dict], period: int, lo: int, hi: int, name: str, mask: Mask) -> list[Candle]:
    times = [r["time"] for r in rows]
    if not rows or times[0] > lo or times[-1] + period < hi:
        have = (f"{datetime.fromtimestamp(times[0], timezone.utc):%Y-%m-%d} s.d. "
                f"{datetime.fromtimestamp(times[-1] + period, timezone.utc):%Y-%m-%d}") if rows else "kosong"
        need = (f"{datetime.fromtimestamp(lo, timezone.utc):%Y-%m-%d} s.d. "
                f"{datetime.fromtimestamp(hi, timezone.utc):%Y-%m-%d}")
        raise DataMissing(f"Data {name} tidak menutup rentang yang dibutuhkan ({need}); data ada: {have}")
    i, j = bisect.bisect_left(times, lo), bisect.bisect_right(times, hi)
    f, s = mask.price_factor, mask.time_shift
    return [Candle(r["time"] + s, r["open"] * f, r["high"] * f, r["low"] * f, r["close"] * f, r["volume"])
            for r in rows[i:j]]


def load_series(data_dir: Path, start: int, end: int, mask: Mask) -> Series:
    """Muat candle dan funding untuk [start - WARMUP_4H candle 4h, end + 74 jam], lalu samarkan."""
    lo = start - WARMUP_4H * 4 * 3600
    hi = end + TAIL_SECONDS
    out: dict[str, list[Candle]] = {}
    for key, (fname, period) in _CANDLE_FILES.items():
        out[key] = _slice_candles(_read_json(data_dir / fname), period, lo, hi, fname, mask)
    frows = _read_json(data_dir / _FUNDING_FILE)
    ftimes = [r[0] for r in frows]
    if not frows or ftimes[0] > lo + _FUNDING_PERIOD:
        raise DataMissing(f"Data funding tidak menutup rentang yang dibutuhkan (mulai {lo})")
    i, j = bisect.bisect_left(ftimes, lo), bisect.bisect_right(ftimes, hi)
    funding = [(r[0] + mask.time_shift, r[1]) for r in frows[i:j]]
    return Series(funding=funding, **out)


def tick_path(c: Candle, n: int = TICKS_PER_CANDLE) -> list[tuple[int, float]]:
    """n tick (tiap 10 detik): open -> ekstrem yang lebih dekat ke open -> ekstrem lain -> close."""
    if c.high - c.open <= c.open - c.low:
        first, second = c.high, c.low
    else:
        first, second = c.low, c.high
    last = n - 1
    # waypoint (indeks tick, harga), interpolasi linear di antaranya
    pts = [(0, c.open), (last // 3, first), (2 * last // 3, second), (last, c.close)]
    prices: list[float] = []
    for (i0, p0), (i1, p1) in zip(pts, pts[1:]):
        for i in range(i0, i1):
            prices.append(p0 + (p1 - p0) * (i - i0) / (i1 - i0))
    prices.append(c.close)
    return [(c.time + i * TICK_SECONDS, p) for i, p in enumerate(prices)]


def minute_candles(c: Candle) -> list[Candle]:
    """5 candle 1m dari jalur tick yang sama (volume dibagi rata)."""
    ticks = tick_path(c)
    per = len(ticks) // 5
    out = []
    for m in range(5):
        chunk = [p for _, p in ticks[m * per:(m + 1) * per]]
        out.append(Candle(c.time + 60 * m, chunk[0], max(chunk), min(chunk), chunk[-1], c.volume / 5))
    return out
