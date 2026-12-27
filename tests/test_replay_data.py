import gzip
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from bot.market.types import Candle
from bot.replay.data import WARMUP_4H, DataMissing, Mask, load_series, minute_candles, tick_path
from bot.replay.windows import WINDOW_SECONDS, load_windows, pick_windows

DAY = 86400
WEEK = 604800


def ts(y, m, d, h=0):
    return int(datetime(y, m, d, h, tzinfo=timezone.utc).timestamp())


def year_of(t):
    return datetime.fromtimestamp(t, timezone.utc).year


def test_mask_shifts_whole_weeks_and_scales_prices():
    start = ts(2024, 3, 4)
    m = Mask.random(seed=1, start_ts=start)
    assert m.time_shift % WEEK == 0
    assert 2031 <= year_of(start + m.time_shift) <= 2033
    assert 0.85 <= m.price_factor <= 1.15
    assert Mask.random(seed=1, start_ts=start) == m
    assert Mask.random(seed=2, start_ts=start) != m
    assert Mask.none() == Mask(0, 1.0)


def _write(path: Path, rows):
    with gzip.open(path, "wt") as f:
        json.dump(rows, f)


def _fake_dir(tmp_path, start, end, upto=None):
    lo = start - WARMUP_4H * 4 * 3600 - DAY
    hi = upto if upto is not None else end + 80 * 3600
    for name, period in [("Min5", 300), ("Min60", 3600), ("Hour4", 4 * 3600), ("Day1", DAY)]:
        rows = [{"time": t, "open": 100.0, "high": 110.0, "low": 90.0, "close": 105.0, "volume": 7.0}
                for t in range(lo - lo % period, hi, period)]
        _write(tmp_path / f"BTC_USDT_{name}.json.gz", rows)
    _write(tmp_path / "BTCUSDT_funding.json.gz", [[t, 0.0001] for t in range(lo, hi, 8 * 3600)])


def test_load_series_applies_mask_and_keeps_volume_and_funding_rate(tmp_path):
    start, end = ts(2024, 3, 4), ts(2024, 3, 4) + WINDOW_SECONDS
    _fake_dir(tmp_path, start, end)
    mask = Mask(WEEK * 365, 1.1)
    s = load_series(tmp_path, start, end, mask)
    assert s.c1h[0].open == pytest.approx(110.0)
    assert s.c1h[0].volume == 7.0
    assert s.c1h[0].time >= start - WARMUP_4H * 4 * 3600 + mask.time_shift
    assert s.c1h[-1].time <= end + 74 * 3600 + mask.time_shift
    assert s.c1h[-1].time > end + 72 * 3600 + mask.time_shift  # ekor 74 jam ikut dimuat
    assert all(r == 0.0001 for _, r in s.funding)
    assert s.funding[0][0] >= start - WARMUP_4H * 4 * 3600 + mask.time_shift
    for series in (s.c5m, s.c1h, s.c4h, s.c1d):
        assert [c.time for c in series] == sorted(c.time for c in series)


def test_load_series_raises_data_missing_for_absent_dir_or_range(tmp_path):
    start, end = ts(2024, 3, 4), ts(2024, 3, 4) + WINDOW_SECONDS
    with pytest.raises(DataMissing, match="data/binance"):
        load_series(tmp_path / "nope", start, end, Mask.none())
    _fake_dir(tmp_path, start, end, upto=end)  # data berhenti sebelum ekor 74 jam
    with pytest.raises(DataMissing, match="tidak menutup"):
        load_series(tmp_path, start, end, Mask.none())
    with pytest.raises(DataMissing, match="tidak menutup"):
        load_series(tmp_path, ts(2019, 1, 1), ts(2019, 1, 1) + WINDOW_SECONDS, Mask.none())


def test_tick_path_order_and_timing():
    c = Candle(0, open=100, high=110, low=95, close=105, volume=1)
    path = tick_path(c)
    assert len(path) == 30
    assert [t for t, _ in path] == list(range(0, 300, 10))
    prices = [p for _, p in path]
    assert prices[0] == 100 and prices[-1] == 105
    assert min(prices) == 95 and max(prices) == 110
    assert prices.index(95) < prices.index(110)  # low (jarak 5) lebih dekat ke open daripada high (10)
    high_first = [p for _, p in tick_path(Candle(0, 100, 103, 80, 90, 1))]
    assert high_first.index(103) < high_first.index(80)


def test_minute_candles_cover_the_5m_candle():
    c = Candle(600, open=100, high=110, low=95, close=105, volume=10)
    ms = minute_candles(c)
    assert [m.time for m in ms] == [600 + 60 * i for i in range(5)]
    assert max(m.high for m in ms) == 110 and min(m.low for m in ms) == 95
    assert ms[0].open == 100 and ms[-1].close == 105
    assert sum(m.volume for m in ms) == pytest.approx(10)


def _synthetic_regimes():
    # 4 blok 3 minggu (15 menit per sampel), tiap blok satu rezim, mulai Senin 2024-01-01
    base = ts(2024, 1, 1)
    out = []
    for b, regime in enumerate(["TREND_UP", "TREND_DOWN", "RANGE", "SHOCK"]):
        for k in range(21 * 96):
            out.append({"ts": base + b * 21 * DAY + k * 900, "regime": regime})
    tail = base + 4 * 21 * DAY
    out += [{"ts": tail + k * 900, "regime": "MIXED"} for k in range(5 * 96)]
    return out


def test_pick_windows_by_dominant_regime_without_overlap():
    ws = pick_windows(_synthetic_regimes(), years=(2024, 2024))
    assert [w.name for w in ws] == ["naik-1", "turun-1", "sideways-1", "volatil-1"]
    for w in ws:
        assert datetime.fromtimestamp(w.start, timezone.utc).weekday() == 0 and w.start % DAY == 0
    spans = sorted((w.start, w.end) for w in ws)
    assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:]))
    base = ts(2024, 1, 1)
    assert base <= ws[0].start and ws[0].end <= base + 21 * DAY
    assert base + 21 * DAY <= ws[1].start and ws[1].end <= base + 42 * DAY


def test_committed_windows_json_valid():
    ws = load_windows()
    assert len(ws) == 4
    assert len({w.name for w in ws}) == 4
    for w in ws:
        assert ts(2024, 1, 1) <= w.start <= ts(2025, 11, 15)
        assert w.end - w.start == WINDOW_SECONDS
