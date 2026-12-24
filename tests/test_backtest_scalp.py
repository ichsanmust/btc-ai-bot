import pytest

from bot.backtest.data import IS_END, Bars, Data
from bot.backtest.scalp import (DAY, H, M5, M15, Market, ScalpParams, Signal, execute, order_prices,
                                pullback_signals, run_scalp, scan, sweep_signals)
from bot.broker import FeeConfig

T0 = 1_640_995_200  # 1 Jan 2022 00:00 UTC
FREE = FeeConfig(0.0, 0.0, 0.0)
API = FeeConfig(0.08, 0.06, 0.02)


def bars(rows, period, t0=T0):
    """rows: (open, high, low, close) berurutan."""
    return Bars([t0 + i * period for i in range(len(rows))], *map(list, zip(*rows)), [1.0] * len(rows), period)


def market(c5, c15=None, c1d=None, funding=()):
    flat = [(100, 100.1, 99.9, 100)]
    return Market(Data.from_bars(bars(c5, M5), bars(c15 or flat * 20, M15), bars(flat * 60, H), bars(flat * 60, 4 * H),
                                 bars(c1d or flat, DAY, T0 - DAY), list(funding)))


LONG = Signal(T0, "LONG", 100.0, 100.0, 15, 0)
PX = (100.0, 99.0, 101.0)
FILL = (100.2, 100.3, 99.9, 100.1)


def test_touch_is_not_a_fill_and_order_expires():
    t, free = execute(market([(100.2, 100.3, 100.0, 100.1)] * 20), LONG, PX, FREE)
    assert t is None and free == T0 + H


def test_cancelled_when_tp_reached_before_fill():
    t, free = execute(market([(100.2, 101.2, 100.1, 101.1), FILL]), LONG, PX, FREE)
    assert t is None and free == T0 + M5


def test_tp_never_counted_in_fill_candle_and_needs_trade_through():
    t, _ = execute(market([(100.2, 102.0, 99.9, 100.1), (100.1, 101.0, 100, 100.5), (100.5, 101.1, 100, 101)]),
                   LONG, PX, FREE)
    assert (t.exit_reason, t.closed_ts, t.r) == ("TP", T0 + 3 * M5, pytest.approx(1.0))


def test_sl_wins_when_both_touched_and_in_fill_candle():
    t, _ = execute(market([FILL, (100, 101.5, 98.9, 100)]), LONG, PX, FREE)
    assert t.exit_reason == "SL" and t.r == pytest.approx(-1.0)
    t, _ = execute(market([(100.2, 100.3, 98.9, 100)]), LONG, PX, FREE)
    assert t.exit_reason == "SL" and t.closed_ts == T0 + M5


def test_gap_through_sl_exits_at_open():
    t, _ = execute(market([FILL, (98.0, 98.5, 97.5, 98.0)]), LONG, PX, FREE)
    assert t.r == pytest.approx(-2.0)


def test_costs_match_hand_calculation():
    t, _ = execute(market([FILL, (100, 101.2, 100, 101.1)]), LONG, PX, API)
    assert t.r == pytest.approx(1.0 - (100 + 101) * 0.0006)
    t, _ = execute(market([FILL, (100, 100, 98.9, 99)]), LONG, PX, API)
    out = 99 * 0.9998
    assert t.r == pytest.approx(out - 100 - 100 * 0.0006 - out * 0.0008)


def test_short_is_mirrored_and_time_exit_after_four_hours():
    s = Signal(T0, "SHORT", 100.0, 100.0, 15, 0)
    t, _ = execute(market([(99.8, 100.1, 99.7, 99.9), (99.9, 99.9, 98.8, 99)]), s, (100.0, 101.0, 99.0), FREE)
    assert t.exit_reason == "TP" and t.r == pytest.approx(1.0)
    t, _ = execute(market([(99.8, 100.1, 99.7, 99.9)] * 60), s, (100.0, 101.0, 99.0), FREE)
    assert t.exit_reason == "TIME" and t.closed_ts - t.filled_ts == 4 * H


def test_funding_only_for_open_position():
    f = [(T0, 0.01), (T0 + 2 * M5, 0.01), (T0 + 10 * M5, 0.01)]  # hanya settlement kedua saat posisi terbuka
    c = [FILL, (100, 100.2, 99.9, 100), (100, 101.2, 100, 101.1), FILL]
    t, _ = execute(market(c, funding=f), LONG, PX, FREE)
    assert t.funding == pytest.approx(0.01 * t.qty * 100)


def test_sweep_uses_finished_levels_once_per_day():
    c = [(100, 100.5, 99.5, 100)] * 32                      # Asia: 99.5 - 100.5
    c += [(100, 100.4, 99.6, 100), (100, 100.9, 100, 100.2), (100, 101.0, 100, 100.1), (100, 100.2, 99, 99.8)]
    m = market([FILL], c, [(100, 105, 95, 100)])
    assert m.levels(T0 + 8 * H - M15) == [("prev_day", 105, 95)]   # Asia belum selesai
    got = [(s.side, s.level, s.ts) for s in sweep_signals(m, T0, T0 + DAY)]
    assert got == [("SHORT", 100.5, T0 + 34 * M15), ("LONG", 99.5, T0 + 36 * M15)]


def test_order_prices_min_and_max_sl_distance():
    m = market([FILL], [(100, 100.1, 99.9, 100)] * 20)
    lim, sl, tp = order_prices(m, LONG, ScalpParams("SWEEP", min_sl=0.6, tp_r=1.5))
    assert (lim, sl, tp) == pytest.approx((100, 99.4, 100.9))
    m = market([FILL], [(100, 100.1, 98.0, 100)] * 20)
    assert order_prices(m, LONG, ScalpParams("SWEEP")) is None


def test_scan_refuses_oos():
    with pytest.raises(ValueError):
        scan(market([FILL]), "SWEEP", end=IS_END + 1)


@pytest.fixture(scope="module")
def real():
    from bot.backtest.data import load_data
    from bot.replay.data import DataMissing
    try:
        return load_data()
    except DataMissing as e:
        pytest.skip(str(e))


@pytest.mark.parametrize("name,fn", [("SWEEP", sweep_signals), ("PULLBACK", pullback_signals)])
def test_real_data_no_lookahead_and_no_overlap(real, name, fn):
    lo, cut, hi = T0, T0 + 20 * DAY, T0 + 40 * DAY

    def until(b, ts):
        n = b.last_closed(ts) + 1
        return Bars(b.time[:n], b.open[:n], b.high[:n], b.low[:n], b.close[:n], b.volume[:n], b.period)

    full = Market(real)
    d = real
    short = Market(Data.from_bars(*(until(b, cut) for b in (d.c5m, d.c15m, d.c1h, d.c4h, d.c1d)), d.funding))
    a = [s for s in fn(full, lo, hi) if s.ts <= cut]
    assert a and a == fn(short, lo, hi)
    trades, _ = run_scalp(full, ScalpParams(name), lo, hi)
    assert trades and all(x.closed_ts <= y.filled_ts for x, y in zip(trades, trades[1:]))
