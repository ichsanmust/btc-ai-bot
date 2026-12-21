import json
from collections import Counter
from datetime import datetime, timezone

import pytest

from bot.backtest import cli
from bot.backtest.data import load_data
from bot.backtest.vbo import DAY, VboParams, levels, run_vbo, signal
from bot.replay.data import DataMissing


def ts(y, m, d):
    return int(datetime(y, m, d, tzinfo=timezone.utc).timestamp())


def test_signal_long_short_and_filters():
    assert signal(107.1, 100, 10, True, True, 0.7) == "LONG"
    assert signal(107.0, 100, 10, True, True, 0.7) is None      # harus menembus, bukan menyentuh
    assert signal(92.9, 100, 10, True, True, 0.7) == "SHORT"
    assert signal(92.9, 100, 10, True, False, 0.7) is None      # short tidak diizinkan
    assert signal(107.1, 100, 10, False, True, 0.7) is None     # filter tren menolak long


@pytest.fixture(scope="module")
def data():
    try:
        return load_data()
    except DataMissing as e:
        pytest.skip(str(e))


def test_levels_use_only_closed_daily_candles(data):
    b = ts(2022, 3, 10) + 15 * 3600
    day_open, rng, long_ok, short_ok = levels(data, b, VboParams(trend=False, allow_short=True))
    k = data.c1d.time.index(ts(2022, 3, 9))
    assert day_open == data.c1d.open[k + 1]
    assert rng == data.c1d.high[k] - data.c1d.low[k]
    assert long_ok and short_ok


def test_run_vbo_one_trade_per_day_stop_at_open_exit_by_day_end(data):
    start, end = ts(2021, 1, 1), ts(2021, 7, 1)
    res = run_vbo(data, VboParams(k=0.5, trend=False, allow_short=True), start, end)
    assert len(res.trades) >= 20
    days = Counter(t.filled_ts - t.filled_ts % DAY for t in res.trades)
    assert max(days.values()) == 1
    for t in res.trades:
        day0 = t.filled_ts - t.filled_ts % DAY
        k = data.c1d.time.index(day0)
        assert t.sl_initial == data.c1d.open[k]
        assert t.closed_ts <= day0 + DAY + 300
        assert t.exit_reason in {"SL", "TIME", "END"}


def test_max_hold_hours_caps_duration(data):
    res = run_vbo(data, VboParams(k=0.5, trend=False, max_hold_hours=5), ts(2021, 1, 1), ts(2021, 4, 1))
    assert res.trades and all(t.closed_ts - t.filled_ts <= 5 * 3600 + 300 for t in res.trades)


def test_cli_run_vbo(tmp_path, data):
    out = cli.main(["run", "--strategy", "VBO", "--from", "2022-01-01", "--to", "2022-03-01", "--out", str(tmp_path)])
    s = json.loads((out / "summary.json").read_text())
    assert s["strategy"] == "VBO" and s["params"]["k"] == 0.7
    assert (out / "report.html").exists()
