"""TREN-1D: gabungan breakout harian 20/50/100 hari, posisi berubah ukuran bertahap, tanpa AI (spec 2026-12-28).
Keputusan di close harian (00:00 UTC), eksekusi di open candle berikutnya. Aturan dikunci: tidak ada pencarian parameter."""
from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from bot.backtest import engine
from bot.backtest.alt_archive import ALT_DIR, parse_funding, parse_klines
from bot.backtest.data import DATA_DIR, Bars, load_data
from bot.backtest.scalp import FEES_API
from bot.replay.data import _FUNDING_FILE, _read_json

DAY = 86400
SPOT_DIR = DATA_DIR.parent / "spot" / "BTCUSDT-1d"
WINDOWS = (20, 50, 100)
NEIGHBORS = ((15, 40, 80), (30, 70, 150))  # hanya pemeriksaan, tidak boleh menggantikan WINDOWS
VOL_TARGET, VOL_DAYS, YEAR = 0.25, 30, 365
REBALANCE = 0.10  # selisih bobot yang memicu penyesuaian saat sinyal tidak berubah
COST = (FEES_API.taker_pct + FEES_API.slippage_pct) / 100  # per sisi, dari nilai transaksi
FUNDING_ASSUMED = 0.0001  # per 8 jam, untuk masa sebelum ada data funding
WARMUP = 100
MODES = ("LONG", "LONG+SHORT")


def _ts(y: int, m: int = 1, d: int = 1) -> int:
    return int(datetime(y, m, d, tzinfo=timezone.utc).timestamp())


B_START, C_START, END = _ts(2020), _ts(2024), _ts(2026, 12)


def signals(b: Bars, n: int) -> list[int]:
    """Nilai sinyal N setelah close tiap candle: 1 naik, -1 turun, 0 mati. Channel tidak memuat candle itu sendiri."""
    out, s, m = [], 0, n // 2
    for i, c in enumerate(b.close):
        if i >= n:
            if (s == 1 and c < min(b.low[i - m:i])) or (s == -1 and c > max(b.high[i - m:i])):
                s = 0
            if c > max(b.high[i - n:i]):
                s = 1
            elif c < min(b.low[i - n:i]):
                s = -1
        out.append(s)
    return out


def vol_scale(b: Bars) -> list[float]:
    """min(1, 25% / volatilitas tahunan 30 return harian terakhir); 0 selama data belum cukup."""
    r = [math.log(y / x) for x, y in zip(b.close, b.close[1:])]  # r[i-1] = return candle i
    out = []
    for i in range(len(b.close)):
        if i < VOL_DAYS:
            out.append(0.0)
            continue
        w = r[i - VOL_DAYS:i]
        mean = sum(w) / VOL_DAYS
        sd = math.sqrt(sum((x - mean) ** 2 for x in w) / (VOL_DAYS - 1) * YEAR)
        out.append(min(1.0, VOL_TARGET / sd) if sd > 0 else 1.0)
    return out


def plan(b: Bars, windows: tuple[int, ...] = WINDOWS, mode: str = "LONG") -> list[tuple[tuple[int, ...], float]]:
    """(nilai sinyal, bobot sasaran) setelah close tiap candle. Mode CONTROL: semua sinyal selalu naik."""
    scale = vol_scale(b)
    if mode == "CONTROL":
        rows = [(1,) * len(windows)] * len(scale)
    else:
        rows = list(zip(*(signals(b, n) for n in windows)))
        if mode == "LONG":
            rows = [tuple(max(0, s) for s in row) for row in rows]
    return [(row, sum(row) / len(row) * k) for row, k in zip(rows, scale)]


@dataclass
class Result:
    days: list[int] = field(default_factory=list)
    equity: list[float] = field(default_factory=list)  # di close tiap hari, mulai dari saldo 1
    returns: list[float] = field(default_factory=list)
    weights: list[float] = field(default_factory=list)
    changes: int = 0
    fees: float = 0.0
    funding: float = 0.0
    side_pnl: dict[str, float] = field(default_factory=lambda: {"LONG": 0.0, "SHORT": 0.0})  # bersih, dari saldo awal 1
    side_cost: dict[str, float] = field(default_factory=lambda: {"LONG": 0.0, "SHORT": 0.0})  # fee + funding
    ruined: bool = False


def simulate(b: Bars, funding: dict[int, float], targets: list[tuple[tuple[int, ...], float]],
             start: int, end: int, cost: float = COST) -> Result:
    """Mulai tanpa posisi di open hari `start`; posisi tersisa ditutup di close hari terakhir sebelum `end`.
    `funding`: jumlah rate per waktu settle; settle tepat 00:00 dibayar posisi sebelum penyesuaian hari itu."""
    res, cash, qty, last_sig = Result(), 1.0, 0.0, None
    idx = [i for i, t in enumerate(b.time) if start <= t < end]

    def book(amount: float, q: float) -> None:
        nonlocal cash
        cash += amount
        res.side_pnl["LONG" if q > 0 else "SHORT"] += amount

    def trade(new: float, price: float) -> None:
        nonlocal qty
        for old, tgt in (((qty, 0.0), (0.0, new)) if qty * new < 0 else ((qty, new),)):  # balik arah = dua transaksi
            fee = abs(tgt - old) * price * cost
            if fee:
                book(-fee, old or tgt)
                res.fees += fee
                res.side_cost["LONG" if (old or tgt) > 0 else "SHORT"] += fee
        qty = new

    def settle(ts: int, price: float) -> None:
        rate = funding.get(ts, FUNDING_ASSUMED if ts < B_START else 0.0)
        if qty and rate:
            book(-qty * price * rate, qty)
            res.funding += qty * price * rate
            res.side_cost["LONG" if qty > 0 else "SHORT"] += qty * price * rate

    prev_eq = 1.0
    for n, i in enumerate(idx):
        o, c, t = b.open[i], b.close[i], b.time[i]
        if qty:
            book(qty * (o - b.close[i - 1]), qty)
        settle(t, o)
        sig, target = targets[i - 1]
        now_w = qty * o / cash
        if sig != last_sig or abs(target - now_w) > REBALANCE:
            new = target * cash / o
            if new != qty:
                trade(new, o)
                res.changes += 1
            last_sig = sig
        if qty < 0 and cash + qty * (b.high[i] - o) <= 0:
            res.ruined = True
        res.weights.append(qty * o / cash)
        settle(t + DAY // 3, o)
        settle(t + 2 * DAY // 3, o)
        if qty:
            book(qty * (c - o), qty)
        if n == len(idx) - 1 and qty:
            trade(0.0, c)
        res.days.append(t)
        res.equity.append(cash)
        res.returns.append(cash / prev_eq - 1)
        prev_eq = cash
    return res


def buy_hold(b: Bars, start: int, end: int) -> Result:
    """BTC spot dibeli sekali dengan seluruh saldo: tanpa penyesuaian dan tanpa funding."""
    idx = [i for i, t in enumerate(b.time) if start <= t < end]
    qty = 1 / (b.open[idx[0]] * (1 + COST))
    res, prev = Result(changes=1), 1.0
    for i in idx:
        eq = qty * b.close[i] * (1 - COST if i == idx[-1] else 1)
        res.days.append(b.time[i])
        res.equity.append(eq)
        res.returns.append(eq / prev - 1)
        res.weights.append(1.0)
        prev = eq
    return res


def _sharpe(r: list[float], per_year: float) -> float:
    if len(r) < 2:
        return 0.0
    m = sum(r) / len(r)
    sd = math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1))
    return m / sd * math.sqrt(per_year) if sd > 0 else 0.0


def grouped(r: Result, fmt: str) -> dict[str, float]:
    """Return per tahun (%Y) atau per bulan (%Y-%m)."""
    g: dict[str, float] = defaultdict(lambda: 1.0)
    for t, x in zip(r.days, r.returns):
        g[datetime.fromtimestamp(t, timezone.utc).strftime(fmt)] *= 1 + x
    return {k: v - 1 for k, v in g.items()}


def stats(r: Result) -> dict:
    peak, dd = 1.0, 0.0
    for e in r.equity:
        peak = max(peak, e)
        dd = max(dd, 1 - e / peak)
    n = len(r.equity)
    return {"days": n, "total_pct": (r.equity[-1] - 1) * 100,
            "cagr_pct": (max(r.equity[-1], 0.0) ** (YEAR / n) - 1) * 100, "sharpe": _sharpe(r.returns, YEAR),
            "max_dd_pct": dd * 100, "avg_weight": sum(r.weights) / n, "avg_abs_weight": sum(map(abs, r.weights)) / n,
            "changes": r.changes, "fees_pct": r.fees * 100, "funding_pct": r.funding * 100,
            "long_pnl_pct": r.side_pnl["LONG"] * 100, "short_pnl_pct": r.side_pnl["SHORT"] * 100, "long_cost_pct": r.side_cost["LONG"] * 100,
            "short_cost_pct": r.side_cost["SHORT"] * 100, "ruined": r.ruined}


def verdict(per: dict[str, dict], control: dict[str, dict], neighbors: dict[str, float],
            years: dict[str, float]) -> list[str]:
    """Syarat yang gagal (spec §5); kosong berarti lolos."""
    why = [f"{k}: hasil bersih {s['total_pct']:+.1f}%" for k, s in per.items() if s["total_pct"] <= 0]
    why += [f"{k}: Sharpe {per[k]['sharpe']:.2f} di bawah 0,7" for k in ("B", "C") if per[k]["sharpe"] < 0.7]
    why += [f"{k}: Sharpe {s['sharpe']:.2f} tidak di atas kontrol {control[k]['sharpe']:.2f}"
            for k, s in per.items() if s["sharpe"] <= control[k]["sharpe"]]
    why += [f"{k}: penurunan terbesar {s['max_dd_pct']:.1f}%" for k, s in per.items()
            if s["max_dd_pct"] > 25 or s["ruined"]]
    why += [f"N {k}: Sharpe {v:.2f} di bawah 0,5" for k, v in neighbors.items() if v < 0.5]
    why += [f"{y}: rugi {-v * 100:.1f}%" for y, v in years.items() if v < -0.15]
    return why


def load_daily() -> tuple[Bars, dict[int, float]]:
    """Spot Agu 2017-Des 2019, futures 2020-Nov 2025 (data/binance), futures Des 2025-Nov 2026 (data/alt)."""
    alt = ALT_DIR / "data/futures/um/monthly"
    rows: dict[int, tuple] = {}

    def add(b: Bars, lo: int, hi: int) -> None:
        for r in zip(b.time, b.open, b.high, b.low, b.close, b.volume):
            if lo <= r[0] < hi:
                rows[r[0]] = r

    for f in sorted(SPOT_DIR.glob("*.zip")):
        add(parse_klines(f.read_bytes(), DAY), 0, B_START)
    split = _ts(2025, 12)
    add(Bars.from_rows(_read_json(DATA_DIR / "BTC_USDT_Day1.json.gz"), DAY), B_START, split)
    for f in sorted((alt / "klines/BTCUSDT/1d").glob("*.zip")):
        add(parse_klines(f.read_bytes(), DAY), split, END)
    ts = sorted(rows)
    if not ts or ts[-1] != END - DAY or any(y - x != DAY for x, y in zip(ts, ts[1:])):
        raise SystemExit("data harian BTC tidak lengkap atau berlubang")
    fund = {round(int(t) / 3600) * 3600: float(r) for t, r in _read_json(DATA_DIR / _FUNDING_FILE)}
    for f in sorted((alt / "fundingRate/BTCUSDT").glob("*.zip")):
        for t, r in parse_funding(f.read_bytes()):
            fund.setdefault(round(t / 3600) * 3600, r)
    missing = [t for t in range(B_START, END, DAY // 3) if t not in fund]
    if len(missing) > 10:
        raise SystemExit(f"{len(missing)} data funding hilang")
    return Bars(*(list(c) for c in zip(*(rows[t] for t in ts))), DAY), fund


def _corr(x: list[float], y: list[float]) -> float:
    mx, my = sum(x) / len(x), sum(y) / len(y)
    sxy = sum((a - mx) * (c - my) for a, c in zip(x, y))
    return sxy / math.sqrt(sum((a - mx) ** 2 for a in x) * sum((c - my) ** 2 for c in y))


def t1_long_monthly() -> dict[str, float]:
    """R trade T1-LONG per bulan tutup x risiko 1%, fee API, 2020-Nov 2025 (rentang candle 5m di data/binance)."""
    old, engine.FEES = engine.FEES, FEES_API
    try:
        trades = engine.run(load_data(), "T1-LONG", None, B_START, _ts(2025, 12)).trades
    finally:
        engine.FEES = old
    out = {f"{y}-{m:02d}": 0.0 for y in range(2020, 2026) for m in range(1, 13) if (y, m) != (2025, 12)}
    for t in trades:
        out[datetime.fromtimestamp(t.closed_ts - 1, timezone.utc).strftime("%Y-%m")] += t.r * 0.01
    return out


def evaluate(out: Path) -> dict:
    b, fund = load_daily()
    a_start = b.time[WARMUP]
    periods = {"A": (a_start, B_START), "B": (B_START, C_START), "C": (C_START, END)}
    full = (a_start, END)

    def per(mode: str) -> dict[str, dict]:
        tg = plan(b, mode=mode)
        return {k: stats(simulate(b, fund, tg, *p)) for k, p in periods.items()}

    control, t1 = per("CONTROL"), t1_long_monthly()
    res = {"control": {**control, "all": stats(simulate(b, fund, plan(b, mode="CONTROL"), *full))},
           "buy_hold": {k: stats(buy_hold(b, *p)) for k, p in {**periods, "all": full}.items()},
           "t1_long_sharpe_monthly": _sharpe(list(t1.values()), 12), "variants": {}}
    for mode in MODES:
        s, whole = per(mode), simulate(b, fund, plan(b, mode=mode), *full)
        years, months = grouped(whole, "%Y"), grouped(whole, "%Y-%m")
        near = {"/".join(map(str, w)): stats(simulate(b, fund, plan(b, w, mode), *full))["sharpe"] for w in NEIGHBORS}
        mine = [months[k] for k in t1]
        why = verdict(s, control, near, years)
        res["variants"][mode] = {**s, "all": stats(whole), "years": years, "neighbors": near, "passed": not why,
                                 "why": why, "sharpe_monthly": _sharpe(mine, 12),
                                 "corr_t1_long": _corr(mine, list(t1.values()))}
    v = res["variants"]
    ok = [m for m in MODES if v[m]["passed"]]
    if len(ok) == 2:  # spec §5: LONG+SHORT hanya bila lebih baik di Uji A dan di seluruh periode
        better = all(v["LONG+SHORT"][k]["sharpe"] > v["LONG"][k]["sharpe"] for k in ("A", "all"))
        ok = ["LONG+SHORT" if better else "LONG"]
    res["picked"] = ok[0] if ok else None
    (out / "trend_daily.json").write_text(json.dumps(res, indent=1))
    return res
