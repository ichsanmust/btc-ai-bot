import pytest

from bot.backtest.data import Bars, Data
from bot.backtest.engine import FEES
from bot.backtest.volume import passed, run_volume

Q, H, D = 900, 3600, 86400
T0 = 1_600_000_000 // D * D


def bars(rows, period):
    return Bars.from_rows([dict(time=t, open=o, high=h, low=l, close=c, volume=v) for t, o, h, l, c, v in rows], period)


def data(after):
    """8 flat days, a strong close above the range, then `after` as 5m closes."""
    n = 8 * 288
    five = [(T0 + i * 300, 100.0, 101.0, 99.0, 100.0, 1.0) for i in range(n - 3)]
    five += [(T0 + (n - 3 + k) * 300, 100.0, 103.0, 100.0, 103.0, 60.0) for k in range(3)]
    last = 103.0
    for k, c in enumerate(after):
        five.append((T0 + (n + k) * 300, last, max(last, c), min(last, c), c, 1.0))
        last = c

    def group(size):
        out = []
        for i in range(0, len(five) - size + 1, size):
            g = five[i:i + size]
            out.append((g[0][0], g[0][1], max(x[2] for x in g), min(x[3] for x in g), g[-1][4], sum(x[5] for x in g)))
        return out

    return Data.from_bars(bars(five, 300), bars(group(3), Q), bars(group(12), H), bars(group(48), 4 * H),
                          bars(group(288), D), []), T0 + n * 300


def test_strong_breakout_is_followed_and_trailed():
    up = [103.0 + k * 0.25 for k in range(1, 81)]
    d, ts = data(up + [123.0 - k * 0.5 for k in range(1, 60)])
    res = run_volume(d, T0, T0 + 20 * D, FEES)
    t = res.trades[0]
    assert (t.side, t.filled_ts, t.exit_reason) == ("LONG", ts, "TRAIL")
    risk = t.fill_price - t.sl_initial
    assert risk == pytest.approx(4.0, abs=0.1)  # 2x ATR, ATR 2
    assert t.exit_price == pytest.approx(123.0 - 2 * 4.0, abs=0.6) and t.r > 2
    assert run_volume(d, T0, T0 + 20 * D, FEES, volume_min=99.0).trades == []


def test_passed_needs_both_periods_above_zero():
    assert passed({"IS": {"avg_r": 0.1}, "OOS": {"avg_r": 0.01}})
    assert not passed({"IS": {"avg_r": 0.1}, "OOS": {"avg_r": 0.0}})
