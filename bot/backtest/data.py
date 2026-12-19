"""Data Binance 2020-2025 untuk backtest: dimuat sekali sebagai list paralel, indikator dihitung sekali.
Nilai indikator di indeks k hanya memakai candle <= k (EMA/ATR rekursif ke depan), jadi tidak bocor."""
from __future__ import annotations

import bisect
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from bot.market.indicators import atr_simple, ema
from bot.market.types import Candle
from bot.replay.data import _CANDLE_FILES, _FUNDING_FILE, _read_json

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "binance"
IS_START = int(datetime(2020, 1, 1, tzinfo=timezone.utc).timestamp())
IS_END = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp())
_FILES = {**{k: v for k, v in _CANDLE_FILES.items()}, "c15m": ("BTC_USDT_Min15.json.gz", 900)}


@dataclass
class Bars:
    time: list[int]
    open: list[float]
    high: list[float]
    low: list[float]
    close: list[float]
    volume: list[float]
    period: int

    @classmethod
    def from_rows(cls, rows: list[dict], period: int) -> "Bars":
        rows = sorted(rows, key=lambda r: r["time"])
        return cls([int(r["time"]) for r in rows], [float(r["open"]) for r in rows],
                   [float(r["high"]) for r in rows], [float(r["low"]) for r in rows],
                   [float(r["close"]) for r in rows], [float(r["volume"]) for r in rows], period)

    def candle(self, i: int) -> Candle:
        return Candle(self.time[i], self.open[i], self.high[i], self.low[i], self.close[i], self.volume[i])

    def last_closed(self, ts: int) -> int:
        """Indeks candle terakhir yang sudah tutup di `ts` (time + period <= ts), atau -1."""
        return bisect.bisect_right(self.time, ts - self.period) - 1


@dataclass
class Indicators:
    ema20_1h: list[float | None]
    ema50_1h: list[float | None]
    atr14_1h: list[float | None]
    ema20_4h: list[float | None]
    ema50_4h: list[float | None]


@dataclass
class Data:
    c5m: Bars
    c15m: Bars
    c1h: Bars
    c4h: Bars
    c1d: Bars
    funding: list[tuple[int, float]]
    ind: Indicators

    @classmethod
    def from_bars(cls, c5m: Bars, c15m: Bars, c1h: Bars, c4h: Bars, c1d: Bars,
                  funding: list[tuple[int, float]]) -> "Data":
        ind = Indicators(ema(c1h.close, 20), ema(c1h.close, 50), atr_simple(_candles(c1h), 14),
                         ema(c4h.close, 20), ema(c4h.close, 50))
        return cls(c5m, c15m, c1h, c4h, c1d, funding, ind)


def _candles(b: Bars) -> list[Candle]:
    return [b.candle(i) for i in range(len(b.time))]


def load_data(data_dir: Path = DATA_DIR) -> Data:
    bars = {k: Bars.from_rows(_read_json(data_dir / f), p) for k, (f, p) in _FILES.items()}
    funding = sorted((int(t), float(r)) for t, r in _read_json(data_dir / _FUNDING_FILE))
    return Data.from_bars(bars["c5m"], bars["c15m"], bars["c1h"], bars["c4h"], bars["c1d"], funding)
