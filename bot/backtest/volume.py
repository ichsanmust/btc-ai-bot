"""Uji resmi entry tembus volume (spec 2027-01-01 §4.1) dengan fungsi sinyal yang sama dengan bot live: masuk searah
tembus di harga pasar, SL 2x ATR, trailing 2x risiko awal tiap 5 menit, paling lama 72 jam, 1 entry per arah per 4 jam."""
from __future__ import annotations

import bisect
import json
from pathlib import Path

from bot.backtest.data import IS_END, IS_START, Data, load_data
from bot.backtest.engine import FEES, LIQ_BUFFER_PCT, MMR, START_EQUITY, STEP, RunResult, _may_touch
from bot.backtest.metrics import summarize
from bot.backtest.sim import SimBroker
from bot.broker import FeeConfig
from bot.engine.breakout import H, RANGE_BARS, breakout
from bot.engine.follow import SPIKE_EVERY_S, SPIKE_HOLD_H
from bot.engine.pair import SPIKE_TRAIL_R
from bot.market.context import VOLUME_AVG_BARS
from bot.replay.data import tick_path
from bot.risk_guard import check_spike_entry
from bot.settings_store import BotSettings
from bot.trailing import trail_sl

VOLUME_MIN = 3.0  # volume Binance; setara ambang live 2,5x di volume MEXC
API_FEES = FeeConfig(taker_pct=0.08, maker_pct=0.06, slippage_pct=0.02)


def signal(d: Data, b: int, volume_min: float):
    """The live signal at the 15m close `b`, or None. The range is checked first: it is cheap and rarely broken."""
    k = d.c15m.last_closed(b)
    if k < VOLUME_AVG_BARS or d.c15m.time[k] + 900 != b:
        return None
    close, lo = d.c15m.close[k], k - RANGE_BARS
    if min(d.c15m.low[lo:k]) <= close <= max(d.c15m.high[lo:k]):
        return None
    h = d.c1h.last_closed(b)
    found = breakout([d.c15m.candle(i) for i in range(k - VOLUME_AVG_BARS + 1, k + 1)],
                     [d.c1h.candle(i) for i in range(max(0, h - 20), h + 1)], b)
    return found if found is not None and found.atr > 0 and found.volume >= volume_min else None


def run_volume(d: Data, start: int, end: int, fees: FeeConfig, volume_min: float = VOLUME_MIN) -> RunResult:
    s, broker = BotSettings(), SimBroker(fees, START_EQUITY)
    res = RunResult("VOLUME", {"volume_min": volume_min}, start, end, broker.closed)
    c5, seen = d.c5m, {}
    i0, i1 = bisect.bisect_left(c5.time, start), bisect.bisect_left(c5.time, end)
    f_ts = [t for t, _ in d.funding]
    f_i = bisect.bisect_right(f_ts, start)
    for i in range(i0, i1):
        b, t = c5.time[i] + STEP, broker.active
        if t is not None:
            if _may_touch(t, c5.high[i], c5.low[i], b):
                for ts, price in tick_path(c5.candle(i)):
                    if broker.on_tick(price, ts) is not None:
                        break
        while f_i < len(f_ts) and f_ts[f_i] <= b:
            if broker.active is not None and broker.active.filled_ts <= f_ts[f_i]:
                broker.apply_funding(d.funding[f_i][1], c5.close[i])
            f_i += 1
        if (t := broker.active) is not None:
            broker.set_sl(trail_sl(t.side, t.sl_current, t.trail_best, t.risk_dist, SPIKE_TRAIL_R))
        if b % 900 or i + 1 >= i1:
            continue
        found = signal(d, b, volume_min)
        if found is None or b - seen.get(found.followed_side, 0) < SPIKE_EVERY_S:
            continue
        seen[found.followed_side] = b  # terpakai walau posisi masih terbuka, seperti bot live
        if broker.active is not None:
            continue
        res.signals += 1
        price = c5.open[i + 1]
        g = check_spike_entry(found.followed_side, price, found.atr, broker.equity, s, MMR, LIQ_BUFFER_PCT)
        if not g.ok:
            res.rejections[g.reason] = res.rejections.get(g.reason, 0) + 1
            continue
        t = broker.open_market(g.order, price, b, SPIKE_HOLD_H, "VOLUME")
        t.tp, t.trail_active, t.trail_best = None, True, price
        t.risk_dist = abs(price - t.sl_initial)
    if broker.active is not None:
        j = max(i0, i1 - 1)
        broker.close_now(c5.close[j], c5.time[j] + STEP)
    return res


def passed(sim: dict[str, dict]) -> bool:
    """Lolos: R per trade di atas 0 di IS dan OOS dengan biaya simulasi."""
    return all(sim[k]["avg_r"] is not None and sim[k]["avg_r"] > 0 for k in ("IS", "OOS"))


def evaluate(out: Path) -> dict:
    d = load_data()
    periods = {"IS": (IS_START, IS_END), "OOS": (IS_END, d.c5m.time[-1] + STEP)}
    res = {name: {k: summarize(run_volume(d, lo, hi, fees).trades, lo, hi) for k, (lo, hi) in periods.items()}
           for name, fees in (("simulasi", FEES), ("API MEXC", API_FEES))}
    res["passed"] = passed(res["simulasi"])
    (out / "summary.json").write_text(json.dumps(res, indent=2, default=str))
    return res
