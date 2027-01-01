"""Tembus rentang 24 jam di candle 15 menit dan volumenya (spec 2027-01-01). Volume kuat: AI Perencana langsung ikut
searah. Volume lemah: skenario AI yang terkonfirmasi di tembus itu ditolak. Tidak memanggil AI."""
from __future__ import annotations

from dataclasses import dataclass

from bot.market.context import rel_volume
from bot.market.indicators import atr_simple
from bot.market.types import Candle

VOLUME_MIN = 2.5  # volume MEXC 1 jam terakhir dibanding rata-rata per jam 7 hari; setara 3x di volume Binance
VOLUME_BARS = 4  # 1 jam, termasuk candle yang menembus
RANGE_BARS = 96  # rentang 24 jam sebelum candle itu
STEP_15M = 900
H = 3600


@dataclass(frozen=True)
class Breakout:
    followed_side: str  # LONG|SHORT, arah tembusnya
    ts: int  # candle 15m yang menembus tutup
    level: float  # high atau low 24 jam yang ditembus
    volume: float  # kali rata-rata 7 hari
    atr: float  # ATR 1h tanpa jam terakhir; 0 bila tidak tersedia

    @property
    def strong(self) -> bool:
        return self.volume >= VOLUME_MIN


def breakout(c15: list[Candle], c1h: list[Candle], now: int) -> Breakout | None:
    """Candle 15m yang baru tutup menutup di luar rentang 24 jam sebelumnya, atau None. Kedua daftar: candle
    tertutup, urut naik. None juga bila candle 7 hari tidak lengkap, karena volumenya tidak bisa dinilai."""
    if not c15 or not 0 <= now - (c15[-1].time + STEP_15M) < STEP_15M:
        return None
    volume = rel_volume(c15, VOLUME_BARS)
    if volume is None:
        return None
    last, prior = c15[-1], c15[-RANGE_BARS - 1:-1]
    hi, lo = max(c.high for c in prior), min(c.low for c in prior)
    if lo <= last.close <= hi:
        return None
    atr = atr_simple([c for c in c1h if c.time + H <= now - H], 14)
    side, level = ("LONG", hi) if last.close > hi else ("SHORT", lo)
    return Breakout(side, last.time + STEP_15M, level, volume, (atr[-1] if atr else None) or 0.0)
