"""Pembanding tanpa AI untuk replay breakout: setiap sinyal lonjakan diikuti dengan aturan tetap (spec 2026-12-23 §8).
Memakai `breakout_signal` yang sama dengan bot. Seperti di bot: sinyal saat posisi terbuka atau dalam jeda dilewati."""
from __future__ import annotations

import bisect

from bot.engine.breakout import COOLDOWN_S, N_15M, STEP_15M, Breakout, breakout_signal
from bot.engine.runner import N_ATR
from bot.replay.data import Series
from bot.replay.market import ReplayMarketView

SL_ATR = 2.0
TP_R = 3.0
MAX_HOLD_S = 24 * 3600


def _simulate(series: Series, i: int, b: Breakout, cost_pct: float) -> tuple[float, int]:
    """Masuk di open candle 5m `i`; kembalikan (R bersih, waktu keluar). SL dan TP dalam satu candle = SL."""
    d = 1 if b.side == "LONG" else -1
    entry, start = series.c5m[i].open, series.c5m[i].time
    risk = SL_ATR * b.atr
    cost = cost_pct / 100 * entry / risk
    last = series.c5m[i]
    for c in series.c5m[i:]:
        if c.time >= start + MAX_HOLD_S:
            break
        last = c
        worst, best = (c.low, c.high) if d > 0 else (c.high, c.low)
        if (worst - entry) * d <= -risk:
            return -1.0 - cost, c.time + 300
        if (best - entry) * d >= TP_R * risk:
            return TP_R - cost, c.time + 300
    return (last.close - entry) * d / risk - cost, last.time + 300


def reference(series: Series, start: int, end: int, cost_pct: float) -> list[dict]:
    """Trade aturan tetap dalam [start, end). `cost_pct`: biaya bolak-balik dalam persen nilai posisi."""
    view = ReplayMarketView(series, 0.0)
    times = [c.time for c in series.c5m]
    out: list[dict] = []
    busy_until, last_signal = start, None
    for ts in range(start, end, STEP_15M):
        if ts < busy_until or (last_signal is not None and ts - last_signal < COOLDOWN_S):
            continue
        i = bisect.bisect_left(times, ts)
        if i == len(times) or times[i] != ts:
            continue
        b = breakout_signal(view.closed("15m", ts, N_15M), view.closed("1h", ts, N_ATR), ts)
        if b is None:
            continue
        r, busy_until = _simulate(series, i, b, cost_pct)
        last_signal = ts
        out.append({"ts": ts, "side": b.side, "r": r})
    return out
