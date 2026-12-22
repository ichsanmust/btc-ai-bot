"""Pembanding tanpa AI: masuk setiap sinyal lonjakan, SL 2x ATR, TP 3R, maks 24 jam."""
from datetime import datetime, timezone

import pytest

from bot.market.types import Candle
from bot.replay.breakout_ref import reference
from bot.replay.data import Series
from bot.replay.windows import WINDOW_SECONDS, load_windows, monthly_windows

H = 3600
START = 1_970_000_000 // 86400 * 86400
P = 100_000.0
TOP = 101_300.0  # ATR 400 -> SL 800, TP 2.400


def series(after, hours=40):
    """48 jam datar, lonjakan di candle 5m terakhir sebelum START, lalu `after(i)` = (high, low, close)."""
    c5 = [Candle(t, P, P + 50, P - 50, P, 1.0) for t in range(START - 48 * H, START - 300, 300)]
    c5.append(Candle(START - 300, P, TOP, P - 50, TOP, 1.0))
    for i in range(hours * 12):
        hi, lo, cl = after(i)
        c5.append(Candle(START + i * 300, TOP, hi, lo, cl, 1.0))
    c1 = [Candle(t, P, P + 200, P - 200, P, 1.0) for t in range(START - 48 * H, START + hours * H, H)]
    return Series(c5m=c5, c1h=c1, c4h=[], c1d=[], funding=[])


def one(after, cost=0.08):
    rows = reference(series(after), START, START + 2 * H, cost)
    assert len(rows) == 1 and rows[0]["ts"] == START and rows[0]["side"] == "LONG"
    return rows[0]["r"]


COST = 0.0008 * TOP / 800


def test_take_profit_and_stop_loss():
    assert one(lambda i: (TOP + (2500 if i == 5 else 10), TOP - 10, TOP)) == pytest.approx(3 - COST)
    assert one(lambda i: (TOP + 10, TOP - (900 if i == 5 else 10), TOP)) == pytest.approx(-1 - COST)


def test_both_touched_counts_as_stop():
    assert one(lambda i: (TOP + 2500, TOP - 900, TOP)) == pytest.approx(-1 - COST)


def test_time_exit_after_24h():
    r = one(lambda i: (TOP + 500, TOP - 10, TOP + 400))
    assert r == pytest.approx(400 / 800 - COST)


def test_monthly_windows_are_fixed_calendar_starts():
    ws = monthly_windows()
    assert len(ws) == 22 and (ws[0].name, ws[-1].name) == ("b2024-01", "b2025-10")
    for w in ws:
        d = datetime.fromtimestamp(w.start, timezone.utc)
        assert (d.day, d.hour, d.minute) == (1, 0, 0) and w.regime == "BULANAN" and w.end - w.start == WINDOW_SECONDS
    assert len(load_windows()) == 4
