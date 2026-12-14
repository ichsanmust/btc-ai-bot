"""T1 parity with the legacy project (tests/reference/legacy_btc_breakout.py) on real cached Binance data."""
import gzip
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from bot.engine.t1_baseline import t1_arm
from bot.market.indicators import adx, atr_simple
from bot.market.types import Candle
from tests.reference import legacy_btc_breakout as legacy

DATA = Path(__file__).resolve().parent.parent / "data" / "binance"
SKIP = "Data Binance belum ada: salin data/btc_klines/binance dari project lama ke data/binance"
H4 = 4 * 3600


def load(name: str) -> list[dict]:
    path = DATA / name
    if not path.exists():
        pytest.skip(SKIP)
    with gzip.open(path, "rt") as f:
        return json.load(f)


def candles(rows: list[dict]) -> list[Candle]:
    return [Candle(int(r["time"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]),
                   float(r["volume"])) for r in rows]


def ts(y, m, d) -> int:
    return int(datetime(y, m, d, tzinfo=timezone.utc).timestamp())


def test_atr_and_adx_equal_legacy_on_real_4h():
    rows = load("BTC_USDT_Hour4.json.gz")
    c = candles(rows)
    highs, lows, closes = [r["high"] for r in rows], [r["low"] for r in rows], [r["close"] for r in rows]
    mine_atr = atr_simple(c)
    for k in range(len(c)):
        want = legacy._atr(highs, lows, closes, k)
        if want is None:
            assert mine_atr[k] is None
        else:
            assert mine_atr[k] == pytest.approx(want, rel=1e-9)
    want_adx = legacy.adx_series(highs, lows, closes)
    mine_adx = adx(c)
    assert len(mine_adx) == len(want_adx)
    for a, b in zip(mine_adx, want_adx):
        if b is None:
            assert a is None
        else:
            assert a == pytest.approx(b, rel=1e-9)


def test_t1_parity_with_legacy():
    r5 = load("BTC_USDT_Min5.json.gz")
    r4 = load("BTC_USDT_Hour4.json.gz")
    c4 = candles(r4)
    by5 = {int(r["time"]): r for r in r5}
    trades = legacy.run_breakout(r5, r4, ts(2024, 1, 1), ts(2024, 7, 1), params=legacy.LOCKED_PARAMS)
    assert len(trades) >= 10
    times4 = [c.time for c in c4]
    for tr in trades:
        k = max(i for i, t in enumerate(times4) if t + H4 <= tr["filled_ts"])
        arm = t1_arm(c4[:k + 1])
        assert arm is not None
        assert arm.risk == pytest.approx(abs(tr["entry"] - tr["sl"]), abs=0.01)
        o = float(by5[tr["filled_ts"]]["open"])
        want = round(max(o, arm.hi), 2) if tr["side"] == "LONG" else round(min(o, arm.lo), 2)
        assert tr["entry"] == want
