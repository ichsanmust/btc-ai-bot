from datetime import datetime, timezone

import pytest

from bot.backtest.data import IS_START, Bars, load_data
from bot.market.indicators import atr_simple, ema
from bot.replay.data import DataMissing


def ts(y, m, d, h=0):
    return int(datetime(y, m, d, h, tzinfo=timezone.utc).timestamp())


def _row(t, p=100.0):
    return {"time": t, "open": p, "high": p + 1, "low": p - 1, "close": p, "volume": 1.0}


def test_last_closed_uses_time_not_position():
    b = Bars.from_rows([_row(600), _row(0)], period=300)  # candle 300 hilang, urutan acak
    assert b.time == [0, 600]
    assert b.last_closed(299) == -1
    assert b.last_closed(300) == 0
    assert b.last_closed(599) == 0
    assert b.last_closed(900) == 1


def test_candle_roundtrip():
    b = Bars.from_rows([_row(0, 50.0)], period=300)
    c = b.candle(0)
    assert (c.time, c.open, c.high, c.low, c.close) == (0, 50.0, 51.0, 49.0, 50.0)


@pytest.fixture(scope="module")
def data():
    try:
        return load_data()
    except DataMissing as e:
        pytest.skip(str(e))


def test_load_data_covers_2020_2025(data):
    assert data.c5m.time[0] <= IS_START
    assert data.c5m.time[-1] >= ts(2025, 11, 30)
    assert len(data.c15m.time) > 200_000
    assert data.funding[0][0] <= IS_START + 8 * 3600


def test_indicators_have_no_lookahead(data):
    k = data.c1h.last_closed(ts(2022, 6, 1))
    assert data.ind.ema20_1h[k] == pytest.approx(ema(data.c1h.close[:k + 1], 20)[-1])
    k4 = data.c4h.last_closed(ts(2022, 6, 1))
    assert data.ind.ema50_4h[k4] == pytest.approx(ema(data.c4h.close[:k4 + 1], 50)[-1])
    cs = [data.c1h.candle(i) for i in range(k - 20, k + 1)]
    assert data.ind.atr14_1h[k] == pytest.approx(atr_simple(cs, 14)[-1])
