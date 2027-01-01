import pytest

from bot.ai.prompts import PLAN_SYSTEM
from bot.broker import FeeConfig, PaperBroker
from bot.market.types import Candle
from bot.models import AIDecision, Counterfactual, PaperPeriod, Trade, TradeEvent
from bot.position_sizer import SizedOrder
from bot.performance import (MEXC_MAKER_PCT, MEXC_TAKER_PCT, NEW_PROMPT_MARK, TARGET_TRADES, TP_SL_FIX_TS, compute_stats, mexc_r,
                             performance_summary, resolve_counterfactuals, simulate_hold)

NOW = 1_797_000_000
FEES = FeeConfig(taker_pct=0.02, maker_pct=0.0, slippage_pct=0.02)


def add_trade(s, r, account="AI", category="FIRST", period_id=1, closed_ts=NOW, status="CLOSED", **kw):
    t = Trade(
        period_id=period_id, account=account, category=category, side="LONG", order_type="MARKET",
        status=status, entry_price=100_000.0, fill_price=100_000.0, sl_initial=99_000.0, sl_current=99_000.0,
        tp_initial=102_000.0, tp=102_000.0, qty=0.01, qty_open=0.0, leverage=2, liq_price=50_000.0,
        risk_usdt=10.0, max_hold_hours=24, created_ts=closed_ts - 100, filled_ts=closed_ts - 100,
        deadline_ts=closed_ts - 100 + 86400, closed_ts=closed_ts, r_multiple=r,
        realized_pnl_usdt=0.0 if r is None else r * 10.0, **kw,
    )
    s.add(t)
    s.commit()
    return t


def test_compute_stats_basic():
    st = compute_stats([2, -1, -1, 3])
    assert st.trades == 4
    assert st.win_rate == pytest.approx(50.0)
    assert st.total_r == pytest.approx(3)
    assert st.avg_r == pytest.approx(0.75)
    assert st.pf == pytest.approx(2.5)
    assert st.max_dd_r == pytest.approx(-2)


def test_compute_stats_edge_cases():
    empty = compute_stats([])
    assert empty.trades == 0 and empty.pf is None and empty.max_dd_r == 0
    assert compute_stats([1, 2]).pf is None


def test_summary_split_by_category_and_period(session):
    session.add(PaperPeriod(started_ts=NOW))
    session.commit()
    add_trade(session, 2.0, category="FIRST")
    add_trade(session, -1.0, category="REENTRY")
    add_trade(session, 1.0, category="FIRST")
    add_trade(session, 0.5, account="T1", category="T1")
    add_trade(session, 9.0, period_id=2, closed_ts=NOW + 10)
    add_trade(session, None, status="OPEN", closed_ts=NOW)  # open trade ignored
    p1 = performance_summary(session, 1)
    assert p1["stats"]["AI"]["trades"] == 3 and p1["stats"]["AI"]["total_r"] == pytest.approx(2.0)
    assert p1["stats"]["AI_FIRST"]["trades"] == 2
    assert p1["stats"]["AI_REENTRY"]["total_r"] == pytest.approx(-1.0)
    assert "AI_FLIP" not in p1["stats"]
    assert p1["stats"]["T1"]["trades"] == 1
    assert p1["t1_expected"]["pf"] == 1.24
    allp = performance_summary(session, None)
    assert allp["stats"]["AI"]["trades"] == 4
    assert allp["report"]["trades"] == 4 and allp["report"]["target_trades"] == 50


def test_equity_curve_cumulative(session):
    add_trade(session, 1.0, closed_ts=NOW + 100)
    add_trade(session, -2.0, closed_ts=NOW + 50)
    add_trade(session, 0.5, account="T1", category="T1", closed_ts=NOW + 10)
    out = performance_summary(session, None)["equity_curve"]
    assert out["AI"] == [[NOW + 50, -2.0], [NOW + 100, -1.0]]
    assert out["T1"] == [[NOW + 10, 0.5]]


def test_llm_usage(session):
    add_trade(session, 2.0)
    add_trade(session, -1.0)
    add_trade(session, 1.0, account="T1", category="T1")
    add_trade(session, -1.0, account="T1", category="T1")
    session.add(AIDecision(ts=NOW, role="ENTRY", agent="Entry Agent", trigger="x", model="m", prompt="", raw_response="",
                           action="LONG", status="ACCEPTED", prompt_tokens=100, completion_tokens=50))
    session.add(AIDecision(ts=NOW, role="MANAGE", agent="Position Manager", trigger="x", model="m", prompt="",
                           raw_response="", action="HOLD", status="NO_ACTION", prompt_tokens=None, completion_tokens=None))
    session.add(AIDecision(ts=NOW, role="ENTRY", agent="Entry Agent", trigger="x", model="trend-filter", prompt="",
                           raw_response="", action="NO_TRADE", status="NO_ACTION", prompt_tokens=0, completion_tokens=0))
    session.commit()
    out = performance_summary(session, None)
    assert out["llm"] == {"calls": 2, "prompt_tokens": 100, "completion_tokens": 50, "tokens_per_closed_trade": 75.0}


def test_manage_vs_hold_by_action(session):
    for i, (action, actual, hold, resolved) in enumerate([
        ("CLOSE_NOW", 0.5, -1.0, True), ("CLOSE_NOW", 1.0, 2.0, True),
        ("TIGHTEN_SL", 0.2, 0.0, True), ("PARTIAL_CLOSE", 1.0, None, False),
    ], start=1):
        t = add_trade(session, actual)
        session.add(Counterfactual(trade_id=t.id, first_action=action, first_action_ts=NOW, actual_r=actual,
                                   hold_r=hold, resolved=resolved))
    session.commit()
    m = performance_summary(session, None)["manage_vs_hold"]
    assert m["total"] == {"trades": 3, "actual_r": pytest.approx(1.7), "hold_r": pytest.approx(1.0),
                          "delta_r": pytest.approx(0.7)}
    assert m["by_action"]["CLOSE_NOW"]["trades"] == 2
    assert m["by_action"]["CLOSE_NOW"]["delta_r"] == pytest.approx(0.5)  # actual 1.5 - hold 1.0
    assert m["by_action"]["TIGHTEN_SL"]["delta_r"] == pytest.approx(0.2)
    assert m["by_action"]["PARTIAL_CLOSE"]["trades"] == 0
    assert m["by_action"]["RELEASE_TP"]["trades"] == 0


def c(t, o, h, l, cl):
    return Candle(time=t, open=o, high=h, low=l, close=cl, volume=1.0)


def hold(candles, **kw):
    args = dict(side="LONG", fill_price=100_000.0, qty=0.01, risk_usdt=10.0, sl=99_000.0, tp=102_000.0,
                start_ts=NOW, deadline_ts=NOW + 3600, candles_1m=candles, fees=FEES, order_type="MARKET")
    args.update(kw)
    return simulate_hold(**args)


def test_simulate_hold_tp_sl_deadline():
    entry_fee = 0.01 * 100_000 * 0.0002
    # TP: maker exit at tp (0 fee), gross 20, minus entry taker fee
    r_tp = hold([c(NOW, 100_000, 102_500, 99_900, 102_000)])
    assert r_tp == pytest.approx((20.0 - entry_fee) / 10.0)
    # SL: slipped exit, taker fee
    sl_exit = 99_000 * (1 - 0.0002)
    r_sl = hold([c(NOW, 100_000, 100_500, 98_900, 99_000)])
    assert r_sl == pytest.approx(((sl_exit - 100_000) * 0.01 - entry_fee - 0.01 * sl_exit * 0.0002) / 10.0)
    # both in same candle: SL wins
    assert hold([c(NOW, 100_000, 102_500, 98_900, 100_000)]) == pytest.approx(r_sl)
    # deadline: close of the candle that reaches the deadline, slipped
    cs = [c(NOW + 60 * i, 100_000, 100_100, 99_900, 100_050) for i in range(60)]
    exit_p = 100_050 * (1 - 0.0002)
    assert hold(cs) == pytest.approx(((exit_p - 100_000) * 0.01 - entry_fee - 0.01 * exit_p * 0.0002) / 10.0)
    # candles before start_ts ignored; not finished -> None
    assert hold([c(NOW - 60, 100_000, 103_000, 90_000, 100_000)]) is None
    assert hold(cs[:10]) is None


def test_simulate_hold_limit_entry_pays_maker():
    assert hold([c(NOW, 100_000, 102_500, 99_900, 102_000)], order_type="LIMIT") == pytest.approx(2.0)
    entry_fee = 0.01 * 100_000 * 0.0002
    assert hold([c(NOW, 100_000, 102_500, 99_900, 102_000)], order_type="MARKET") == pytest.approx(
        (20.0 - entry_fee) / 10.0)


def test_simulate_hold_includes_start_minute_candle():
    sl_exit = 99_000 * (1 - 0.0002)
    r_sl = ((sl_exit - 100_000) * 0.01 - 0.01 * 100_000 * 0.0002 - 0.01 * sl_exit * 0.0002) / 10.0
    # start mid-minute: that minute's candle counts, and a same-candle SL/TP tie still resolves to SL
    assert hold([c(NOW, 100_000, 102_500, 98_900, 100_000)], start_ts=NOW + 30) == pytest.approx(r_sl)
    assert hold([c(NOW, 100_000, 102_500, 99_900, 102_000)], start_ts=NOW + 59) is not None
    assert hold([c(NOW, 100_000, 102_500, 99_900, 102_000)], start_ts=NOW + 60) is None


def test_simulate_hold_short():
    r = hold([c(NOW, 100_000, 100_100, 97_900, 98_000)], side="SHORT", sl=101_000.0, tp=98_000.0)
    assert r == pytest.approx((20.0 - 0.01 * 100_000 * 0.0002) / 10.0)


async def test_resolve_counterfactual_waits_for_data(session):
    t = add_trade(session, 0.4)
    session.add(Counterfactual(trade_id=t.id, first_action="CLOSE_NOW", first_action_ts=t.filled_ts + 600))
    open_t = add_trade(session, None, status="OPEN")
    session.add(Counterfactual(trade_id=open_t.id, first_action="CLOSE_NOW", first_action_ts=NOW))
    session.commit()
    calls = []
    data: list[Candle] = []

    async def fetch(a, b):
        calls.append((a, b))
        return data

    assert await resolve_counterfactuals(session, fetch, FEES, NOW + 10) == 0
    start = t.filled_ts + 600
    assert start % 60 and all(a == start - start % 60 for a, _ in calls) and len(calls) == 1  # minute floor
    assert session.get(Counterfactual, t.id).resolved is False

    data.extend([c(t.filled_ts + 600, 100_000, 102_500, 99_900, 102_000)])
    assert await resolve_counterfactuals(session, fetch, FEES, NOW + 10) == 1
    cf = session.get(Counterfactual, t.id)
    assert cf.resolved and cf.actual_r == pytest.approx(0.4) and cf.hold_r == pytest.approx((20 - 0.2) / 10)
    assert session.get(Counterfactual, open_t.id).resolved is False


def test_account_flows(session):
    from bot.models import Account
    from bot.performance import account_flows
    s = session
    s.get(Account, "AI").balance = 1000.0 + 20.0 - 5.0
    s.commit()
    add_trade(s, 2.0, fees_usdt=1.5, funding_usdt=0.25)    # +20 net
    add_trade(s, -0.5, fees_usdt=0.5, funding_usdt=-0.1)   # -5 net
    add_trade(s, -3.0, period_id=0)                        # previous period: ignored
    add_trade(s, 1.0, account="T1")                        # other account: ignored
    add_trade(s, None, status="OPEN", closed_ts=NOW)       # open: not counted
    f = account_flows(s, "AI", 1)
    assert f == {"balance": 1015.0, "start": 1000.0, "inflow": 20.0, "outflow": 5.0,
                 "fees": 2.0, "funding": 0.15, "closed": 2}


def test_simulate_hold_counts_funding_until_the_exit():
    cs = [c(NOW + 60 * i, 100_000, 100_100, 99_900, 100_050) for i in range(60)]
    plain = hold(cs)
    # sebelum terisi dan setelah keluar tidak dihitung; yang sebelum candle pertama memakai harga masuk
    rates = [(NOW - 7200, 0.01), (NOW - 60, 0.0001), (NOW + 600, 0.0002), (NOW + 7200, 0.01)]
    cost = 0.01 * 100_000 * (0.0001 + 0.0002) / 10.0
    assert hold(cs, filled_ts=NOW - 3600, funding=rates) == pytest.approx(plain - cost)
    short = dict(side="SHORT", sl=101_000.0, tp=98_000.0)
    assert hold(cs, filled_ts=NOW - 3600, funding=rates, **short) == pytest.approx(hold(cs, **short) + cost)


# ---- R dengan fee MEXC ------------------------------------------------------------------------
def events_of(s, trade_id):
    return s.query(TradeEvent).filter(TradeEvent.trade_id == trade_id).order_by(TradeEvent.ts, TradeEvent.id).all()


def closed_by_hand(s, side, fill, exit_price, kind="TP", order_type="MARKET"):
    t = add_trade(s, 1.0, account="AIP", category="PLAN")
    t.side, t.qty, t.fill_price, t.order_type, t.risk_usdt, t.funding_usdt = side, 1.0, fill, order_type, 10.0, 0.0
    s.add(TradeEvent(trade_id=t.id, ts=NOW - 100, kind="FILLED", actor="x", price=fill, detail="{}"))
    s.add(TradeEvent(trade_id=t.id, ts=NOW, kind=kind, actor="x", price=exit_price, detail="{}"))
    s.commit()
    return t


def test_mexc_r_long_and_short(session):
    t = closed_by_hand(session, "LONG", 100.0, 110.0)
    assert mexc_r(t, events_of(session, t.id)) == pytest.approx((10 - 0.08 - 0.066) / 10)
    t = closed_by_hand(session, "SHORT", 100.0, 104.0, kind="SL")
    assert mexc_r(t, events_of(session, t.id)) == pytest.approx((-4 - 0.08 - 104 * 0.0008) / 10)
    t = closed_by_hand(session, "LONG", 100.0, 110.0, kind="TIME", order_type="LIMIT")
    assert mexc_r(t, events_of(session, t.id)) == pytest.approx((10 - 0.06 - 110 * 0.0008) / 10)


def test_mexc_r_needs_complete_data(session):
    t = closed_by_hand(session, "LONG", 100.0, 110.0)
    events = events_of(session, t.id)
    assert mexc_r(t, []) is None and mexc_r(t, events[:1]) is None and mexc_r(t, events[1:]) is None
    bad = TradeEvent(trade_id=t.id, ts=NOW - 50, kind="PARTIAL", actor="x", price=105.0, detail="{}")
    assert mexc_r(t, [events[0], bad, events[1]]) is None


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_mexc_r_equals_broker_r_at_mexc_fees(session_factory, side):
    broker = PaperBroker("AIP", session_factory, FeeConfig(MEXC_TAKER_PCT, MEXC_MAKER_PCT, 0.02))
    d = 1 if side == "LONG" else -1
    order = SizedOrder(side, "MARKET", 100_000.0, 100_000.0 - d * 500, 100_000.0 + d * 1000, 0.02, 2,
                       100_000.0 - d * 40_000, 10.0)
    t = broker.open(order, "PLAN", 24, NOW, price=100_000.0)
    broker.add(t.id, 100_000.0 + d * 500, 100_000.0 + d * 100, 2, order.liq_price, NOW + 10)
    broker.apply_funding(0.0001, 100_500.0, NOW + 20)
    broker.partial_close(t.id, 100_000.0 + d * 700, NOW + 30)
    broker.close(t.id, 100_000.0 + d * 900, NOW + 40)
    with session_factory() as s:
        row = s.get(Trade, t.id)
        assert mexc_r(row, events_of(s, t.id)) == pytest.approx(row.r_multiple)


def test_summary_has_planner_account_and_mexc_average(session):
    add_trade(session, 2.0)  # tanpa kejadian: tidak bisa dihitung ulang
    assert performance_summary(session, None)["stats"]["AI"]["avg_r_mexc"] is None
    closed_by_hand(session, "LONG", 100.0, 110.0)
    closed_by_hand(session, "LONG", 100.0, 120.0)
    out = performance_summary(session, None)
    st = out["stats"]
    assert st["AIP"]["trades"] == 2 and st["AIP"]["avg_r_mexc"] == pytest.approx(
        ((10 - 0.08 - 0.066) / 10 + (20 - 0.08 - 0.072) / 10) / 2)
    assert st["AI"]["trades"] == 1 and out["report"]["trades"] == 1
    assert len(out["equity_curve"]["AIP"]) == 2 and len(out["equity_curve"]["AI"]) == 1
    assert "avg_r_mexc" not in st["T1"]


async def test_hold_of_an_added_position_leaves_the_addition_out(session, session_factory):
    session.add(PaperPeriod(started_ts=NOW))
    session.commit()
    broker = PaperBroker("AIP", session_factory, FEES)
    t = broker.open(SizedOrder("LONG", "MARKET", 100_000.0, 99_000.0, 102_000.0, 0.01, 2, 50_000.0, 10.0), "PLAN",
                    24, NOW)
    broker.add(t.id, 101_000.0, 100_500.0, 3, 60_000.0, NOW + 600)
    broker.close(t.id, 101_500.0, NOW + 1200)
    session.add(Counterfactual(trade_id=t.id, first_action="ADD", first_action_ts=NOW + 600))
    session.commit()

    async def fetch(start, end):
        return [c(start, 101_000, 102_500, 100_900, 102_000)]

    assert await resolve_counterfactuals(session, fetch, FEES, NOW + 7200) == 1
    cf = session.get(Counterfactual, t.id)
    assert cf.hold_r == pytest.approx(simulate_hold("LONG", t.fill_price, t.qty, t.risk_usdt, 99_000.0, 102_000.0,
                                                   NOW + 600, t.deadline_ts, [c(NOW + 600, 101_000, 102_500, 100_900,
                                                                                102_000)], FEES, "MARKET"))
    out = performance_summary(session, None)
    assert out["manage_vs_hold"]["total"]["trades"] == 0  # akun AI tidak ikut berubah
    assert out["planner"]["manage_vs_hold"]["by_action"]["ADD"]["trades"] == 1


def filled_trade(s, r, account="AI", created_ts=NOW, closed_ts=None, **kw):
    """A closed trade whose events give an R near `r` with MEXC fees too."""
    t = add_trade(s, r, account=account, closed_ts=closed_ts or created_ts + 100, **kw)
    t.funding_usdt = 0.0
    s.add_all([TradeEvent(trade_id=t.id, ts=t.filled_ts, kind="FILLED", actor="t", price=100_000.0, detail=""),
               TradeEvent(trade_id=t.id, ts=t.closed_ts, kind="AI_CLOSE", actor="t", price=100_000.0 + 1_000 * r, detail="")])
    s.commit()
    return t


def test_report_ai_is_judged_by_its_own_trades_only(session):
    """T1 hanya pembanding di tabel statistik, bukan syarat."""
    for _ in range(TARGET_TRADES - 1):
        filled_trade(session, 1.0)
    for _ in range(TARGET_TRADES):
        filled_trade(session, 3.0, account="T1", category="T1")
    rep = performance_summary(session, None)["report"]
    assert rep["verdict"] == "few" and (rep["trades"], rep["target_trades"]) == (49, 50)
    filled_trade(session, 1.0)
    rep = performance_summary(session, None)["report"]
    assert rep["verdict"] == "continue"
    assert rep["avg_r_mexc"] == pytest.approx(1 - 0.1608) and rep["total_r"] == pytest.approx(50.0)  # fee 0,08% + 0,0808%
    assert not {"t1_trades", "beats_t1", "pf"} & set(rep)


def test_report_uses_mexc_fees_for_the_verdict(session):
    for _ in range(TARGET_TRADES):
        filled_trade(session, 0.1)  # untung dengan fee simulasi, rugi dengan fee MEXC
    rep = performance_summary(session, None)["report"]
    assert rep["total_r"] > 0 > rep["avg_r_mexc"] and rep["verdict"] == "not_yet"


def test_report_planner_counts_since_the_account_exists_and_compares_with_ai(session):
    session.add(PaperPeriod(started_ts=NOW))
    session.commit()
    filled_trade(session, 9.0, created_ts=NOW - 5000)  # sebelum AI Perencana mulai: tidak ikut dibandingkan
    filled_trade(session, 0.5, created_ts=NOW + 500, period_id=2)
    filled_trade(session, -1.0, account="AIP", category="PLAN", created_ts=NOW, period_id=1)
    filled_trade(session, 3.0, account="AIP", category="PLAN", created_ts=NOW + 900, period_id=2)
    rep = performance_summary(session, 2)["planner"]["report"]
    assert (rep["trades"], rep["target_trades"], rep["total_r"]) == (2, 30, 2.0)
    assert rep["verdict"] == "few"
    assert rep["peer_trades"] == 1 and rep["peer_avg_r_mexc"] == pytest.approx(0.5 - 0.1604)
    for i in range(28):
        filled_trade(session, 0.9, account="AIP", category="PLAN", created_ts=NOW + 1000 + i)
    assert performance_summary(session, 2)["planner"]["report"]["verdict"] == "continue"
    filled_trade(session, 5.0, created_ts=NOW + 2000)  # AI sekarang lebih baik
    assert performance_summary(session, 2)["planner"]["report"]["verdict"] == "not_yet"


def test_report_planner_without_ai_trades_cannot_be_compared(session):
    for i in range(30):
        filled_trade(session, 1.0, account="AIP", category="PLAN", created_ts=NOW + i)
    rep = performance_summary(session, None)["planner"]["report"]
    assert rep["verdict"] == "no_peer" and rep["peer_avg_r_mexc"] is None


def test_report_planner_shows_old_spike_trades_in_its_versions_only(session):
    filled_trade(session, 1.0, account="AIP", category="PLAN", created_ts=NOW)
    filled_trade(session, -3.0, account="AIP", category="SPIKE", created_ts=NOW + 5)
    rep = performance_summary(session, None)["planner"]["report"]
    assert (rep["trades"], rep["total_r"]) == (1, 1.0)
    assert (rep["versions"][0]["trades"], rep["versions"][0]["total_r"]) == (2, -2.0)


def test_report_without_events_has_no_mexc_average(session):
    for _ in range(TARGET_TRADES):
        add_trade(session, 1.0)
    rep = performance_summary(session, None)["report"]
    assert rep["avg_r_mexc"] is None and rep["mexc_trades"] == 0 and rep["verdict"] == "no_fee"


def test_report_counts_trades_closed_before_the_tp_sl_fix(session):
    filled_trade(session, 1.0, account="AIP", category="PLAN", closed_ts=TP_SL_FIX_TS - 1)
    filled_trade(session, 1.0, account="AIP", category="PLAN", closed_ts=TP_SL_FIX_TS)
    filled_trade(session, 1.0, closed_ts=TP_SL_FIX_TS + 5)
    out = performance_summary(session, None)
    assert out["planner"]["report"]["before_fix"] == 1 and out["report"]["before_fix"] == 0


def test_report_empty(session):
    out = performance_summary(session, None)
    assert out["report"]["verdict"] == out["planner"]["report"]["verdict"] == "few"
    assert out["planner"]["report"]["peer_trades"] == 0


def test_report_planner_separates_trades_planned_with_the_new_prompt(session):
    def decide(prompt):
        d = AIDecision(ts=NOW, account="AIP", role="PLAN", agent="AI Perencana", trigger="t", model="m", prompt=prompt,
                       raw_response="", action="REPLACE", status="ACCEPTED")
        session.add(d)
        session.commit()
        return d.id
    old, new = decide(PLAN_SYSTEM.replace(NEW_PROMPT_MARK, "last_trades")), decide(PLAN_SYSTEM)  # yang disimpan: system + user
    filled_trade(session, -1.0, account="AIP", category="PLAN", entry_decision_id=old)
    filled_trade(session, 1.0, account="AIP", category="PLAN", entry_decision_id=new)
    filled_trade(session, -1.0, account="AIP", category="PLAN")
    rep = performance_summary(session, None)["planner"]["report"]
    assert rep["trades"] == 3 and rep["new_prompt"] == {"trades": 1, "avg_r_mexc": pytest.approx(1.0 - 0.16, abs=0.01)}
