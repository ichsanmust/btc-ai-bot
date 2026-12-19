"""Ringkasan hasil backtest (dalam R) dan kriteria lolos spec §6."""
from __future__ import annotations

from datetime import datetime, timezone

from bot.backtest.sim import SimTrade

WEEK = 604800
MONTH = 30.4375 * 86400
PF_MIN = 1.2
OOS_MIN_TRADES = 100
OOS_MAX_DD_R = 15.0
MIN_POSITIVE_YEARS = 4


def summarize(trades: list[SimTrade], start: int | None = None, end: int | None = None) -> dict:
    """Statistik trade tertutup. `start`/`end` (opsional) = rentang uji untuk trade per minggu/bulan."""
    trades = sorted((t for t in trades if t.r is not None), key=lambda t: t.closed_ts)
    n = len(trades)
    if n == 0:
        return {"n": 0, "win_rate": 0.0, "pf": 0.0, "avg_r": 0.0, "total_r": 0.0, "max_dd_r": 0.0,
                "avg_hold_h": 0.0, "trades_per_week": 0.0, "trades_per_month": 0.0, "cost_r": 0.0, "by_year": {}}
    rs = [t.r for t in trades]
    gain = sum(r for r in rs if r > 0)
    loss = -sum(r for r in rs if r < 0)
    eq = peak = dd = 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    by_year: dict[int, float] = {}
    for t in trades:
        y = datetime.fromtimestamp(t.closed_ts, timezone.utc).year
        by_year[y] = by_year.get(y, 0.0) + t.r
    lo = start if start is not None else trades[0].filled_ts
    hi = end if end is not None else trades[-1].closed_ts
    span = max(hi - lo, 1)
    return {
        "n": n,
        "win_rate": 100.0 * sum(1 for r in rs if r > 0) / n,
        "pf": gain / loss if loss > 0 else float("inf"),
        "avg_r": sum(rs) / n,
        "total_r": sum(rs),
        "max_dd_r": dd,
        "avg_hold_h": sum(t.closed_ts - t.filled_ts for t in trades) / n / 3600,
        "trades_per_week": n / span * WEEK,
        "trades_per_month": n / span * MONTH,
        "cost_r": sum((t.fees + t.funding) / t.risk_usdt for t in trades) / n,
        "by_year": by_year,
    }


def passes(is_: dict, oos: dict, t1_oos: dict) -> tuple[bool, list[str]]:
    """(lolos, daftar kriteria yang gagal) sesuai spec §6."""
    why = []
    if not is_["pf"] > PF_MIN:
        why.append(f"PF IS {is_['pf']:.2f} tidak > {PF_MIN}")
    if not oos["pf"] > PF_MIN:
        why.append(f"PF OOS {oos['pf']:.2f} tidak > {PF_MIN}")
    if oos["n"] < OOS_MIN_TRADES:
        why.append(f"trade OOS {oos['n']} < {OOS_MIN_TRADES}")
    if oos["max_dd_r"] > OOS_MAX_DD_R:
        why.append(f"drawdown OOS {oos['max_dd_r']:.1f}R > {OOS_MAX_DD_R:.0f}R")
    if not oos["avg_r"] > t1_oos["avg_r"]:
        why.append(f"R per trade OOS {oos['avg_r']:+.3f} tidak lebih baik dari T1 {t1_oos['avg_r']:+.3f}")
    years = {**is_["by_year"], **oos["by_year"]}
    pos = sum(1 for v in years.values() if v > 0)
    if pos < MIN_POSITIVE_YEARS:
        why.append(f"hanya {pos} tahun positif (perlu {MIN_POSITIVE_YEARS})")
    return not why, why
