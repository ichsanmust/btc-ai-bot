import itertools

import pytest

from bot.backtest.data import IS_END, IS_START
from bot.backtest.rules import R1_DEFAULT
from bot.backtest.sweep import GRID_R1, GRID_R1NY, pick, sweep


def grid_rows(grid, pf_fn, n=300):
    keys = list(grid)
    rows = []
    for combo in itertools.product(*(grid[k] for k in keys)):
        r = dict(zip(keys, combo))
        r["pf"] = pf_fn(r)
        r["n"] = n
        rows.append(r)
    return rows


G = {"a": [1, 2, 3, 4, 5], "b": [10, 20, 30]}


def test_pick_prefers_plateau_over_sharp_peak():
    def pf(r):
        if (r["a"], r["b"]) == (1, 10):
            return 3.0                   # puncak sempit
        if r["a"] >= 3:
            return 1.4                   # dataran
        return 0.8
    best = pick(grid_rows(G, pf), G)
    assert best["a"] >= 3
    assert best["score"] == pytest.approx(1.4)


def test_pick_skips_low_trade_count():
    rows = grid_rows(G, lambda r: 2.0 if r["a"] == 5 else 1.1)
    for r in rows:
        if r["a"] == 5:
            r["n"] = 150
    assert pick(rows, G)["a"] != 5


def test_sweep_refuses_oos():
    with pytest.raises(ValueError, match="IS"):
        sweep(None, "R1", GRID_R1, R1_DEFAULT, IS_START, IS_END + 1)


def test_grids_match_spec():
    assert len(list(itertools.product(*GRID_R1.values()))) == 72
    assert len(list(itertools.product(*GRID_R1NY.values()))) == 108
