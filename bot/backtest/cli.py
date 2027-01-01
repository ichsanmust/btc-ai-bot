"""CLI backtest: run, sweep, report, parity (spec §7); alt-data, alt-run (spec 2026-12-22); scalp (spec 2026-12-24)."""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import asdict, fields, replace
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

import httpx

from bot.backtest import alt_archive, alt_report
from bot.backtest.alt_engine import ALT_ALL, ALT_SCAN, AltConfig, AltResult, api_fees, run_alt
from bot.backtest.alt_universe import drop_delisted, month_starts, monthly_universe
from bot.backtest.data import IS_END, IS_START, load_data
from bot.backtest.engine import run
from bot.backtest.metrics import summarize
from bot.backtest.report import render, trades_from_rows
from bot.backtest.rules import R1_DEFAULT, R1NY_DEFAULT, Params
from bot.broker import FeeConfig

OUT = Path(__file__).resolve().parent.parent.parent / "data" / "backtest"
CSV_COLS = ["period", "strategy", "side", "filled_ts", "closed_ts", "fill_price", "sl_initial", "exit_price",
            "exit_reason", "risk_usdt", "fees", "funding", "r"]


def _date(s: str) -> int:
    return int(datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def load_params(strategy: str, path: str | None):
    if strategy in ("T1", "T1-LONG"):
        return None
    if strategy == "VBO":
        from bot.backtest.vbo import VBO_DEFAULT, VboParams
        if not path:
            return VBO_DEFAULT
        raw = json.loads(Path(path).read_text())
        known = {f.name for f in fields(VboParams)}
        return replace(VBO_DEFAULT, **{k: v for k, v in raw.items() if k in known})
    base = R1NY_DEFAULT if strategy == "R1-NY" else R1_DEFAULT
    if not path:
        return base
    raw = json.loads(Path(path).read_text())
    known = {f.name for f in fields(Params)}
    vals = {k: (tuple(v) if k == "ny_window" else v) for k, v in raw.items() if k in known}
    return replace(base, **vals)


def _new_dir(out: Path, name: str) -> Path:
    d = out / f"{_stamp()}-{name}"
    i = 1
    while d.exists():
        d = out / f"{_stamp()}-{name}-{i}"
        i += 1
    d.mkdir(parents=True)
    return d


def run_any(data, strategy: str, params, lo: int, hi: int):
    if strategy == "VBO":
        from bot.backtest.vbo import run_vbo
        return run_vbo(data, params, lo, hi)
    return run(data, strategy, params, lo, hi)


def cmd_run(a, p: argparse.ArgumentParser) -> Path:
    data = load_data()
    if a.from_ or a.to:
        if not (a.from_ and a.to):
            p.error("--from dan --to harus diisi bersama")
        lo, hi = _date(a.from_), _date(a.to)
        if lo >= hi:
            p.error("--from harus sebelum --to")
        periods = {"custom": (lo, hi)}
    else:
        periods = {"IS": (IS_START, IS_END), "OOS": (IS_END, data.c5m.time[-1] + 300)}
    params = load_params(a.strategy, a.params)
    out = _new_dir(Path(a.out), a.strategy)
    summary = {"strategy": a.strategy, "params": asdict(params) if params else None, "periods": {}}
    rows = []
    for name, (lo, hi) in periods.items():
        r = run_any(data, a.strategy, params, lo, hi)
        summary["periods"][name] = {"start": lo, "end": hi, "summary": summarize(r.trades, lo, hi),
                                    "rejections": r.rejections, "signals": r.signals}
        rows += [{"period": name, **{k: getattr(t, k) for k in CSV_COLS[1:]}} for t in r.trades]
    with open(out / "trades.csv", "w", newline="") as f:
        w = csv.DictWriter(f, CSV_COLS)
        w.writeheader()
        w.writerows(rows)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    (out / "report.html").write_text(render([_load(out)], f"Backtest {a.strategy}"))
    print(out)
    return out


def _load(folder: Path) -> dict:
    s = json.loads((folder / "summary.json").read_text())
    with open(folder / "trades.csv") as f:
        s["trades"] = trades_from_rows(list(csv.DictReader(f)))
    return s


def cmd_report(a, p: argparse.ArgumentParser) -> Path:
    runs = [_load(Path(x)) for x in a.folders]
    out = Path(a.out) / f"compare-{_stamp()}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(runs, "Perbandingan backtest: " + " vs ".join(r["strategy"] for r in runs)))
    print(out)
    return out


def cmd_sweep(a, p: argparse.ArgumentParser) -> Path:
    from bot.backtest.sweep import GRID_R1, GRID_R1NY, GRID_VBO, MIN_TRADES_IS, MIN_TRADES_IS_VBO, pick, sweep
    if a.strategy in ("T1", "T1-LONG"):
        p.error("sweep hanya untuk R1, R1-NY, atau VBO")
    base = load_params(a.strategy, a.params)
    grid = {"R1-NY": GRID_R1NY, "VBO": GRID_VBO}.get(a.strategy, GRID_R1)
    rows = sweep(None, a.strategy, grid, base, workers=a.workers)
    best = pick(rows, grid, MIN_TRADES_IS_VBO if a.strategy == "VBO" else MIN_TRADES_IS)
    out = _new_dir(Path(a.out), f"sweep-{a.strategy}")
    keys = [k for k in rows[0] if k != "by_year"]
    with open(out / "sweep.csv", "w", newline="") as f:
        w = csv.DictWriter(f, keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    picked = {k: best[k] for k in (f.name for f in fields(type(base)))}
    (out / "picked.json").write_text(json.dumps({**picked, "_score": best["score"], "_pf": best["pf"],
                                                 "_n": best["n"]}, indent=2, default=list))
    print(out)
    return out


def cmd_parity(a, p: argparse.ArgumentParser):
    from bot.backtest.parity import main as parity_main
    return parity_main(a)


BTC = "BTCUSDT"
MEXC_URL = "https://contract.mexc.fm/api/v1/contract/detail"
MEXC_FILE = "mexc_symbols.json"
MANIFEST = "manifest.json"  # ditulis terakhir oleh alt-data: tanda unduhan lengkap
ALT_PERIODS = {"IS": ("2020-01-01", "2024-01-01"), "OOS": ("2024-01-01", "2025-12-01"),
               "Uji 2026": ("2025-12-01", "2026-12-01")}
ALT_VARIANTS = ["ALT-SCAN", "ALT-SCAN slippage 2x", "ALT-ALL", "BTC T1-LONG"]
LIST_WORKERS = 16


def _http() -> httpx.Client:
    return httpx.Client(timeout=60)


def _alt_months() -> list[int]:
    return month_starts(_date("2020-01-01"), _date("2026-12-01"))


def _universe(store: alt_archive.AltStore) -> dict[int, list[str]]:
    folder = store.root / alt_archive.PREFIX / "klines"
    daily = {d.name: store.bars(d.name, "1d") for d in sorted(folder.iterdir()) if (d / "1d").is_dir()}
    return monthly_universe(drop_delisted(daily), _alt_months())


def _key_month(key: str) -> str:
    """"YYYY-MM" dari nama file arsip."""
    return key.removesuffix(".zip")[-7:]


def _month_label(ts: int, shift: int = 0) -> str:
    d = datetime.fromtimestamp(ts, timezone.utc)
    i = d.year * 12 + d.month - 1 + shift
    return f"{i // 12}-{i % 12 + 1:02d}"


def _list_many(http: httpx.Client, jobs: list[tuple[str, str, str | None]]) -> list[list[tuple[str, int]]]:
    with ThreadPoolExecutor(LIST_WORKERS) as pool:
        return list(pool.map(lambda j: alt_archive.list_files(http, *j), jobs))


def _holes(universe: dict[int, list[str]], need: dict[str, list[tuple[str, int]]]) -> list[list[str]]:
    """[koin, "YYYY-MM", "4h"/"5m"] yang terpilih (BTC: semua bulan) tetapi tidak ada di daftar arsip."""
    have = {iv: {key for key, _ in need[iv]} for iv in ("4h", "5m")}
    out = set()
    for month in _alt_months():
        label = _month_label(month)
        for s in {BTC, *universe.get(month, [])}:
            for iv, keys in have.items():
                if f"{alt_archive.PREFIX}/klines/{s}/{iv}/{s}-{iv}-{label}.zip" not in keys:
                    out.add((s, label, iv))
    return [list(h) for h in sorted(out)]


def cmd_alt_data(a, p: argparse.ArgumentParser) -> None:
    root = Path(a.data)
    (root / MANIFEST).unlink(missing_ok=True)  # juga untuk --list: candle 1d bisa mengubah daftar koin
    with _http() as http:
        symbols = alt_archive.list_symbols(http)
        print(f"{len(symbols)} simbol; mengambil candle 1d...")
        daily = [k for files in _list_many(http, [("klines", s, "1d") for s in symbols]) for k, _ in files]
        print(f"1d: {alt_archive.download(http, daily, root)} file baru")

        universe = _universe(alt_archive.AltStore(root))
        wanted: dict[str, set[str]] = {}  # koin -> bulan 5m: bulan terpilih dan bulan sesudahnya
        for month, selected in universe.items():
            for s in selected:
                wanted.setdefault(s, set()).update((_month_label(month), _month_label(month, 1)))
        chosen = sorted(wanted)
        coins = sorted({*chosen, BTC})
        jobs = [(kind, s, iv) for s in coins
                for kind, iv in (("klines", "4h"), ("klines", "5m"), ("fundingRate", None))]
        need: dict[str, list[tuple[str, int]]] = {"4h": [], "5m": [], "funding": []}
        for (_, s, iv), files in zip(jobs, _list_many(http, jobs)):
            if iv == "5m":
                files = [(k, n) for k, n in files
                         if (_key_month(k) >= "2020-01" if s == BTC else _key_month(k) in wanted[s])]
            need[iv or "funding"] += files

        print(f"{len(chosen)} koin pernah terpilih: {', '.join(chosen)}")
        for name, files in need.items():
            todo = [size for k, size in files if not (root / k).exists()]
            print(f"{name}: {len(todo)} file, {sum(todo) / 1e6:.1f} MB belum diunduh")
        if a.list:
            return

        missing = _holes(universe, need)
        if missing:
            print(f"{len(missing)} bulan terpilih tidak ada di arsip:")
            grouped: dict[tuple[str, str], list[str]] = {}
            for s, month, iv in missing:
                grouped.setdefault((s, iv), []).append(month)
            for (s, iv), months in grouped.items():
                print(f"  {s} {iv}: {', '.join(months)}")
        for name, files in need.items():
            print(f"{name}: {alt_archive.download(http, [k for k, _ in files], root)} file baru")
        resp = http.get(MEXC_URL)
        resp.raise_for_status()
        mexc = sorted(c["symbol"] for c in resp.json()["data"]
                      if c.get("state") == 0 and c["symbol"].endswith("_USDT"))
        (root / MEXC_FILE).write_text(json.dumps(mexc))
        print(f"MEXC: {len(mexc)} kontrak")
        keys = sorted({*daily, *(k for files in need.values() for k, _ in files)})
        part = root / f"{MANIFEST}.part"
        part.write_text(json.dumps({"universe": universe, "keys": keys, "missing": missing}))
        part.replace(root / MANIFEST)
        print(f"unduhan lengkap -> {root / MANIFEST}")


def _alt_config(variant: str) -> AltConfig:
    """Dibuat di proses pekerja: AltConfig memuat fungsi fee."""
    if variant == "ALT-SCAN":
        return ALT_SCAN
    if variant == "ALT-SCAN slippage 2x":
        return replace(ALT_SCAN, name=variant, fees=partial(api_fees, slip_mult=2.0))
    if variant == "ALT-ALL":
        return ALT_ALL
    fees = FeeConfig(0.08, 0.06, 0.02)
    return AltConfig("BTC T1-LONG", False, None, 1, 1.0, lambda rank: fees, 0.004)


def _alt_job(job: tuple[str, str, str, dict[int, list[str]], int, int]) -> AltResult:
    root, _, variant, universe, lo, hi = job
    return run_alt(alt_archive.AltStore(Path(root)), universe, _alt_config(variant), lo, hi)


def _check_alt_data(root: Path, p: argparse.ArgumentParser) -> tuple[dict[int, list[str]], list]:
    """(daftar koin per bulan, bulan bolong) bila data sama lengkapnya dengan saat alt-data selesai."""
    def stop(why: str) -> None:
        p.error(f"data alt belum lengkap di {root}: {why}. Jalankan dulu: python -m bot.backtest alt-data")

    for name in (MANIFEST, MEXC_FILE):
        if not (root / name).exists():
            stop(f"{name} tidak ada")
    manifest = json.loads((root / MANIFEST).read_text())
    gone = [k for k in manifest["keys"] if not (root / k).exists()]
    if gone:
        stop(f"{len(gone)} file hilang, antara lain {', '.join(gone[:3])}")
    print("memilih koin per bulan...")
    universe = _universe(alt_archive.AltStore(root))
    if universe != {int(month): coins for month, coins in manifest["universe"].items()}:
        stop("daftar koin per bulan berubah sejak diunduh")
    return universe, manifest["missing"]


def cmd_alt_run(a, p: argparse.ArgumentParser) -> Path:
    root = Path(a.data)
    universe, missing = _check_alt_data(root, p)
    mexc = set(json.loads((root / MEXC_FILE).read_text()))
    btc_universe = {month: [BTC] for month in _alt_months()}
    jobs = [(str(root), period, variant, btc_universe if variant == "BTC T1-LONG" else universe,
             _date(lo), _date(hi))
            for period, (lo, hi) in ALT_PERIODS.items() for variant in ALT_VARIANTS]
    results: dict[str, dict[str, AltResult]] = {period: {} for period in ALT_PERIODS}
    with ProcessPoolExecutor(max_workers=max(1, min(4, (os.cpu_count() or 1) - 2))) as pool:
        for job, result in zip(jobs, pool.map(_alt_job, jobs)):
            results[job[1]][job[2]] = result
            print(f"selesai: {job[1]} {job[2]}: {len(result.trades)} trade")
    out = _new_dir(Path(a.out), "alt")
    alt_report.write(out, results, mexc, missing)
    print(out)
    return out


def cmd_scalp(a, p: argparse.ArgumentParser) -> Path:
    from bot.backtest.scalp import evaluate
    out = _new_dir(Path(a.out), "scalp")
    for name, r in evaluate(out)["strategies"].items():
        print(f"{name} {'LOLOS' if r['passed'] else 'TIDAK LOLOS'} {r['picked']}")
        for label in ("IS", "OOS"):
            s = r[label]
            print(f"  {label}: {s['n']} trade, win {s['win_rate']:.1f}%, PF {s['pf']:.2f}, {s['avg_r']:+.3f}R "
                  f"(tanpa biaya {s['avg_r_no_cost']:+.3f}R), DD {s['max_dd_r']:.1f}R")
        for w in r["why"]:
            print(f"  - {w}")
    print(out)
    return out


def cmd_trend_daily(a, p: argparse.ArgumentParser) -> Path:
    from bot.backtest.trend_daily import evaluate
    out = _new_dir(Path(a.out), "trend-daily")
    r = evaluate(out)
    for name, v in {**r["variants"], "KONTROL": r["control"], "BELI-TAHAN": r["buy_hold"]}.items():
        print(name + ("" if "passed" not in v else " LOLOS" if v["passed"] else " TIDAK LOLOS"))
        for k in ("A", "B", "C", "all"):
            s = v[k]
            print(f"  {k}: total {s['total_pct']:+.1f}%, per tahun {s['cagr_pct']:+.1f}%, Sharpe {s['sharpe']:.2f}, "
                  f"DD {s['max_dd_pct']:.1f}%, bobot {s['avg_weight']:+.2f}, ubah {s['changes']}")
        for w in v.get("why", []):
            print(f"  - {w}")
    print("Terpilih:", r["picked"] or "tidak ada")
    print(out)
    return out


def cmd_volume(a, p: argparse.ArgumentParser) -> Path:
    from bot.backtest.volume import evaluate
    out = _new_dir(Path(a.out), "volume")
    r = evaluate(out)
    print("VOLUME", "LOLOS" if r["passed"] else "TIDAK LOLOS")
    for fees in ("simulasi", "API MEXC"):
        for k, s in r[fees].items():
            print(f"  biaya {fees} {k}: {s['n']} trade, win {s['win_rate']:.1f}%, PF {s['pf']:.2f}, {s['avg_r']:+.3f}R, "
                  f"DD {s['max_dd_r']:.1f}R")
    print(out)
    return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m bot.backtest", description="Backtest strategi tanpa AI")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="jalankan satu strategi (default: IS 2020-2023 dan OOS 2024-)")
    r.add_argument("--strategy", choices=["R1", "R1-NY", "T1", "T1-LONG", "VBO"], required=True)
    r.add_argument("--params")
    r.add_argument("--from", dest="from_")
    r.add_argument("--to")
    r.add_argument("--out", default=str(OUT))
    s = sub.add_parser("sweep", help="cari parameter di data IS")
    s.add_argument("--strategy", choices=["R1", "R1-NY", "VBO"], required=True)
    s.add_argument("--params", help="dasar parameter (mis. release_tp hasil R1 untuk R1-NY)")
    s.add_argument("--workers", type=int)
    s.add_argument("--out", default=str(OUT))
    rp = sub.add_parser("report", help="bandingkan beberapa folder hasil run")
    rp.add_argument("folders", nargs="+")
    rp.add_argument("--out", default=str(OUT))
    pa = sub.add_parser("parity", help="cek paritas R1 lewat replay driver")
    pa.add_argument("--params")
    pa.add_argument("--out", default=str(OUT))
    ad = sub.add_parser("alt-data", help="unduh arsip Binance untuk backtest alt coin")
    ad.add_argument("--list", action="store_true", help="hanya 1d; tampilkan koin dan ukuran unduhan sisanya")
    ad.add_argument("--data", default=str(alt_archive.ALT_DIR))
    al = sub.add_parser("alt-run", help="backtest alt coin (IS, OOS, Uji 2026)")
    al.add_argument("--data", default=str(alt_archive.ALT_DIR))
    al.add_argument("--out", default=str(OUT))
    sc = sub.add_parser("scalp", help="uji scalp SWEEP dan PULLBACK (sweep IS, lalu OOS sekali)")
    sc.add_argument("--out", default=str(OUT))
    td = sub.add_parser("trend-daily", help="uji tren harian gabungan 20/50/100 hari, LONG dan LONG+SHORT")
    td.add_argument("--out", default=str(OUT))
    vo = sub.add_parser("volume", help="uji entry tembus volume (IS dan OOS, biaya simulasi dan API)")
    vo.add_argument("--out", default=str(OUT))
    return p


def main(argv: list[str] | None = None):
    p = build_parser()
    a = p.parse_args(argv)
    commands = {"run": cmd_run, "sweep": cmd_sweep, "report": cmd_report, "parity": cmd_parity,
                "alt-data": cmd_alt_data, "alt-run": cmd_alt_run, "scalp": cmd_scalp, "trend-daily": cmd_trend_daily, "volume": cmd_volume}
    return commands[a.cmd](a, p)


if __name__ == "__main__":
    main(sys.argv[1:])
