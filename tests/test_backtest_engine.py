import time
from collections import Counter
from datetime import datetime, timezone

import pytest

from bot.backtest.data import IS_START, load_data
from bot.backtest.engine import run
from bot.backtest.metrics import summarize
from bot.backtest.rules import R1_DEFAULT, R1NY_DEFAULT, in_ny_window
from bot.replay.data import DataMissing
from bot.timeutil import wib_day_start
from tests.reference import legacy_btc_breakout as legacy


def ts(y, m, d):
    return int(datetime(y, m, d, tzinfo=timezone.utc).timestamp())


@pytest.fixture(scope="module")
def data():
    try:
        return load_data()
    except DataMissing as e:
        pytest.skip(str(e))


def _rows(b):
    return [{"time": b.time[i], "open": b.open[i], "high": b.high[i], "low": b.low[i], "close": b.close[i],
             "volume": b.volume[i]} for i in range(len(b.time))]


def test_t1_entries_match_legacy(data):
    start, end = ts(2024, 1, 1), ts(2024, 7, 1)
    legacy_trades = legacy.run_breakout(_rows(data.c5m), _rows(data.c4h), start, end, params=legacy.LOCKED_PARAMS)
    mine = run(data, "T1", None, start, end).trades
    want = [(t["side"], t["filled_ts"]) for t in legacy_trades]
    got = [(t.side, t.filled_ts // 300 * 300) for t in mine]
    assert len(want) >= 10
    assert got == want


@pytest.fixture(scope="module")
def t1_full(data):
    return run(data, "T1", None, IS_START, data.c5m.time[-1])


def test_t1_result_near_expected(t1_full):
    s = summarize(t1_full.trades, t1_full.start, t1_full.end)
    assert abs(s["trades_per_month"] - 4.6) / 4.6 <= 0.10
    assert abs(s["pf"] - 1.24) <= 0.15


@pytest.fixture(scope="module")
def r1_2022(data):
    return run(data, "R1", R1_DEFAULT, ts(2022, 1, 1), ts(2023, 1, 1))


def test_r1_entries_on_hour_close_only(r1_2022):
    assert len(r1_2022.trades) > 20
    assert all(t.filled_ts % 3600 == 0 for t in r1_2022.trades)
    assert all(t.closed_ts - t.filled_ts <= 24 * 3600 + 300 for t in r1_2022.trades)
    assert sum(r1_2022.rejections.values()) >= 0 and r1_2022.signals >= len(r1_2022.trades)


def test_r1_respects_daily_brake(r1_2022):
    per_day = Counter(wib_day_start(t.filled_ts) for t in r1_2022.trades)
    assert max(per_day.values()) <= 5
    trades = sorted(r1_2022.trades, key=lambda t: t.filled_ts)
    for t in trades:
        day0 = wib_day_start(t.filled_ts)
        before = [x for x in trades if x.closed_ts is not None and day0 <= x.closed_ts <= t.filled_ts]
        streak = 0
        for x in reversed(before):
            if x.r >= 0:
                break
            streak += 1
        assert streak < 3


def test_r1ny_entries_in_ny_window_once_per_session(data):
    r = run(data, "R1-NY", R1NY_DEFAULT, ts(2022, 1, 1), ts(2023, 1, 1))
    assert len(r.trades) > 10
    assert all(in_ny_window(t.filled_ts, (8, 12)) for t in r.trades)
    assert all(t.filled_ts % 900 == 0 for t in r.trades)
    assert all(t.closed_ts - t.filled_ts <= 5 * 3600 + 300 for t in r.trades)
    days = Counter(datetime.fromtimestamp(t.filled_ts, timezone.utc).date() for t in r.trades)
    assert max(days.values()) == 1


@pytest.mark.slow
def test_run_full_under_60s(data):
    t0 = time.time()
    run(data, "R1", R1_DEFAULT, IS_START, data.c5m.time[-1])
    assert time.time() - t0 < 60


def test_t1_long_only_opens_longs_and_keeps_t1_long_signals(data):
    start, end = ts(2022, 1, 1), ts(2023, 1, 1)
    t1 = run(data, "T1", None, start, end).trades
    tl = run(data, "T1-LONG", None, start, end).trades
    assert tl and all(t.side == "LONG" and t.strategy == "T1-LONG" for t in tl)
    assert any(t.side == "SHORT" for t in t1)
    # long T1 yang tidak didahului short terbuka tetap muncul di T1-LONG pada waktu yang sama
    first_long = next(t for t in t1 if t.side == "LONG")
    if all(t.side == "LONG" for t in t1 if t.filled_ts < first_long.filled_ts):
        assert first_long.filled_ts in {t.filled_ts for t in tl}
