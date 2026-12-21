"""Loop backtest per candle 5m (spec §5-6), meniru urutan driver replay: tick dulu (30 tick tick_path, hanya
saat ada posisi atau arm T1 yang bisa tersentuh), lalu di batas candle: funding, pengelolaan posisi, entry."""
from __future__ import annotations

import bisect
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Literal

from bot.backtest.data import Data
from bot.backtest.rules import NY, Params, atr_1h, build_proposal, in_ny_window, manage
from bot.backtest.sim import SimBroker, SimTrade, day_state
from bot.broker import FeeConfig
from bot.daily_brake import brakes_block
from bot.engine.t1_baseline import T1_PARAMS, t1_arm
from bot.position_sizer import size_order
from bot.replay.data import tick_path
from bot.risk_guard import check_entry
from bot.settings_store import BotSettings

H = 3600
STEP = 300
FEES = FeeConfig(taker_pct=0.02, maker_pct=0.0, slippage_pct=0.02)  # default bot/config.py
MMR = 0.004
LIQ_BUFFER_PCT = 0.2
START_EQUITY = 1000.0
T1_WINDOW = T1_PARAMS["channel"] + 20  # cukup untuk Donchian 55 + ATR14 di candle terakhir


@dataclass
class RunResult:
    strategy: str
    params: dict
    start: int
    end: int
    trades: list[SimTrade]
    rejections: dict[str, int] = field(default_factory=dict)
    signals: int = 0


def _may_touch(t: SimTrade, hi: float, lo: float, candle_end: int) -> bool:
    """True bila candle bisa memicu keluar (SL/TP/likuidasi/waktu) atau trailing aktif."""
    if t.trail_active or candle_end >= t.deadline_ts:
        return True
    if t.side == "LONG":
        return lo <= max(t.sl_current, t.liq_price) or (t.tp is not None and hi >= t.tp)
    return hi >= min(t.sl_current, t.liq_price) or (t.tp is not None and lo <= t.tp)


def run(d: Data, strategy: Literal["R1", "R1-NY", "T1", "T1-LONG"], p: Params | None, start: int, end: int,
        settings: BotSettings | None = None, entry_end: int | None = None) -> RunResult:
    """Entry hanya di [start, entry_end) (default end); posisi terbuka di `end` ditutup (END)."""
    s = settings or BotSettings()
    entry_end = end if entry_end is None else entry_end
    broker = SimBroker(FEES, START_EQUITY)
    res = RunResult(strategy, asdict(p) if p else dict(T1_PARAMS), start, end, broker.closed)
    is_t1 = strategy in ("T1", "T1-LONG")
    long_only = strategy == "T1-LONG"  # T1 tanpa short: arm bawah diabaikan
    c5 = d.c5m
    i0 = bisect.bisect_left(c5.time, start)
    i1 = bisect.bisect_left(c5.time, end)
    f_ts = [t for t, _ in d.funding]
    f_i = bisect.bisect_right(f_ts, start)
    arm = None
    last_session = None

    def reject(reason: str) -> None:
        res.rejections[reason] = res.rejections.get(reason, 0) + 1

    def t1_fill(side: str, price: float, now: int) -> None:
        nonlocal arm
        dd = 1 if side == "LONG" else -1
        order = size_order(side, "MARKET", price, price - dd * arm.risk, price + dd * T1_PARAMS["tp_r"] * arm.risk,
                           broker.equity, 1.0, s.max_leverage, MMR, LIQ_BUFFER_PCT)
        arm = None
        if order is None:
            reject("leverage_impossible")
            return
        broker.open_market(order, price, now, T1_PARAMS["max_hours"], strategy)

    if is_t1:  # seperti BotRunner.start(): arm T1 disiapkan sebelum tick pertama
        k = d.c4h.last_closed(start)
        arm = t1_arm([d.c4h.candle(j) for j in range(max(0, k - T1_WINDOW), k + 1)]) if k >= 0 else None

    for i in range(i0, i1):
        t0 = c5.time[i]
        hi, lo = c5.high[i], c5.low[i]
        b = t0 + STEP
        # 1. tick
        need = (broker.active is not None and _may_touch(broker.active, hi, lo, b)) or (
            arm is not None and broker.active is None and (hi >= arm.hi or (not long_only and lo <= arm.lo)))
        if need:
            for ts, price in tick_path(c5.candle(i)):
                broker.on_tick(price, ts)
                if is_t1 and broker.active is None and arm is not None:
                    side = "LONG" if price >= arm.hi else \
                        "SHORT" if (not long_only and price <= arm.lo) else None
                    if side:
                        t1_fill(side, price, ts)
        close = c5.close[i]
        # 2. batas candle: funding (settle <= b, hanya posisi yang terisi sebelum settle)
        while f_i < len(f_ts) and f_ts[f_i] <= b:
            t = broker.active
            if t is not None and t.filled_ts <= f_ts[f_i]:
                broker.apply_funding(d.funding[f_i][1], close)
            f_i += 1
        if is_t1:
            if b % (4 * H) == 0:
                if broker.active is None and b < entry_end:
                    k = d.c4h.last_closed(b)
                    arm = t1_arm([d.c4h.candle(j) for j in range(max(0, k - T1_WINDOW), k + 1)]) if k >= 0 else None
                else:
                    arm = None
            continue
        t = broker.active
        if t is not None:
            if b % p.check_step == 0:
                atr = atr_1h(d, b)
                act = manage(t, close, atr, p)
                if act is not None and (act[0] != "TRAIL" or b % H == 0):  # trailing tiap 1h tutup seperti bot
                    kind, new_sl = act
                    if kind == "RELEASE":
                        broker.release_tp(new_sl, close)
                    else:
                        broker.set_sl(new_sl)
                        t.lock_done = t.lock_done or kind == "LOCK"
            continue
        if b % p.check_step or b >= entry_end or i + 1 >= len(c5.time):
            continue
        session = None
        if p.ny_only:
            if not in_ny_window(b, p.ny_window):
                continue
            session = datetime.fromtimestamp(b, NY).date()
            if session == last_session:
                continue
        prop = build_proposal(d, b, close, p)
        if prop is None:
            continue
        res.signals += 1
        blocked = brakes_block(day_state(broker, b), s, b, "FIRST")
        if blocked is not None:
            reject(blocked[0])
            continue
        g = check_entry(prop, close, atr_1h(d, b), broker.equity, s, MMR, LIQ_BUFFER_PCT)
        if not g.ok:
            reject(g.reason)
            continue
        broker.open_market(g.order, c5.open[i + 1], b, p.max_hold_hours, strategy)
        last_session = session
    if broker.active is not None:
        j = max(i0, i1 - 1)
        broker.close_now(c5.close[j], c5.time[j] + STEP)
    return res
