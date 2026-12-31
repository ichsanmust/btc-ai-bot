"""Pendeteksi lonjakan harga: notifikasi Telegram, larangan AI Perencana melawan arahnya, dan sinyal entry ikut
lonjakan (PlannerRunner). Tidak memanggil AI. Pemicunya sama dengan spec 2026-12-23 §4 (jalur breakout AI, tidak lolos replay)."""
from __future__ import annotations

from dataclasses import dataclass, field

from bot.market.indicators import atr_simple
from bot.market.types import Candle

MOVE_ATR = 3.0
MOVE_BARS = 4  # gerak diukur dalam 1 jam terakhir
RANGE_BARS = 96  # rentang 24 jam sebelum gerak itu
N_15M = MOVE_BARS + RANGE_BARS
COOLDOWN_S = 4 * 3600  # satu lonjakan satu notifikasi, per arah
BLOCK_S = 4 * 3600  # AI Perencana tidak masuk melawan lonjakan selama ini
STEP_15M = 900
H = 3600


@dataclass(frozen=True)
class Spike:
    side: str  # UP|DOWN
    move_atr: float
    level: float  # high/low 24 jam yang ditembus
    close: float
    atr: float  # ATR 1h sebelum lonjakan


@dataclass(frozen=True)
class RecentSpike:
    side: str  # UP|DOWN
    ts: int  # candle 15m yang memicunya tutup
    atr: float = field(default=0.0, compare=False)  # ATR 1h sebelum lonjakan

    @property
    def followed_side(self) -> str:
        return "LONG" if self.side == "UP" else "SHORT"

    @property
    def blocked_side(self) -> str:
        return "SHORT" if self.side == "UP" else "LONG"

    def status(self, now: int) -> dict:
        """Untuk Status bot di prompt rencana."""
        return {"side": self.side, "minutes_ago": max(0, now - self.ts) // 60, "blocked_side": self.blocked_side,
                "blocked_for_minutes": (self.ts + BLOCK_S - now) // 60}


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


def recent_spike(c15: list[Candle], c1h: list[Candle], now: int) -> RecentSpike | None:
    """Lonjakan terbaru yang masih kurang dari BLOCK_S, dihitung ulang dari candle."""
    last = now // STEP_15M * STEP_15M
    for t in range(last, now - BLOCK_S, -STEP_15M):
        found = spike_signal([c for c in c15 if c.time < t], c1h, t)
        if found is not None:
            return RecentSpike(found.side, t, found.atr)
    return None


def against_spike(side: str, spike: RecentSpike | None, now: int) -> tuple[str, dict] | None:
    """Kode penolakan bila `side` melawan lonjakan yang masih berlaku."""
    if spike is None or side != spike.blocked_side:
        return None
    return "against_spike", {"spike": spike.side, "minutes_ago": max(0, now - spike.ts) // 60, "block_h": BLOCK_S // H}
