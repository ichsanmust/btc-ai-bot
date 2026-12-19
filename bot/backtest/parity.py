"""Cek paritas: R1 lewat replay driver asli (RuleLLM) vs simulator cepat di jendela windows.json (spec §6)."""
from __future__ import annotations

import asyncio
import json
from dataclasses import asdict
from pathlib import Path

from bot.backtest.data import DATA_DIR, Data, load_data
from bot.backtest.engine import run
from bot.backtest.rule_llm import RuleLLM
from bot.config import get_env
from bot.db import make_engine, make_session_factory
from bot.models import Trade
from bot.replay.data import Mask, load_series
from bot.replay.driver import run_window
from bot.replay.llm import CountingLLM
from bot.replay.windows import load_windows
from bot.settings_store import BotSettings

H = 3600
MAX_TRADE_DIFF_PCT = 20.0
MAX_TRADE_DIFF_ABS = 2
MAX_R_DIFF = 1.0


def _db_trades(db: Path) -> dict[str, list[float]]:
    engine = make_engine(f"sqlite:///{db}")
    try:
        with make_session_factory(engine)() as s:
            out: dict[str, list[float]] = {"AI": [], "T1": []}
            for t in s.query(Trade).filter(Trade.status == "CLOSED").all():
                out[t.account].append(t.r_multiple)
            return out
    finally:
        engine.dispose()


def _cmp(a: dict, b: dict) -> bool:
    dn = abs(a["n"] - b["n"])
    ok_n = dn <= MAX_TRADE_DIFF_ABS or dn <= MAX_TRADE_DIFF_PCT / 100 * max(a["n"], b["n"])
    return ok_n and abs(a["total_r"] - b["total_r"]) <= MAX_R_DIFF


def _agg(rs: list[float]) -> dict:
    return {"n": len(rs), "total_r": round(sum(rs), 3)}


async def parity(windows, p, out_dir: Path, data: Data | None = None) -> dict:
    data = data or load_data()
    env = get_env()
    settings = {**asdict(BotSettings()), "llm_model": "rules-r1"}
    rows = []
    tot = {"replay": [], "sim": [], "replay_t1": [], "sim_t1": []}
    for w in windows:
        series = load_series(DATA_DIR, w.start, w.end, Mask.none())
        db = Path(out_dir) / f"parity-{w.name}.db"
        await run_window(w, series, Mask.none(), CountingLLM(RuleLLM(p), None), settings, db, env)
        rep = _db_trades(db)
        cap = w.end + settings["max_hold_hours"] * H + H
        sim = [t.r for t in run(data, "R1", p, w.start, cap, entry_end=w.end).trades]
        sim_t1 = [t.r for t in run(data, "T1", None, w.start, w.end + 168 * H + H, entry_end=w.end).trades]
        row = {"name": w.name, "replay": _agg(rep["AI"]), "sim": _agg(sim),
               "replay_t1": _agg(rep["T1"]), "sim_t1": _agg(sim_t1)}
        row["ok"] = _cmp(row["replay"], row["sim"])
        rows.append(row)
        tot["replay"] += rep["AI"]
        tot["sim"] += sim
        tot["replay_t1"] += rep["T1"]
        tot["sim_t1"] += sim_t1
    total = {k: _agg(v) for k, v in tot.items()}
    total["ok"] = _cmp(total["replay"], total["sim"])
    return {"windows": rows, "total": total,
            "note": "EMA konteks live dihitung dari 260 candle, simulator dari seluruh riwayat; level dibulatkan "
                    "di prompt. Selisih kecil wajar."}


def main(a) -> Path:
    from bot.backtest.cli import _new_dir, load_params
    p = load_params("R1", a.params)
    out = _new_dir(Path(a.out), "parity-R1")
    res = asyncio.run(parity(load_windows(), p, out))
    (out / "parity.json").write_text(json.dumps(res, indent=2))
    t = res["total"]
    print(f"R1 replay {t['replay']} vs simulator {t['sim']} -> {'LOLOS' if t['ok'] else 'SELISIH'}")
    print(out)
    return out
