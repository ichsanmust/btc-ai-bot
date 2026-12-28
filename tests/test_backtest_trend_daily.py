import math

import pytest

from bot.backtest import trend_daily as td
from bot.backtest.data import Bars

T0 = td.B_START
DAY = td.DAY


def bars(closes, opens=None, pad=0.0):
    opens = opens or [closes[0], *closes[:-1]]
    hi = [max(o, c) + pad for o, c in zip(opens, closes)]
    lo = [min(o, c) - pad for o, c in zip(opens, closes)]
    n = len(closes)
    return Bars([T0 + i * DAY for i in range(n)], list(opens), hi, lo, list(closes), [1.0] * n, DAY)


def wave(n=400):
    return [100 * math.exp(0.4 * math.sin(i / 25) + 0.03 * math.sin(i * 1.7)) for i in range(n)]


def test_signal_turns_on_and_off_on_the_right_candle():
    # N=4: high 4 candle sebelumnya 100, close 101 menyala; keluar saat close < low 2 candle sebelumnya
    b = bars([100, 100, 100, 100, 100, 101, 103, 102, 100.5, 100.4])
    assert td.signals(b, 4)[4:7] == [0, 1, 1]
    # candle 7: low 2 sebelumnya = min(100, 101) = 100 -> 102 tetap; candle 8: min(101, 102) = 101 -> 100.5 mati
    assert td.signals(b, 4)[7:9] == [1, 0]


def test_short_signal_mirrors_long():
    up = wave()
    a, b = bars(up), bars([1 / x for x in up])
    for n in (4, 20):
        assert td.signals(a, n) == [-s for s in td.signals(b, n)]
        assert {-1, 0, 1} <= set(td.signals(a, n))


def test_equal_to_channel_is_not_a_breakout():
    assert td.signals(bars([100] * 12), 4) == [0] * 12


def test_plan_does_not_use_future_candles():
    c = wave()
    for mode in ("LONG", "LONG+SHORT", "CONTROL"):
        full = td.plan(bars(c), mode=mode)
        for k in (120, 233, 317):
            assert td.plan(bars(c[:k]), mode=mode) == full[:k]


def test_weights_capped_and_long_mode_never_short():
    calm = [100 * 1.001 ** i for i in range(200)]
    assert max(w for _, w in td.plan(bars(calm))) == 1.0
    assert min(w for _, w in td.plan(bars(wave()), mode="LONG")) == 0.0
    ls = [w for _, w in td.plan(bars(wave()), mode="LONG+SHORT")]
    assert min(ls) < 0 and max(abs(w) for w in ls) <= 1.0


def test_vol_scale_by_hand():
    r = [0.05, -0.05] * 20
    c = [100.0]
    for x in r:
        c.append(c[-1] * math.exp(x))
    sd = math.sqrt(30 * 0.05 ** 2 / 29 * 365)
    assert td.vol_scale(bars(c))[35] == pytest.approx(0.25 / sd)
    assert td.vol_scale(bars(c))[29] == 0.0


def flat_plan(n, w):
    return [((1 if w > 0 else -1,), w)] * n


def test_long_costs_and_funding_by_hand():
    b = bars([100, 110, 121], opens=[100, 100, 110])
    f = {T0 + DAY: 0.01, T0 + DAY + DAY // 3: 0.001}  # settle 00:00 di hari masuk tidak dibayar (belum ada posisi)
    r = td.simulate(b, f, flat_plan(3, 1.0), T0 + DAY, T0 + 3 * DAY, cost=0.001)
    # qty 0,01; masuk 100 (fee 0,001), funding 0,001, untung 0,21, keluar di 121 (fee 0,00121)
    assert r.equity[0] == pytest.approx(1 - 0.001 - 0.001 + 0.10)
    assert r.equity[1] == pytest.approx(1 - 0.001 - 0.001 + 0.21 - 0.00121)
    assert (r.changes, r.fees, r.funding) == (1, pytest.approx(0.00221), pytest.approx(0.001))
    assert r.side_pnl == {"LONG": pytest.approx(r.equity[1] - 1), "SHORT": 0.0}


def test_short_profits_when_price_falls_and_receives_funding():
    b = bars([100, 90], opens=[100, 100])
    r = td.simulate(b, {T0 + DAY + DAY // 3: 0.001}, flat_plan(2, -1.0), T0 + DAY, T0 + 2 * DAY, cost=0.0)
    assert r.equity[-1] == pytest.approx(1 + 0.10 + 0.001)
    assert r.funding == pytest.approx(-0.001) and r.side_pnl["LONG"] == 0.0


def test_decision_executes_at_next_open_including_gap():
    b = bars([100, 100, 130], opens=[100, 100, 120])
    tg = [((0,), 0.0), ((1,), 1.0), ((1,), 1.0)]  # keputusan di close hari 1, dieksekusi di open hari 2 (120)
    r = td.simulate(b, {}, tg, T0 + DAY, T0 + 3 * DAY, cost=0.0)
    assert r.equity == [1.0, pytest.approx(130 / 120)]


def test_small_drift_not_traded_but_signal_change_is():
    b = bars([100] * 5)
    tg = [((1, 0), 0.50), ((1, 0), 0.58), ((1, 0), 0.65), ((1, 1), 0.66), ((1, 1), 0.66)]
    r = td.simulate(b, {}, tg, T0 + DAY, T0 + 5 * DAY, cost=0.0)
    assert r.weights == [pytest.approx(x) for x in (0.50, 0.50, 0.65, 0.66)]
    assert r.changes == 3


def test_flip_pays_both_legs_and_splits_sides():
    b = bars([100] * 3)
    tg = [((1,), 1.0), ((-1,), -1.0), ((-1,), -1.0)]
    r = td.simulate(b, {}, tg, T0 + DAY, T0 + 3 * DAY, cost=0.001)
    assert r.side_pnl["LONG"] == pytest.approx(-0.002, rel=0.01) and r.side_pnl["SHORT"] == pytest.approx(-0.002, rel=0.01)
    assert sum(r.side_pnl.values()) == pytest.approx(r.equity[-1] - 1)
    assert r.side_cost == {k: pytest.approx(-v) for k, v in r.side_pnl.items()}


def test_buy_hold_and_drawdown():
    b = bars([100, 200, 100, 150], opens=[100, 100, 200, 100])
    s = td.stats(td.buy_hold(b, T0 + DAY, T0 + 4 * DAY))
    assert s["total_pct"] == pytest.approx(50, abs=0.4) and s["max_dd_pct"] == pytest.approx(50, abs=0.1)


def test_verdict_lists_every_failed_rule():
    good = {"total_pct": 10, "sharpe": 1.0, "max_dd_pct": 20, "ruined": False}
    ctl = {k: {"sharpe": 0.8} for k in "ABC"}
    near = {"x": 0.5, "y": 0.6}
    assert td.verdict({k: good for k in "ABC"}, ctl, near, {"2022": -0.15}) == []
    bad = {"total_pct": -1, "sharpe": 0.6, "max_dd_pct": 26, "ruined": False}
    assert len(td.verdict({"A": bad, "B": bad, "C": bad}, ctl, {"x": 0.4}, {"2022": -0.16})) == 3 + 2 + 3 + 3 + 1 + 1
