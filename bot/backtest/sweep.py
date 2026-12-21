"""Pencarian parameter di data IS saja dan pemilihan kombinasi yang stabil (spec §6)."""
from __future__ import annotations

import itertools
import statistics
from dataclasses import replace
from multiprocessing import Pool

from bot.backtest.data import IS_END, IS_START, Data, load_data
from bot.backtest.engine import run
from bot.backtest.metrics import summarize
from bot.backtest.rules import Params

GRID_R1 = {"n_days_1d": [2, 3, 5], "sl_buffer_atr": [0.1, 0.2, 0.3], "tp_r": [1.5, 2.0, 2.5, 3.0],
           "release_tp": [True, False]}
GRID_R1NY = {"n_days_1d": [2, 3, 5], "sl_buffer_atr": [0.1, 0.2, 0.3], "tp_r": [1.5, 2.0, 2.5, 3.0],
             "ny_window": [(8, 11), (8, 12), (9, 13)]}
GRID_VBO = {"k": [0.5, 0.6, 0.7, 0.8, 1.0], "trend": [True, False], "allow_short": [False, True],
            "max_hold_hours": [0, 5]}
MIN_TRADES_IS = 200
MIN_TRADES_IS_VBO = 150  # VBO maksimal 1 trade per hari, jadi frekuensinya jauh di bawah R1

_DATA: Data | None = None


def _init(data: Data | None) -> None:
    global _DATA
    _DATA = data if data is not None else load_data()


def _one(job: tuple[str, Params, int, int]) -> dict:
    strategy, p, start, end = job
    if strategy == "VBO":
        from bot.backtest.vbo import run_vbo
        r = run_vbo(_DATA, p, start, end)
    else:
        r = run(_DATA, strategy, p, start, end)
    s = summarize(r.trades, start, end)
    return {**{k: getattr(p, k) for k in p.__dataclass_fields__}, **s, "signals": r.signals}


def sweep(d: Data | None, strategy: str, grid: dict, base, start: int = IS_START, end: int = IS_END,
          workers: int | None = None) -> list[dict]:
    if end > IS_END or start < IS_START:
        raise ValueError("sweep hanya boleh di data IS (2020-2023)")
    keys = list(grid)
    jobs = [(strategy, replace(base, **dict(zip(keys, combo))), start, end)
            for combo in itertools.product(*(grid[k] for k in keys))]
    if workers == 1:
        _init(d)
        return [_one(j) for j in jobs]
    with Pool(workers, initializer=_init, initargs=(None,)) as pool:  # tiap worker memuat data sendiri
        return pool.map(_one, jobs)


def _key(row: dict, grid: dict) -> tuple[int, ...]:
    return tuple(list(map(_norm, grid[k])).index(_norm(row[k])) for k in grid)


def _norm(v):
    return tuple(v) if isinstance(v, list) else v


def pick(rows: list[dict], grid: dict, min_trades: int = MIN_TRADES_IS) -> dict:
    """Kombinasi dengan skor tertinggi; skor = median PF kombinasi itu dan tetangganya (beda satu langkah di
    satu parameter). Kombinasi dengan trade < min_trades tidak dipilih. Mengembalikan baris + 'score'."""
    by_key = {_key(r, grid): r for r in rows}
    best = None
    for key, r in by_key.items():
        if r["n"] < min_trades:
            continue
        pfs = [r["pf"]]
        for i in range(len(key)):
            for step in (-1, 1):
                nb = by_key.get(key[:i] + (key[i] + step,) + key[i + 1:])
                if nb is not None:
                    pfs.append(nb["pf"])
        score = statistics.median(pfs)
        if best is None or score > best["score"]:
            best = {**r, "score": score}
    if best is None:
        raise ValueError(f"tidak ada kombinasi dengan >= {min_trades} trade")
    return best
