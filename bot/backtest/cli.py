"""CLI backtest: run, sweep, report, parity (spec §7)."""
from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import asdict, fields, replace
from datetime import datetime, timezone
from pathlib import Path

from bot.backtest.data import IS_END, IS_START, load_data
from bot.backtest.engine import run
from bot.backtest.metrics import summarize
from bot.backtest.report import render, trades_from_rows
from bot.backtest.rules import R1_DEFAULT, R1NY_DEFAULT, Params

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
    return p


def main(argv: list[str] | None = None):
    p = build_parser()
    a = p.parse_args(argv)
    return {"run": cmd_run, "sweep": cmd_sweep, "report": cmd_report, "parity": cmd_parity}[a.cmd](a, p)


if __name__ == "__main__":
    main(sys.argv[1:])
