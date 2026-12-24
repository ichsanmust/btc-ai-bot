"""Pendeteksi lonjakan harga untuk notifikasi Telegram. Hanya info: tidak membuka posisi dan tidak memanggil AI.
Pemicunya sama dengan spec 2026-12-23 §4 (jalur breakout AI, tidak lolos replay)."""
from __future__ import annotations

from dataclasses import dataclass

from bot.market.indicators import atr_simple
from bot.market.types import Candle

MOVE_ATR = 3.0
MOVE_BARS = 4  # gerak diukur dalam 1 jam terakhir
RANGE_BARS = 96  # rentang 24 jam sebelum gerak itu
N_15M = MOVE_BARS + RANGE_BARS
COOLDOWN_S = 4 * 3600  # satu lonjakan satu notifikasi, per arah
STEP_15M = 900
H = 3600


@dataclass(frozen=True)
class Spike:
    side: str  # UP|DOWN
    move_atr: float
    level: float  # high/low 24 jam yang ditembus
    close: float
    atr: float  # ATR 1h sebelum lonjakan


def spike_signal(c15: list[Candle], c1h: list[Candle], now: int) -> Spike | None:
    """Lonjakan pada candle 15m yang baru tutup, atau None. Kedua daftar: candle tertutup, urut naik.
    ATR memakai candle 1h yang tutup paling lambat 1 jam lalu, supaya lonjakan tidak menaikkan ambangnya sendiri."""
    bars = c15[-N_15M:]
    if len(bars) < N_15M or bars[-1].time - bars[0].time != (N_15M - 1) * STEP_15M:
        return None  # kurang atau bolong
    if not 0 <= now - (bars[-1].time + STEP_15M) < STEP_15M:
        return None  # basi
    atr = atr_simple([c for c in c1h if c.time + H <= now - H], 14)
    if not atr or not atr[-1]:
        return None
    prior, move = bars[:RANGE_BARS], bars[RANGE_BARS:]
    close = move[-1].close
    hi, lo = max(c.high for c in prior), min(c.low for c in prior)
    up = (close - min(c.low for c in move)) / atr[-1]
    down = (max(c.high for c in move) - close) / atr[-1]
    if up > MOVE_ATR and close > hi:
        return Spike("UP", up, hi, close, atr[-1])
    if down > MOVE_ATR and close < lo:
        return Spike("DOWN", down, lo, close, atr[-1])
    return None
