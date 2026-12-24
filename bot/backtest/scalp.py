"""Scalp tanpa AI: SWEEP (level ditembus lalu balik) dan PULLBACK (ke EMA20 15m searah tren).
Spec 2026-12-24-backtest-scalp. Sinyal di candle 15m tutup, eksekusi limit di candle 5m sesudahnya dengan anggapan
terburuk di dalam candle. R dihitung langsung (risiko 1R = jarak SL), jadi tidak bergantung ukuran posisi."""
from __future__ import annotations

import bisect
import itertools
import json
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from bot.backtest import engine
from bot.backtest.data import DATA_DIR, IS_END, IS_START, Data, _candles, load_data
from bot.backtest.metrics import passes, summarize
from bot.backtest.sim import SimTrade
from bot.backtest.sweep import pick
from bot.broker import FeeConfig
from bot.market.indicators import atr_simple, ema

H, DAY, M15, M5 = 3600, 86400, 900, 300
OOS_END = int(datetime(2025, 12, 1, tzinfo=timezone.utc).timestamp())
FEES_API = FeeConfig(taker_pct=0.08, maker_pct=0.06, slippage_pct=0.02)
THROUGH = 0.0001     # limit terisi hanya bila harga melewatinya sejauh ini
EXPIRY = H           # umur order entry
MAX_HOLD = 4 * H
MAX_SL_PCT = 1.0
SL_BUFFER_ATR = 0.1
SWEEP_LOOKBACK = 4   # candle 15m untuk ekstrem sweep
RISK = 10.0
MIN_TRADES_IS = 200


@dataclass(frozen=True)
class ScalpParams:
    strategy: str            # SWEEP | PULLBACK
    entry: str = "close"     # level | close
    min_sl: float = 0.6      # persen
    tp_r: float = 1.0
    trend: bool = False      # SWEEP: hanya searah tren 4h
    swing: int = 4           # PULLBACK: candle untuk ekstrem SL


_COMMON = {"entry": ["level", "close"], "min_sl": [0.4, 0.6, 0.8], "tp_r": [0.7, 1.0, 1.5]}
GRIDS = {"SWEEP": {**_COMMON, "trend": [False, True]}, "PULLBACK": {**_COMMON, "swing": [4, 12]}}


@dataclass(frozen=True)
class Signal:
    ts: int          # waktu candle 15m tutup
    side: str
    level: float     # level yang disapu / EMA20 15m
    close: float
    k: int           # indeks candle 15m
    trend_4h: int    # 1 naik, -1 turun, 0 datar


class Market:
    """Data ditambah indikator 15m dan high/low sesi; dihitung sekali untuk semua kombinasi."""

    def __init__(self, d: Data):
        self.d = d
        b = d.c15m
        self.ema20 = ema(b.close, 20)
        self.atr = atr_simple(_candles(b), 14)
        self.sessions: dict[int, dict[str, list[float]]] = {}
        for t, hi, lo in zip(b.time, b.high, b.low):
            h = t % DAY // H
            if h < 16:
                s = self.sessions.setdefault(t - t % DAY, {})
                r = s.setdefault("asia" if h < 8 else "london", [hi, lo])
                r[0], r[1] = max(r[0], hi), min(r[1], lo)
        self.f_ts = [t for t, _ in d.funding]

    def trend_4h(self, ts: int, price: float) -> int:
        k = self.d.c4h.last_closed(ts)
        return _trend(price, self.d.ind.ema20_4h, self.d.ind.ema50_4h, k)

    def levels(self, t: int) -> list[tuple[str, float, float]]:
        """(nama, high, low) yang sudah final sebelum candle 15m yang mulai di `t`."""
        day = t - t % DAY
        out = []
        k = self.d.c1d.last_closed(day)
        if k >= 0 and self.d.c1d.time[k] == day - DAY:
            out.append(("prev_day", self.d.c1d.high[k], self.d.c1d.low[k]))
        s = self.sessions.get(day, {})
        for name, end in (("asia", 8 * H), ("london", 16 * H)):
            if t - day >= end and name in s:
                out.append((name, *s[name]))
        return out


def _trend(price: float, fast: list, slow: list, k: int) -> int:
    if k < 0 or fast[k] is None or slow[k] is None:
        return 0
    return 1 if price > fast[k] > slow[k] else -1 if price < fast[k] < slow[k] else 0


def sweep_signals(m: Market, start: int, end: int) -> list[Signal]:
    b, out, used, day = m.d.c15m, [], set(), None
    for k in range(bisect.bisect_left(b.time, start), bisect.bisect_left(b.time, end)):
        t, c = b.time[k], b.close[k]
        if t - t % DAY != day:
            day, used = t - t % DAY, set()
        for name, hi, lo in m.levels(t):
            for side, level, hit in (("SHORT", hi, b.high[k] > hi > c), ("LONG", lo, b.low[k] < lo < c)):
                if hit and (name, side) not in used:
                    used.add((name, side))
                    out.append(Signal(t + M15, side, level, c, k, m.trend_4h(t + M15, c)))
    return out


def pullback_signals(m: Market, start: int, end: int) -> list[Signal]:
    b, ind, out = m.d.c15m, m.d.ind, []
    for k in range(bisect.bisect_left(b.time, start), bisect.bisect_left(b.time, end)):
        e, c, o = m.ema20[k], b.close[k], b.open[k]
        if e is None or not ((b.low[k] <= e < c and c > o) or (b.high[k] >= e > c and c < o)):
            continue
        d = 1 if c > o else -1
        ts = b.time[k] + M15
        h = m.d.c1h.last_closed(ts)
        if h < 0 or ind.ema50_1h[h] is None or d * (ind.ema20_1h[h] - ind.ema50_1h[h]) <= 0:
            continue
        if m.trend_4h(ts, c) == d:
            out.append(Signal(ts, "LONG" if d == 1 else "SHORT", e, c, k, d))
    return out


SIGNALS = {"SWEEP": sweep_signals, "PULLBACK": pullback_signals}


def order_prices(m: Market, s: Signal, p: ScalpParams) -> tuple[float, float, float] | None:
    """(limit, SL, TP), atau None bila jarak SL terlalu lebar atau ATR belum ada."""
    b, atr = m.d.c15m, m.atr[s.k]
    if atr is None:
        return None
    d = 1 if s.side == "LONG" else -1
    n = SWEEP_LOOKBACK if p.strategy == "SWEEP" else p.swing
    lo = max(0, s.k - n + 1)
    ext = min(b.low[lo:s.k + 1]) if d == 1 else max(b.high[lo:s.k + 1])
    limit = s.level if p.entry == "level" else s.close
    dist = max(d * (limit - (ext - d * SL_BUFFER_ATR * atr)), limit * p.min_sl / 100)
    if dist > limit * MAX_SL_PCT / 100:
        return None
    return limit, limit - d * dist, limit + d * p.tp_r * dist


def execute(m: Market, s: Signal, prices: tuple[float, float, float], fees: FeeConfig = FEES_API,
            stop: int | None = None) -> tuple[SimTrade | None, int]:
    """(trade atau None bila tidak terisi, waktu slot bebas lagi). Per candle 5m, SL menang atas TP."""
    limit, sl, tp = prices
    c5, d = m.d.c5m, 1 if s.side == "LONG" else -1
    stop = c5.time[-1] + M5 if stop is None else stop
    i = bisect.bisect_left(c5.time, s.ts)
    t = None
    while i < len(c5.time) and c5.time[i] < stop:
        t0, b = c5.time[i], c5.time[i] + M5
        best, worst = (c5.high[i], c5.low[i]) if d == 1 else (c5.low[i], c5.high[i])
        new = False
        if t is None:
            if t0 >= s.ts + EXPIRY:
                return None, s.ts + EXPIRY
            if d * (limit - worst) < limit * THROUGH:
                if d * (best - tp) >= 0:
                    return None, b
                i += 1
                continue
            qty = RISK / abs(limit - sl)
            t = SimTrade("SCALP", s.side, limit, sl, sl, tp, qty, RISK, 0.0, t0, t0 + MAX_HOLD)
            t.fees, new = qty * limit * fees.maker_pct / 100, True
        if d * (worst - sl) <= 0:
            ref = sl if new or d * (c5.open[i] - sl) > 0 else c5.open[i]  # gap: keluar di harga open
            return _close(t, ref * (1 - d * fees.slippage_pct / 100), fees.taker_pct, "SL", b), b
        if not new and d * (best - tp) >= tp * THROUGH:
            return _close(t, tp, fees.maker_pct, "TP", b), b
        j = bisect.bisect_right(m.f_ts, t0)
        if j < len(m.f_ts) and m.f_ts[j] <= b:  # settlement di (t0, b]
            t.funding += d * m.d.funding[j][1] * t.qty * c5.close[i]
        if b >= t.deadline_ts:
            return _close(t, c5.close[i] * (1 - d * fees.slippage_pct / 100), fees.taker_pct, "TIME", b), b
        i += 1
    if t is None:
        return None, stop
    c = c5.close[i - 1]
    return _close(t, c * (1 - d * fees.slippage_pct / 100), fees.taker_pct, "END", c5.time[i - 1] + M5), stop


def _close(t: SimTrade, price: float, fee_pct: float, reason: str, ts: int) -> SimTrade:
    t.fees += t.qty * price * fee_pct / 100
    t.pnl = t.d * (price - t.fill_price) * t.qty - t.fees - t.funding
    t.r, t.closed_ts, t.exit_price, t.exit_reason = t.pnl / t.risk_usdt, ts, price, reason
    return t


def run_scalp(m: Market, p: ScalpParams, start: int, end: int, signals: list[Signal] | None = None,
              fees: FeeConfig = FEES_API) -> tuple[list[SimTrade], Counter]:
    trades, skipped, free = [], Counter(), 0
    for s in SIGNALS[p.strategy](m, start, end) if signals is None else signals:
        if p.strategy == "SWEEP" and p.trend and s.trend_4h != (1 if s.side == "LONG" else -1):
            skipped["trend"] += 1
        elif s.ts < free:
            skipped["busy"] += 1
        elif (prices := order_prices(m, s, p)) is None:
            skipped["sl_too_far"] += 1
        else:
            t, free = execute(m, s, prices, fees, end)
            if t is None:
                skipped["unfilled"] += 1
            else:
                t.strategy = p.strategy
                trades.append(t)
    return trades, skipped


def scan(m: Market, strategy: str, start: int = IS_START, end: int = IS_END) -> list[dict]:
    if start < IS_START or end > IS_END:
        raise ValueError("sweep hanya boleh di data IS (2020-2023)")
    grid, signals = GRIDS[strategy], SIGNALS[strategy](m, start, end)
    rows = []
    for combo in itertools.product(*grid.values()):
        p = replace(ScalpParams(strategy), **dict(zip(grid, combo)))
        rows.append({**asdict(p), **summarize(run_scalp(m, p, start, end, signals)[0], start, end)})
    return rows


def t1_api_fees(d: Data, start: int, end: int) -> dict:
    """Pembanding T1 dengan fee API yang sama."""
    old = engine.FEES
    engine.FEES = FEES_API
    try:
        return summarize(engine.run(d, "T1", None, start, end).trades, start, end)
    finally:
        engine.FEES = old


def evaluate(out: Path, data_dir: Path = DATA_DIR) -> dict:
    """Sweep IS, pilih satu kombinasi per strategi, lalu OOS sekali. Hasil ditulis ke `out`/scalp.json."""
    m = Market(load_data(data_dir))
    t1 = t1_api_fees(m.d, IS_END, OOS_END)
    res = {"t1_oos": t1, "strategies": {}}
    for name, grid in GRIDS.items():
        rows = scan(m, name)
        best = pick(rows, grid, MIN_TRADES_IS)
        p = ScalpParams(**{k: best[k] for k in ScalpParams.__dataclass_fields__})
        periods = {}
        for label, lo, hi in (("IS", IS_START, IS_END), ("OOS", IS_END, OOS_END)):
            trades, skipped = run_scalp(m, p, lo, hi)
            free, _ = run_scalp(m, p, lo, hi, fees=FeeConfig(0.0, 0.0, 0.0))
            periods[label] = {**summarize(trades, lo, hi), "exits": dict(Counter(t.exit_reason for t in trades)),
                              "skipped": dict(skipped), "avg_r_no_cost": summarize(free, lo, hi)["avg_r"]}
        ok, why = passes(periods["IS"], periods["OOS"], t1)
        res["strategies"][name] = {"picked": asdict(p), "score": best["score"], **periods, "passed": ok, "why": why,
                                   "grid": rows}
    out.mkdir(parents=True, exist_ok=True)
    (out / "scalp.json").write_text(json.dumps(res, indent=1))
    return res
