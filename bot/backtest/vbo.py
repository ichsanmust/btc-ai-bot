"""VBO: volatility breakout harian (gaya Larry Williams) di simulator backtest.
Entry saat close 15m menembus open hari UTC ± k × range hari kemarin, SL = open hari, keluar saat hari UTC tutup
(atau setelah `max_hold_hours`). Maksimal 1 trade per hari UTC. Sinyal hanya memakai candle yang sudah tutup;
open hari diketahui sejak 00:00 UTC. Sizing lewat position_sizer seperti T1 (tanpa Risk Guard / Daily Brake,
karena SL = open hari tidak mengikuti batas jarak SL berbasis ATR milik entry AI)."""
from __future__ import annotations

import bisect
from dataclasses import asdict, dataclass

from bot.backtest.data import Data
from bot.backtest.engine import FEES, LIQ_BUFFER_PCT, MMR, START_EQUITY, STEP, RunResult, _may_touch
from bot.backtest.sim import SimBroker
from bot.position_sizer import size_order
from bot.replay.data import tick_path
from bot.settings_store import BotSettings

DAY = 86400
CHECK = 900  # sinyal dicek di setiap candle 15m tutup


@dataclass(frozen=True)
class VboParams:
    k: float = 0.7
    trend: bool = True          # long hanya bila close 1D terakhir > SMA(trend_days); short kebalikannya
    trend_days: int = 20
    allow_short: bool = False
    max_hold_hours: int = 0     # 0 = tahan sampai hari UTC tutup


VBO_DEFAULT = VboParams()


def levels(d: Data, b: int, p: VboParams) -> tuple[float, float, bool, bool] | None:
    """(open hari, range kemarin, long boleh, short boleh) pada waktu `b`, atau None bila data kurang."""
    k = d.c1d.last_closed(b)  # candle 1D kemarin
    if k < p.trend_days or k + 1 >= len(d.c1d.time) or d.c1d.time[k + 1] != b - b % DAY:
        return None
    rng = d.c1d.high[k] - d.c1d.low[k]
    if rng <= 0:
        return None
    sma = sum(d.c1d.close[k - p.trend_days + 1:k + 1]) / p.trend_days
    up_trend = d.c1d.close[k] > sma
    long_ok = up_trend or not p.trend
    short_ok = p.allow_short and (not up_trend or not p.trend)
    return d.c1d.open[k + 1], rng, long_ok, short_ok


def signal(close: float, day_open: float, rng: float, long_ok: bool, short_ok: bool, k: float) -> str | None:
    if long_ok and close > day_open + k * rng:
        return "LONG"
    if short_ok and close < day_open - k * rng:
        return "SHORT"
    return None


def run_vbo(d: Data, p: VboParams, start: int, end: int, settings: BotSettings | None = None) -> RunResult:
    s = settings or BotSettings()
    broker = SimBroker(FEES, START_EQUITY)
    res = RunResult("VBO", asdict(p), start, end, broker.closed)
    c5 = d.c5m
    i0, i1 = bisect.bisect_left(c5.time, start), bisect.bisect_left(c5.time, end)
    f_ts = [t for t, _ in d.funding]
    f_i = bisect.bisect_right(f_ts, start)
    traded_day = None
    for i in range(i0, i1):
        hi, lo = c5.high[i], c5.low[i]
        b = c5.time[i] + STEP
        t = broker.active
        if t is not None and _may_touch(t, hi, lo, b):
            for ts, price in tick_path(c5.candle(i)):
                broker.on_tick(price, ts)
        close = c5.close[i]
        while f_i < len(f_ts) and f_ts[f_i] <= b:
            t = broker.active
            if t is not None and t.filled_ts <= f_ts[f_i]:
                broker.apply_funding(d.funding[f_i][1], close)
            f_i += 1
        day0 = b - b % DAY
        if broker.active is not None or b % CHECK or b % DAY == 0 or traded_day == day0 or i + 1 >= len(c5.time):
            continue
        lv = levels(d, b, p)
        if lv is None:
            continue
        day_open, rng, long_ok, short_ok = lv
        side = signal(close, day_open, rng, long_ok, short_ok, p.k)
        if side is None:
            continue
        res.signals += 1
        traded_day = day0
        fill_ref = c5.open[i + 1]
        if (side == "LONG") != (fill_ref > day_open):
            res.rejections["gap_past_stop"] = res.rejections.get("gap_past_stop", 0) + 1
            continue
        order = size_order(side, "MARKET", fill_ref, day_open, None, broker.equity, 1.0, s.max_leverage, MMR,
                           LIQ_BUFFER_PCT)
        if order is None:
            res.rejections["leverage_impossible"] = res.rejections.get("leverage_impossible", 0) + 1
            continue
        tr = broker.open_market(order, fill_ref, b, 24, "VBO")
        deadline = day0 + DAY
        if p.max_hold_hours:
            deadline = min(deadline, b + p.max_hold_hours * 3600)
        tr.deadline_ts = deadline
    if broker.active is not None:
        j = max(i0, i1 - 1)
        broker.close_now(c5.close[j], c5.time[j] + STEP)
    return res
