import json

import pytest

from bot.broker import FeeConfig, PaperBroker, entry_ref
from bot.market.types import Candle
from bot.models import Account, Trade, TradeEvent
from bot.position_sizer import SizedOrder

NOW = 1_797_000_000
FEES = FeeConfig(taker_pct=0.02, maker_pct=0.0, slippage_pct=0.02)


def order(side="LONG", order_type="MARKET", entry=100_000.0, sl=99_500.0, tp=101_000.0, qty=0.02, lev=2, liq=50_400.0):
    return SizedOrder(side, order_type, entry, sl, tp, qty, lev, liq, 10.0)


@pytest.fixture
def broker(session_factory):
    return PaperBroker("AI", session_factory, FEES)


def reload(session_factory, trade_id):
    with session_factory() as s:
        return s.get(Trade, trade_id)


def balance(session_factory):
    with session_factory() as s:
        return s.get(Account, "AI").balance


def test_market_fill_applies_slippage_and_taker_fee(broker, session_factory):
    t = broker.open(order(), "FIRST", 24, NOW)
    assert t.status == "OPEN"
    assert t.fill_price == pytest.approx(100_000 * 1.0002)
    assert t.fees_usdt == pytest.approx(0.02 * 100_020 * 0.0002)
    assert t.filled_ts == NOW and t.deadline_ts == NOW + 24 * 3600
    assert t.tp_initial == 101_000 and t.period_id == 1 and t.qty_open == 0.02
    short = PaperBroker("T1", session_factory, FEES).open(order("SHORT", sl=100_500, tp=99_000), "T1", 24, NOW)
    assert short.fill_price == pytest.approx(100_000 * 0.9998)


def test_tp_hit_gives_about_plus_2r(broker, session_factory):
    t = broker.open(order(), "FIRST", 24, NOW)
    assert broker.on_tick(100_500, NOW + 10) == []
    ev = broker.on_tick(101_000, NOW + 20)
    assert [e.kind for e in ev] == ["TP"] and ev[0].price == 101_000
    t = reload(session_factory, t.id)
    assert t.status == "CLOSED" and t.exit_reason == "TP"
    assert t.r_multiple == pytest.approx(1.92, abs=0.01)
    assert t.realized_pnl_usdt == pytest.approx(t.r_multiple * 10)
    assert balance(session_factory) == pytest.approx(1000 + t.realized_pnl_usdt)
    assert broker.active_trade() is None


def test_gap_through_sl_fills_at_tick_price(broker, session_factory):
    t = broker.open(order(), "FIRST", 24, NOW)
    ev = broker.on_tick(99_000, NOW + 10)
    assert ev[0].kind == "SL"
    t = reload(session_factory, t.id)
    assert t.exit_price == pytest.approx(99_000 * 0.9998)
    assert t.r_multiple < -1.5


def test_gap_through_liquidation_liquidates(broker, session_factory):
    t = broker.open(order(), "FIRST", 24, NOW)
    ev = broker.on_tick(40_000, NOW + 10)
    assert ev[0].kind == "LIQUIDATION"
    t = reload(session_factory, t.id)
    assert t.exit_price == 50_400 and t.exit_reason == "LIQUIDATION"


def test_limit_pending_fills_then_expires(broker, session_factory):
    t = broker.open(order(order_type="LIMIT"), "FIRST", 24, NOW)
    assert t.status == "PENDING" and t.expires_ts == NOW + 4 * 3600 and t.fill_price is None
    assert broker.active_trade().id == t.id
    assert broker.on_tick(100_100, NOW + 60) == []
    ev = broker.on_tick(99_990, NOW + 120)
    assert [e.kind for e in ev] == ["FILLED"] and ev[0].price == 100_000
    t = reload(session_factory, t.id)
    assert t.status == "OPEN" and t.fill_price == 100_000 and t.fees_usdt == 0
    assert t.deadline_ts == NOW + 120 + 24 * 3600

    t2 = PaperBroker("T1", session_factory, FEES).open(order(order_type="LIMIT"), "T1", 24, NOW)
    b2 = PaperBroker("T1", session_factory, FEES)
    assert b2.on_tick(100_100, NOW + 4 * 3600 - 1) == []
    ev = b2.on_tick(100_100, NOW + 4 * 3600)
    assert [e.kind for e in ev] == ["EXPIRED"]
    assert reload(session_factory, t2.id).status == "EXPIRED" and b2.active_trade() is None


def test_deadline_fixed_at_fill(broker, session_factory):
    t = broker.open(order(), "FIRST", 12, NOW)
    assert reload(session_factory, t.id).deadline_ts == NOW + 12 * 3600
    assert broker.on_tick(100_100, NOW + 12 * 3600 - 1) == []
    ev = broker.on_tick(100_100, NOW + 12 * 3600)
    assert ev[0].kind == "TIME"
    assert reload(session_factory, t.id).exit_reason == "TIME"


def test_partial_then_close_r_is_total(broker, session_factory):
    t = broker.open(order(), "FIRST", 24, NOW)
    e = broker.partial_close(t.id, 100_500, NOW + 10)
    assert e.kind == "PARTIAL"
    mid = reload(session_factory, t.id)
    assert mid.status == "OPEN" and mid.qty_open == pytest.approx(0.01) and mid.partial_done
    with pytest.raises(ValueError):
        broker.partial_close(t.id, 100_600, NOW + 20)
    broker.close(t.id, 100_800, NOW + 30)
    t = reload(session_factory, t.id)
    p_exit, f_exit = 100_500 * 0.9998, 100_800 * 0.9998
    gross = (p_exit - 100_020) * 0.01 + (f_exit - 100_020) * 0.01
    fees = 0.02 * 100_020 * 0.0002 + 0.01 * p_exit * 0.0002 + 0.01 * f_exit * 0.0002
    assert t.realized_pnl_usdt == pytest.approx(gross - fees)
    assert t.r_multiple == pytest.approx((gross - fees) / 10)
    assert t.exit_reason == "AI_CLOSE" and t.status == "CLOSED"
    assert balance(session_factory) == pytest.approx(1000 + gross - fees)
    with session_factory() as s:
        kinds = [e.kind for e in s.query(TradeEvent).filter_by(trade_id=t.id).order_by(TradeEvent.id)]
    assert kinds == ["FILLED", "PARTIAL", "AI_CLOSE"]


def test_funding_long_pays_positive_rate(broker, session_factory):
    t = broker.open(order(), "FIRST", 24, NOW)
    broker.apply_funding(0.0001, 100_000, NOW + 10)
    assert reload(session_factory, t.id).funding_usdt == pytest.approx(0.0001 * 0.02 * 100_000)
    broker.close(t.id, 100_020 / 0.9998, NOW + 20)
    t = reload(session_factory, t.id)
    assert t.realized_pnl_usdt == pytest.approx(-t.fees_usdt - 0.2)
    short = PaperBroker("T1", session_factory, FEES)
    st = short.open(order("SHORT", sl=100_500, tp=99_000), "T1", 24, NOW)
    short.apply_funding(0.0001, 100_000, NOW + 10)
    assert reload(session_factory, st.id).funding_usdt == pytest.approx(-0.2)


def candle(t, o, h, l, c):
    return Candle(t, o, h, l, c, 1.0)


def test_replay_candle_sl_wins_when_both_touched(broker, session_factory):
    t = broker.open(order(), "FIRST", 24, NOW)
    ev = broker.replay_candle(candle(NOW + 60, 100_000, 101_200, 99_400, 100_500))
    assert [e.kind for e in ev] == ["SL"]
    t = reload(session_factory, t.id)
    assert t.exit_price == pytest.approx(99_500 * 0.9998) and t.exit_reason == "SL"


def test_replay_candle_limit_expiry_and_time(broker, session_factory):
    t = broker.open(order(order_type="LIMIT"), "FIRST", 24, NOW)
    ev = broker.replay_candle(candle(NOW + 4 * 3600 - 60, 100_100, 100_200, 100_050, 100_100))
    assert [e.kind for e in ev] == ["EXPIRED"] and ev[0].ts == NOW + 4 * 3600
    t = PaperBroker("T1", session_factory, FEES).open(order(), "T1", 1, NOW)
    b = PaperBroker("T1", session_factory, FEES)
    assert b.replay_candle(candle(NOW + 3480, 100_000, 100_100, 99_900, 100_050)) == []
    ev = b.replay_candle(candle(NOW + 3540, 100_000, 100_100, 99_900, 100_050))
    assert [e.kind for e in ev] == ["TIME"] and ev[0].ts == NOW + 3600


def test_replay_candle_limit_fill_and_trail_best(broker, session_factory):
    t = broker.open(order(order_type="LIMIT"), "FIRST", 24, NOW)
    ev = broker.replay_candle(candle(NOW + 60, 100_100, 100_200, 99_990, 100_100))
    assert [e.kind for e in ev] == ["FILLED"]
    broker.release_tp(t.id, 99_600, 100_100, NOW + 120)
    broker.replay_candle(candle(NOW + 180, 100_100, 100_900, 100_000, 100_800))
    assert reload(session_factory, t.id).trail_best == 100_900


def test_replay_candle_pending_ignores_candles_before_creation(broker, session_factory):
    t = broker.open(order(order_type="LIMIT"), "FIRST", 24, NOW + 30)
    assert broker.replay_candle(candle(NOW - 60, 100_100, 100_200, 99_000, 100_100)) == []
    assert reload(session_factory, t.id).status == "PENDING"
    ev = broker.replay_candle(candle(NOW, 100_100, 100_200, 99_990, 100_100))  # contains creation minute
    assert [e.kind for e in ev] == ["FILLED"]


def test_only_one_active_trade(broker):
    broker.open(order(), "FIRST", 24, NOW)
    with pytest.raises(RuntimeError):
        broker.open(order(), "REENTRY", 24, NOW + 5)


def test_release_tp_then_sl_exits_as_trail(broker, session_factory):
    t = broker.open(order(), "FIRST", 24, NOW)
    e = broker.release_tp(t.id, 100_550, 100_900, NOW + 10)
    assert e.kind == "TP_RELEASED"
    t = reload(session_factory, t.id)
    assert t.tp is None and t.trail_active and t.trail_best == 100_900 and t.sl_current == 100_550
    assert broker.on_tick(101_500, NOW + 20) == []
    assert broker.active_trade().trail_best == 101_500
    ev = broker.on_tick(100_540, NOW + 30)
    assert [e.kind for e in ev] == ["TRAIL"]
    t = reload(session_factory, t.id)
    assert t.exit_reason == "TRAIL" and t.r_multiple == pytest.approx(1.0, abs=0.15)


def test_set_sl_and_unrealized_r(broker, session_factory):
    t = broker.open(order(), "FIRST", 24, NOW)
    e = broker.set_sl(t.id, 100_000, NOW + 5, "Trailing Stop")
    assert e.kind == "SL_MOVED" and e.actor == "Trailing Stop"
    t = reload(session_factory, t.id)
    assert t.sl_current == 100_000 and t.sl_initial == 99_500
    assert broker.unrealized_r(t, 100_520) == pytest.approx((500 * 0.02 - t.fees_usdt) / 10)
    with session_factory() as s:
        ev = s.query(TradeEvent).filter_by(kind="SL_MOVED").one()
    assert ev.actor == "Trailing Stop"


def test_replay_exits_at_the_open_when_it_is_already_past_the_sl(broker, session_factory):
    t = broker.open(order(), "FIRST", 24, NOW)
    broker.replay_candle(candle(NOW + 60, 99_300, 99_400, 99_200, 99_350))
    assert reload(session_factory, t.id).exit_price == pytest.approx(99_300 * 0.9998)
    short = PaperBroker("T1", session_factory, FEES)
    t = short.open(order("SHORT", sl=100_500, tp=99_000, liq=149_000.0), "T1", 24, NOW)
    short.replay_candle(candle(NOW + 60, 100_700, 100_800, 100_600, 100_700))
    assert reload(session_factory, t.id).exit_price == pytest.approx(100_700 * 1.0002)


def test_funding_skips_a_position_filled_after_the_settlement(broker, session_factory):
    t = broker.open(order(), "FIRST", 24, NOW)
    broker.apply_funding(0.0001, 100_000.0, NOW + 30, settled_ts=NOW - 10)
    assert reload(session_factory, t.id).funding_usdt == 0.0
    broker.apply_funding(0.0001, 100_000.0, NOW + 30, settled_ts=NOW)
    assert reload(session_factory, t.id).funding_usdt == pytest.approx(0.2)


# ---- tambah posisi (AI Perencana) ------------------------------------------------
FREE = FeeConfig(0.0, 0.0, 0.0)


def add_order(side="LONG", sl=90.0, tp=140.0):
    return SizedOrder(side, "MARKET", 100.0, sl, tp, 1.0, 1, 0.5 if side == "LONG" else 199.5, 10.0)


@pytest.fixture
def planner(session_factory):
    return PaperBroker("AIP", session_factory, FREE)


@pytest.mark.parametrize("side,sl,tp,price,new_sl,liq", [
    ("LONG", 90.0, 140.0, 110.0, 105.0, 50.0), ("SHORT", 110.0, 60.0, 90.0, 95.0, 150.0)])
def test_add_keeps_risk_and_averages_entry(planner, session_factory, side, sl, tp, price, new_sl, liq):
    t = planner.open(add_order(side, sl, tp), "PLAN", 24, NOW)
    ev = planner.add(t.id, price, new_sl, leverage=2, liq_price=liq, now=NOW + 60)
    assert (ev.kind, ev.price, ev.actor) == ("ADDED", price, "Position Manager")
    t = planner.active_trade()
    assert (t.qty, t.qty_open, t.risk_usdt) == (1.5, 1.5, 10.0)
    assert t.fill_price == pytest.approx((100 + 0.5 * price) / 1.5)
    assert (t.base_price, t.added_ts, t.sl_current, t.sl_initial) == (100.0, NOW + 60, new_sl, sl)
    assert (t.leverage, t.liq_price) == (2, liq)
    assert entry_ref(t) == 100.0
    assert planner.unrealized_r(t, price) == pytest.approx(1.0)  # menambah tidak mengubah hasil berjalan
    planner.on_tick(new_sl, NOW + 120)
    assert reload(session_factory, t.id).r_multiple == pytest.approx(0.25)


def test_add_charges_fee_and_slippage_and_logs_the_numbers(session_factory):
    b = PaperBroker("AIP", session_factory, FEES)
    t = b.open(add_order(), "PLAN", 24, NOW)
    b.add(t.id, 110.0, 105.0, 2, 50.0, NOW + 60, decision_id=7)
    after = b.active_trade()
    assert after.fees_usdt - t.fees_usdt == pytest.approx(0.5 * 110.022 * 0.0002)
    with session_factory() as s:
        e = s.query(TradeEvent).filter_by(trade_id=t.id, kind="ADDED").one()
    assert e.price == pytest.approx(110.022) and e.decision_id == 7
    assert json.loads(e.detail) == {"qty": 0.5, "old_sl": 90.0, "new_sl": 105.0}


def test_add_only_once_and_not_after_partial_or_close(planner):
    t = planner.open(add_order(), "PLAN", 24, NOW)
    planner.add(t.id, 110.0, 105.0, 2, 50.0, NOW + 60)
    with pytest.raises(ValueError):
        planner.add(t.id, 120.0, 115.0, 2, 50.0, NOW + 70)
    planner.close(t.id, 120.0, NOW + 80)
    with pytest.raises(ValueError):
        planner.add(t.id, 120.0, 115.0, 2, 50.0, NOW + 90)
    t = planner.open(add_order(), "PLAN", 24, NOW + 100)
    planner.partial_close(t.id, 110.0, NOW + 110)
    with pytest.raises(ValueError):
        planner.add(t.id, 110.0, 105.0, 2, 50.0, NOW + 120)


def test_partial_after_add_closes_half_of_everything(planner, session_factory):
    t = planner.open(add_order(), "PLAN", 24, NOW)
    planner.add(t.id, 110.0, 105.0, 2, 50.0, NOW + 60)
    planner.partial_close(t.id, 120.0, NOW + 70)
    assert planner.active_trade().qty_open == pytest.approx(0.75)
    planner.close(t.id, 120.0, NOW + 80)
    assert reload(session_factory, t.id).r_multiple == pytest.approx(2.5)  # 1 x 2R + 0,5 x 1R


def test_entry_ref_without_add_is_the_fill(broker):
    assert entry_ref(broker.open(order(), "FIRST", 24, NOW)) == pytest.approx(100_020)
