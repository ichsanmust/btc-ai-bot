import pytest

from bot.backtest.sim import SimBroker, day_state
from bot.broker import FeeConfig, PaperBroker
from bot.market.types import Candle
from bot.models import Trade
from bot.position_sizer import SizedOrder
from bot.replay.data import tick_path

NOW = 1_797_000_000
FEES = FeeConfig(taker_pct=0.02, maker_pct=0.0, slippage_pct=0.02)


def order(side="LONG", entry=100_000.0, sl=99_500.0, tp=101_000.0, qty=0.02, liq=50_400.0):
    return SizedOrder(side, "MARKET", entry, sl, tp, qty, 2, liq, 10.0)


def both(session_factory, o, hold=24):
    pb = PaperBroker("AI", session_factory, FEES)
    pt = pb.open(o, "FIRST", hold, NOW, price=o.entry)
    sb = SimBroker(FEES, 1000.0)
    st = sb.open_market(o, o.entry, NOW, hold, "R1")
    return pb, pt.id, sb, st


def assert_same(session_factory, tid, st):
    with session_factory() as s:
        t = s.get(Trade, tid)
        assert t.status == "CLOSED" and st.closed_ts is not None
        assert st.exit_reason == t.exit_reason
        assert st.fill_price == pytest.approx(t.fill_price, rel=1e-12)
        assert st.exit_price == pytest.approx(t.exit_price, rel=1e-12)
        assert st.fees == pytest.approx(t.fees_usdt, rel=1e-9)
        assert st.funding == pytest.approx(t.funding_usdt, rel=1e-9, abs=1e-12)
        assert st.r == pytest.approx(t.r_multiple, rel=1e-9)


def feed(pb, sb, ticks):
    for i, p in enumerate(ticks, start=1):
        pb.on_tick(p, NOW + 10 * i)
        sb.on_tick(p, NOW + 10 * i)


@pytest.mark.parametrize("side,ticks", [
    ("LONG", [100_200, 99_700, 99_480]),     # SL dengan gap
    ("SHORT", [99_800, 99_200, 98_990]),     # TP
])
def test_sl_tp_match_paper_broker(session_factory, side, ticks):
    o = order() if side == "LONG" else order("SHORT", sl=100_500, tp=99_000)
    pb, tid, sb, st = both(session_factory, o)
    pb.apply_funding(0.0001, 100_000, NOW + 5)
    sb.apply_funding(0.0001, 100_000)
    feed(pb, sb, ticks)
    assert_same(session_factory, tid, st)
    assert sb.active is None and sb.closed == [st]


def test_time_exit_matches_paper_broker(session_factory):
    pb, tid, sb, st = both(session_factory, order(), hold=1)
    pb.on_tick(100_300, NOW + 3600)
    sb.on_tick(100_300, NOW + 3600)
    assert_same(session_factory, tid, st)
    assert st.exit_reason == "TIME"


def test_release_then_trail_matches_paper_broker(session_factory):
    pb, tid, sb, st = both(session_factory, order())
    feed(pb, sb, [100_800])
    pb.release_tp(tid, 100_500, 100_800, NOW + 20)
    sb.release_tp(100_500, 100_800)
    feed(pb, sb, [101_500, 101_700])
    pb.set_sl(tid, 101_200, NOW + 50, "Trailing Stop")
    sb.set_sl(101_200)
    pb.on_tick(101_150, NOW + 60)
    sb.on_tick(101_150, NOW + 60)
    assert_same(session_factory, tid, st)
    assert st.exit_reason == "TRAIL" and st.trail_best == 101_700


def test_unrealized_r_matches(session_factory):
    pb, tid, sb, st = both(session_factory, order())
    with session_factory() as s:
        t = s.get(Trade, tid)
        assert sb.unrealized_r(100_600) == pytest.approx(pb.unrealized_r(t, 100_600), rel=1e-12)


def test_entry_candle_can_hit_sl_immediately():
    sb = SimBroker(FEES, 1000.0)
    c = Candle(NOW, 100_000, 100_050, 99_400, 99_900, 1.0)
    sb.open_market(order(), c.open, c.time, 24, "R1")
    closed = None
    for t, p in tick_path(c):
        closed = closed or sb.on_tick(p, t)
    assert closed is not None and closed.exit_reason == "SL" and closed.closed_ts > NOW


def test_equity_updates_with_r():
    sb = SimBroker(FEES, 1000.0)
    sb.open_market(order(), 100_000, NOW, 24, "R1")
    t = sb.on_tick(101_000, NOW + 10)
    assert sb.equity == pytest.approx(1000.0 + t.r * 10.0)


def _closed_loss(sb, ts):
    sb.open_market(order(), 100_000, ts - 30, 24, "R1")
    sb.on_tick(99_000, ts)


def test_day_state_counts_wib_day():
    sb = SimBroker(FEES, 1000.0)
    wib_midnight = (NOW // 86400) * 86400 + 17 * 3600  # 00:00 WIB = 17:00 UTC
    _closed_loss(sb, wib_midnight - 60)
    _closed_loss(sb, wib_midnight + 60)
    d = day_state(sb, wib_midnight + 120)
    assert d.losing_streak == 1 and d.entries == 1
    assert d.last_sl_ts == wib_midnight + 60
    assert d.start_equity == pytest.approx(sb.equity - d.realized_pnl_usdt)


def test_stop_loss_in_profit_starts_no_cooldown():
    sb = SimBroker(FEES, 1000.0)
    sb.open_market(order(), 100_000, NOW, 24, "R1")
    sb.active.sl_current = 100_500.0
    sb.on_tick(100_450, NOW + 10)
    assert sb.closed[-1].exit_reason == "SL" and day_state(sb, NOW + 20).last_sl_ts is None
