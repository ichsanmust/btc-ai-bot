"""Aturan R1 / R1-NY: syarat Entry Agent (prompt entry-tighten) dan guardrail Position Manager sebagai kode.
Semua fungsi hanya membaca candle yang sudah tutup pada waktu `now` (spec §5)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from bot.backtest.data import Data
from bot.backtest.sim import SimTrade
from bot.market.context import SESSIONS
from bot.risk_guard import (BEP_MIN_R, ROUTINE_TIGHTEN_MIN_R, SL_MAX_ATR, SL_MIN_ATR, TIGHTEN_MIN_ATR,
                            EntryProposal, check_release_tp, check_tighten_sl, release_lock_sl)
from bot.trailing import trail_sl

H = 3600
DAY = 86400
ROUND_STEP = 1000.0
SWING_LOOKBACK = 48
NY = ZoneInfo("America/New_York")
LOCK_R = BEP_MIN_R + 0.01        # batas bawah routine_tighten_sl_range (AIRunner)
LOCK_MIN_ATR = TIGHTEN_MIN_ATR + 0.01


@dataclass(frozen=True)
class Params:
    n_days_1d: int = 3
    sl_buffer_atr: float = 0.2
    tp_r: float = 2.0
    release_tp: bool = True
    swing_k: int = 3
    ny_window: tuple[int, int] = (8, 12)
    max_hold_hours: int = 24
    ny_only: bool = False
    check_step: int = H


R1_DEFAULT = Params()
R1NY_DEFAULT = Params(max_hold_hours=5, ny_only=True, check_step=900)


def _ind(series: list[float | None], k: int) -> float | None:
    return series[k] if k >= 0 else None


def atr_1h(d: Data, now: int) -> float | None:
    return _ind(d.ind.atr14_1h, d.c1h.last_closed(now))


# ---- inti murni (dipakai simulator dan RuleLLM replay) -------------------------------------------------
def trend_4h_from(price: float, e20: float | None, e50: float | None) -> str | None:
    if e20 is None or e50 is None:
        return None
    if price > e20 > e50:
        return "LONG"
    if price < e20 < e50:
        return "SHORT"
    return None


def trend_1d_from(highs: list[float], lows: list[float], n: int) -> str | None:
    """Candle 1D tutup (lama -> baru): n terakhir vs n sebelumnya, high dan low sama-sama naik/turun."""
    if len(highs) < 2 * n:
        return None
    rec_hi, rec_lo = max(highs[-n:]), min(lows[-n:])
    pre_hi, pre_lo = max(highs[-2 * n:-n]), min(lows[-2 * n:-n])
    if rec_hi > pre_hi and rec_lo > pre_lo:
        return "LONG"
    if rec_hi < pre_hi and rec_lo < pre_lo:
        return "SHORT"
    return None


def swing_levels(values: list[float], k: int, long: bool) -> list[float]:
    """Swing low (long) / high: nilai yang lebih rendah/tinggi dari k nilai di kiri dan kanannya."""
    out = []
    for i in range(k, len(values) - k):
        nb = values[i - k:i] + values[i + 1:i + k + 1]
        if (long and all(values[i] < v for v in nb)) or (not long and all(values[i] > v for v in nb)):
            out.append(values[i])
    return out


def pick_level(cands: list[float], side: str, price: float, atr: float) -> float | None:
    """Level terdekat di sisi SL (di bawah harga untuk LONG) dengan jarak 0.5-3x ATR 1h."""
    best = None
    for lv in cands:
        dist = price - lv if side == "LONG" else lv - price
        if SL_MIN_ATR * atr <= dist <= SL_MAX_ATR * atr and (best is None or dist < best[0]):
            best = (dist, lv)
    return None if best is None else best[1]


def proposal_from(side: str, level: float, price: float, atr: float, p: "Params") -> EntryProposal | None:
    sl = _stop_loss(side, level, p.sl_buffer_atr * atr)
    dist = price - sl if side == "LONG" else sl - price
    if not SL_MIN_ATR * atr <= dist <= SL_MAX_ATR * atr:
        return None
    tp = price + p.tp_r * dist if side == "LONG" else price - p.tp_r * dist
    return EntryProposal(side, price, sl, tp)


# ---- pembungkus untuk Data simulator ----------------------------------------------------------------------
def trend_4h(d: Data, now: int, price: float) -> str | None:
    k = d.c4h.last_closed(now)
    return trend_4h_from(price, _ind(d.ind.ema20_4h, k), _ind(d.ind.ema50_4h, k))


def trend_1d(d: Data, now: int, n: int) -> str | None:
    k = d.c1d.last_closed(now)
    lo = max(0, k - 2 * n + 1)
    return trend_1d_from(d.c1d.high[lo:k + 1], d.c1d.low[lo:k + 1], n)


def _candidates(d: Data, now: int, side: str, swing_k: int) -> list[float]:
    long = side == "LONG"
    pick = d.c1h.low if long else d.c1h.high
    out: list[float] = []
    day0 = now // DAY * DAY
    kd = d.c1d.last_closed(now)
    if kd >= 0 and d.c1d.time[kd] == day0 - DAY:
        out.append(d.c1d.low[kd] if long else d.c1d.high[kd])
    k = d.c1h.last_closed(now)
    if k < 0:
        return out
    for name in ("asia", "london"):
        a, b = SESSIONS[name]
        vals = [pick[i] for i in range(k, -1, -1) if d.c1h.time[i] >= day0
                and a * H <= d.c1h.time[i] - day0 < b * H]
        if vals:
            out.append(min(vals) if long else max(vals))
    out += swing_levels(pick[max(0, k - SWING_LOOKBACK + 1):k + 1], swing_k, long)
    for e in (d.ind.ema20_1h[k], d.ind.ema50_1h[k]):
        if e is not None:
            out.append(e)
    return out


def find_level(d: Data, now: int, side: str, price: float, atr: float, swing_k: int) -> float | None:
    return pick_level(_candidates(d, now, side, swing_k), side, price, atr)


def _stop_loss(side: str, level: float, buf: float) -> float:
    """Level ± buffer; bila angka bulat 1.000 terdekat di sisi luar level masih dalam satu buffer dari SL,
    SL dipindah ke luar angka bulat itu (sasaran stop hunt)."""
    if side == "LONG":
        sl = level - buf
        r = math.floor(level / ROUND_STEP) * ROUND_STEP
        return r - buf if r >= sl - buf else sl
    sl = level + buf
    r = math.ceil(level / ROUND_STEP) * ROUND_STEP
    return r + buf if r <= sl + buf else sl


def build_proposal(d: Data, now: int, price: float, p: Params) -> EntryProposal | None:
    atr = atr_1h(d, now)
    if not atr or atr <= 0:
        return None
    side = trend_4h(d, now, price)
    if side is None or trend_1d(d, now, p.n_days_1d) != side:
        return None
    level = find_level(d, now, side, price, atr, p.swing_k)
    if level is None:
        return None
    return proposal_from(side, level, price, atr, p)


def in_ny_window(now: int, window: tuple[int, int]) -> bool:
    """Jam New York (ikut musim panas/dingin AS) dari waktu pengecekan `now` dalam [a, b)."""
    h = datetime.fromtimestamp(now, NY).hour
    return window[0] <= h < window[1]


def manage(t: SimTrade, price: float, atr: float, p: Params) -> tuple[str, float] | None:
    """Pengganti Position Manager di pemeriksaan rutin: RELEASE, lalu LOCK, lalu TRAIL (spec §5.2)."""
    risk = abs(t.fill_price - t.sl_initial)
    if risk <= 0 or not atr or atr <= 0:
        return None
    long = t.side == "LONG"
    if t.trail_active:
        new = trail_sl(t.side, t.sl_current, t.trail_best, atr)
        return ("TRAIL", new) if new != t.sl_current else None
    if p.release_tp and check_release_tp(t.side, t.fill_price, t.sl_initial, price, t.trail_active) is None:
        return "RELEASE", release_lock_sl(t.side, t.fill_price, t.sl_initial, t.sl_current)
    r_now = ((price - t.fill_price) if long else (t.fill_price - price)) / risk
    if t.lock_done or r_now < ROUTINE_TIGHTEN_MIN_R:
        return None
    if long:
        new = max(t.sl_current + 0.1, t.fill_price + LOCK_R * risk)
        if new > price - LOCK_MIN_ATR * atr:
            return None
    else:
        new = min(t.sl_current - 0.1, t.fill_price - LOCK_R * risk)
        if new < price + LOCK_MIN_ATR * atr:
            return None
    if check_tighten_sl(t.side, t.fill_price, t.sl_initial, t.sl_current, new, price, atr, emergency=False):
        return None
    return "LOCK", new
