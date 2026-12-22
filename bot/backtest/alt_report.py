"""Laporan backtest alt coin (spec 2026-12-22 §6): statistik per periode, lima kriteria lolos, summary.json,
trades.csv, dan ringkasan.md."""
from __future__ import annotations

import csv
import json
import math
import re
import statistics
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from bot.backtest.alt_engine import AltResult, AltTrade
from bot.backtest.metrics import summarize

MAIN = "ALT-SCAN"
NO_EQUITY = "ALT-ALL"  # tiap koin berdiri sendiri, ekuitas portofolio tidak berarti
MIN_PF = 1.2
MIN_TRADES = 100
MIN_AVG_R = 0.142
EPS = 1e-9
TRADE_COLS = ["side", "filled_ts", "closed_ts", "fill_price", "sl_initial", "tp", "exit_price", "exit_reason",
              "risk_usdt", "fees", "funding", "r"]
MULTIPLIER = re.compile(r"^(1000000|100000|10000|1000|1M)(?=.)")


def _closed(trades: list[AltTrade]) -> list[AltTrade]:
    return [a for a in trades if a.trade.r is not None]


def _utc(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, timezone.utc)


def _closed_at(a: AltTrade) -> datetime:
    """Waktu tutup untuk pengelompokan bulan/tahun: tepat tengah malam milik hari sebelumnya."""
    return _utc(a.trade.closed_ts - 1)


def _stats(trades: list[AltTrade], start: int | None = None, end: int | None = None) -> dict:
    by_year = {y: total for y, (_, total) in sorted(_group(trades, lambda a: _closed_at(a).year).items())}
    return {**summarize([a.trade for a in trades], start, end), "by_year": by_year}


def _group(trades: list[AltTrade], key) -> dict:
    """{kunci: (jumlah trade, total R)}."""
    out: dict = {}
    for a in _closed(trades):
        n, total = out.get(key(a), (0, 0.0))
        out[key(a)] = (n + 1, total + a.trade.r)
    return out


def monthly_t_stat(trades: list[AltTrade]) -> float:
    """Rata-rata R per bulan tutup / (stdev sampel / akar n bulan). Bulan tanpa trade di antaranya = 0R."""
    def month(a: AltTrade) -> int:
        d = _closed_at(a)
        return d.year * 12 + d.month - 1

    by_month = _group(trades, month)
    if not by_month:
        return 0.0
    rs = [by_month.get(m, (0, 0.0))[1] for m in range(min(by_month), max(by_month) + 1)]
    if len(rs) < 2 or (sd := statistics.stdev(rs)) < EPS:
        return 0.0
    return statistics.mean(rs) / (sd / math.sqrt(len(rs)))


def _without_best(trades: list[AltTrade], key) -> tuple[object, float]:
    """(kelompok dengan total R terbesar, total R tanpa kelompok itu)."""
    groups = _group(trades, key)
    if not groups:
        return None, 0.0
    best = max(groups, key=lambda k: groups[k][1])
    return best, sum(total for k, (_, total) in groups.items() if k != best)


def verdict(is_: list[AltTrade], oos: list[AltTrade]) -> tuple[bool, list[tuple[str, bool, str]]]:
    """(lolos, lima kriteria spec §6 berurutan sebagai (nama, lolos, angka))."""
    s = _stats(oos)
    coin, rest_coin = _without_best(oos, lambda a: a.symbol)
    year, rest_year = _without_best(is_ + oos, lambda a: _closed_at(a).year)
    rows = [
        (f"PF OOS >= {MIN_PF}", s["pf"] >= MIN_PF - EPS, f"PF {s['pf']:.3f}"),
        (f"Trade OOS >= {MIN_TRADES}", s["n"] >= MIN_TRADES, f"{s['n']} trade"),
        (f"Rata-rata R OOS >= {MIN_AVG_R}", s["n"] > 0 and s["avg_r"] >= MIN_AVG_R - EPS,
         f"{s['avg_r']:+.4f}R"),
        ("Total R OOS > 0 tanpa koin terbaik", rest_coin > EPS, f"{rest_coin:+.2f}R tanpa {coin or '-'}"),
        ("Total R IS+OOS > 0 tanpa tahun terbaik", rest_year > EPS, f"{rest_year:+.2f}R tanpa {year or '-'}"),
    ]
    return all(passed for _, passed, _ in rows), rows


def on_mexc(symbol: str, mexc: set[str]) -> bool:
    """Apakah simbol Binance (mis. 1000PEPEUSDT) ada di daftar kontrak MEXC (PEPE_USDT)."""
    base = symbol.removesuffix("USDT")
    return f"{base}_USDT" in mexc or f"{MULTIPLIER.sub('', base)}_USDT" in mexc


def _finite(value):
    """Ganti inf/nan dengan None agar JSON-nya baku."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(v) for v in value]
    return value


def _entry(variant: str, r: AltResult) -> dict:
    return {"start": r.start, "end": r.end, **_stats(r.trades, r.start, r.end),
            "monthly_t": monthly_t_stat(r.trades),
            "end_equity": None if variant == NO_EQUITY else r.end_equity,
            "exit_reasons": dict(Counter(a.trade.exit_reason for a in _closed(r.trades))),
            "rejections": r.rejections}


def _table(head: list[str], rows: list[list]) -> list[str]:
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return out + ["| " + " | ".join(str(c) for c in row) + " |" for row in rows] + [""]


def _counts(counts: dict) -> str:
    return ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "-"


def _markdown(results: dict, data: dict, main: list[AltTrade], mexc: set[str], missing: list) -> str:
    out = ["# Ringkasan backtest alt coin (T1-LONG multi-koin)", ""]
    head = ["Varian", "Trade", "Trade/bln", "Win %", "PF", "Rata R", "Total R", "Max DD R", "t bulanan",
            "Ekuitas akhir", "Biaya rata R"]
    for period, variants in results.items():
        r = next(iter(variants.values()))
        out += [f"## {period} ({_utc(r.start):%Y-%m-%d} s/d sebelum {_utc(r.end):%Y-%m-%d})", ""]
        rows = []
        for name in variants:
            s = data[period][name]
            rows.append([name, s["n"], f"{s['trades_per_month']:.1f}", f"{s['win_rate']:.1f}", f"{s['pf']:.2f}",
                         f"{s['avg_r']:+.3f}", f"{s['total_r']:+.1f}", f"{s['max_dd_r']:.1f}",
                         f"{s['monthly_t']:.2f}", "-" if s["end_equity"] is None else f"{s['end_equity']:.0f}",
                         f"{s['cost_r']:.3f}"])
        out += _table(head, rows)

    names = list(next(iter(results.values())))
    years = sorted({y for p in data.values() for s in p.values() for y in s["by_year"]})
    out += ["## Total R per tahun", ""]
    out += _table(["Varian", *map(str, years)], [
        [name, *(f"{sum(p[name]['by_year'].get(y, 0.0) for p in data.values()):+.1f}" for y in years)]
        for name in names])

    ranked = sorted(_group(main, lambda a: a.symbol).items(), key=lambda kv: (-kv[1][1], kv[0]))
    for title, part in (("terbaik", ranked[:10]), ("terburuk", ranked[::-1][:10])):
        out += [f"## 10 koin {title} ({MAIN}, semua periode)", ""]
        out += _table(["Koin", "Trade", "Total R"], [[c, n, f"{t:+.2f}"] for c, (n, t) in part])

    out += [f"## Kriteria lolos ({MAIN})", ""]
    passed, criteria = _verdict(results)
    out += [f"{i}. {name}: {'lolos' if ok else 'gagal'} ({detail})"
            for i, (name, ok, detail) in enumerate(criteria, 1)]
    out += ["", f"**{'Lolos' if passed else 'Tidak lolos'}**", ""]
    recent = data.get("Uji 2026", {}).get(MAIN)
    if recent and recent["total_r"] < 0:
        out += [f"Peringatan: {MAIN} rugi di Uji 2026 ({recent['total_r']:.1f} R). "
                "Akun paper alt tidak langsung diusulkan.", ""]

    out += [f"## {MAIN} hanya koin yang sekarang ada di MEXC", ""]
    if not mexc:
        out += ["Daftar MEXC kosong, bagian ini tidak bisa dinilai.", ""]
    rows = []
    for period, variants in results.items():
        r = variants[MAIN]
        s = _stats([a for a in r.trades if on_mexc(a.symbol, mexc)], r.start, r.end)
        rows.append([period, f"{s['n']} dari {data[period][MAIN]['n']}", f"{s['pf']:.2f}", f"{s['avg_r']:+.3f}",
                     f"{s['total_r']:+.1f}"])
    out += _table(["Periode", "Trade", "PF", "Rata R", "Total R"], rows)

    for title, key in (("Alasan keluar", "exit_reasons"), ("Penolakan", "rejections")):
        out += [f"## {title}", ""]
        out += _table(["Periode", "Varian", "Jumlah"], [
            [period, name, _counts(data[period][name][key])] for period in results for name in names])

    if missing:
        holes: dict[tuple[str, str], list[str]] = {}
        for symbol, month, interval in missing:
            holes.setdefault((symbol, interval), []).append(month)
        out += ["## Bulan terpilih tanpa file di arsip", ""]
        out += _table(["Koin", "Candle", "Bulan"], [[c, iv, ", ".join(m)] for (c, iv), m in holes.items()])
    return "\n".join(out)


def _verdict(results: dict) -> tuple[bool, list[tuple[str, bool, str]]]:
    return verdict(results["IS"][MAIN].trades, results["OOS"][MAIN].trades)


def write(out: Path, results: dict[str, dict[str, AltResult]], mexc: set[str], missing: list = ()) -> None:
    """Tulis summary.json, trades.csv, ringkasan.md. `results` = {periode: {varian: hasil}};
    `missing` = [(koin, "YYYY-MM", "4h"/"5m")] bulan terpilih yang tidak ada di arsip."""
    out.mkdir(parents=True, exist_ok=True)
    data = {p: {v: _entry(v, r) for v, r in variants.items()} for p, variants in results.items()}
    passed, criteria = _verdict(results)
    summary = {"verdict": {"lolos": passed, "criteria": [{"name": n, "passed": ok, "detail": d}
                                                        for n, ok, d in criteria]},
               "periods": data}
    (out / "summary.json").write_text(json.dumps(_finite(summary), indent=2, allow_nan=False))
    with open(out / "trades.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["variant", "period", "symbol", "rank", *TRADE_COLS])
        for period, variants in results.items():
            for name, r in variants.items():
                w.writerows([name, period, a.symbol, a.rank, *(getattr(a.trade, c) for c in TRADE_COLS)]
                            for a in r.trades)
    main = [a for variants in results.values() for a in variants[MAIN].trades]
    (out / "ringkasan.md").write_text(_markdown(results, data, main, mexc, missing), encoding="utf-8")
