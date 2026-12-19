from datetime import datetime, timezone
import math

import pytest

from bot.backtest.metrics import passes, summarize
from bot.backtest.sim import SimTrade


def ts(y, m=6):
    return int(datetime(y, m, 1, tzinfo=timezone.utc).timestamp())


def tr(r, closed, hold_h=2.0, fees=0.5, funding=0.0):
    t = SimTrade("R1", "LONG", 100.0, 99.0, 99.0, 102.0, 1.0, 10.0, 0.0, int(closed - hold_h * 3600), closed)
    t.r, t.closed_ts, t.fees, t.funding, t.pnl = r, closed, fees, funding, r * 10.0
    return t


def test_summary_numbers():
    trades = [tr(1.0, ts(2020)), tr(-2.0, ts(2020, 7)), tr(1.0, ts(2021)), tr(-3.0, ts(2021, 7)), tr(2.0, ts(2022))]
    s = summarize(trades)
    assert s["n"] == 5
    assert s["win_rate"] == pytest.approx(60.0)
    assert s["pf"] == pytest.approx(4.0 / 5.0)
    assert s["total_r"] == pytest.approx(-1.0)
    assert s["avg_r"] == pytest.approx(-0.2)
    assert s["max_dd_r"] == pytest.approx(4.0)   # +1 -2 +1 -3 -> puncak 1, dasar -3
    assert s["by_year"] == {2020: -1.0, 2021: -2.0, 2022: 2.0}
    assert s["avg_hold_h"] == pytest.approx(2.0)
    assert s["cost_r"] == pytest.approx(0.05)


def test_summary_empty_and_no_loss():
    assert summarize([])["n"] == 0
    assert math.isinf(summarize([tr(1.0, ts(2020))])["pf"])


def _s(pf, n=150, dd=10.0, avg=0.2, years=None):
    return {"pf": pf, "n": n, "max_dd_r": dd, "avg_r": avg, "by_year": years or {}}


GOOD_YEARS_IS = {2020: 5.0, 2021: 3.0, 2022: -1.0, 2023: 2.0}
GOOD_YEARS_OOS = {2024: 4.0, 2025: -2.0}


def test_passes_all_good():
    ok, why = passes(_s(1.3, years=GOOD_YEARS_IS), _s(1.25, years=GOOD_YEARS_OOS), _s(1.1, avg=0.1))
    assert ok and why == []


@pytest.mark.parametrize("is_, oos, t1, key", [
    (_s(1.1, years=GOOD_YEARS_IS), _s(1.3, years=GOOD_YEARS_OOS), _s(1.0, avg=0.0), "PF IS"),
    (_s(1.3, years=GOOD_YEARS_IS), _s(1.1, years=GOOD_YEARS_OOS), _s(1.0, avg=0.0), "PF OOS"),
    (_s(1.3, years=GOOD_YEARS_IS), _s(1.3, n=80, years=GOOD_YEARS_OOS), _s(1.0, avg=0.0), "trade OOS"),
    (_s(1.3, years=GOOD_YEARS_IS), _s(1.3, dd=16.0, years=GOOD_YEARS_OOS), _s(1.0, avg=0.0), "drawdown"),
    (_s(1.3, years=GOOD_YEARS_IS), _s(1.3, years=GOOD_YEARS_OOS), _s(1.5, avg=0.3), "T1"),
    (_s(1.3, years={2020: 5.0, 2021: -1.0, 2022: -1.0, 2023: 2.0}), _s(1.3, years=GOOD_YEARS_OOS),
     _s(1.0, avg=0.0), "tahun"),
])
def test_passes_each_criterion_fails(is_, oos, t1, key):
    ok, why = passes(is_, oos, t1)
    assert not ok and len(why) == 1 and key in why[0]
