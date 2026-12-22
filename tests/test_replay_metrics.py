"""Metrik replay: statistik trade, MFE/MAE, unmask, Position Manager, audit NO_TRADE."""
import pytest

from bot.db import make_engine, make_session_factory, init_db
from bot.market.types import Candle
from bot.models import AIDecision, Counterfactual, Trade
from bot.replay.data import Mask, Series
from bot.replay.metrics import combine, window_metrics

H = 3600
T0 = 1_970_000_000 // 300 * 300  # awal rentang candle (tersamar)


def candles(n, step, price=100.0, t0=T0, **over):
    return [Candle(t0 + i * step, price, price, price, price, 1.0) for i in range(n)]


def make_series(c5m=None):
    c5m = c5m if c5m is not None else candles(600, 300)
    return Series(c5m=c5m, c1h=candles(100, H, t0=T0 - 90 * H), c4h=[], c1d=[], funding=[])


def build_db(tmp_path, trades=(), decisions=(), cfs=()):
    path = tmp_path / "w.db"
    engine = make_engine(f"sqlite:///{path}")
    init_db(engine, T0)
    with make_session_factory(engine)() as s:
        s.add_all([*trades, *decisions, *cfs])
        s.commit()
    engine.dispose()
    return path


def trade(i, r, account="AI", side="LONG", status="CLOSED", closed=None, fill=100.0, sl=99.0,
          reason="TP", filled=T0 + 600, **kw):
    return Trade(id=i, period_id=1, account=account, category="FIRST", side=side, order_type="MARKET",
                 status=status, entry_price=fill, fill_price=fill, sl_initial=sl, sl_current=sl,
                 tp_initial=fill + 2, tp=fill + 2, qty=1, qty_open=1, leverage=5, liq_price=50,
                 risk_usdt=10, max_hold_hours=72, created_ts=filled, filled_ts=filled,
                 closed_ts=closed if closed is not None else T0 + 1000 + i * 100, exit_reason=reason,
                 r_multiple=r, ai_reason="alasan", **kw)


def dec(i, ts, action, role="ENTRY", status="NO_ACTION", **kw):
    return AIDecision(id=i, ts=ts, role=role, agent="Entry Agent", trigger="t", model="m", prompt="p",
                      raw_response="r", action=action, status=status, **kw)


def test_trade_stats_avg_r_win_rate_drawdown(tmp_path):
    rs = [2.0, -1.0, -1.0, 1.5]
    path = build_db(tmp_path, [trade(i + 1, r, reason="TP" if r > 0 else "SL") for i, r in enumerate(rs)])
    ai = window_metrics(path, make_series(), Mask.none())["ai"]
    assert ai["trades"] == 4 and ai["win_rate"] == 0.5
    assert ai["avg_r"] == pytest.approx(0.375) and ai["total_r"] == pytest.approx(1.5)
    assert ai["max_dd_r"] == pytest.approx(2.0)
    assert ai["exits"] == {"TP": 2, "SL": 2}


def test_mfe_mae_in_r_from_5m_candles(tmp_path):
    c5m = candles(600, 300)
    f = T0 + 600  # fill di candle ke-2
    c5m[3] = Candle(c5m[3].time, 100, 102.5, 99.5, 100, 1)   # mfe 2.5R, mae 0.5R
    c5m[10] = Candle(c5m[10].time, 100, 130, 80, 100, 1)     # di luar rentang trade
    path = build_db(tmp_path, [trade(1, 1.0, filled=f, closed=T0 + 6 * 300)])
    t = window_metrics(path, make_series(c5m), Mask.none())["trades"][0]
    assert t["mfe_r"] == pytest.approx(2.5) and t["mae_r"] == pytest.approx(0.5)


def test_short_mfe_mae_mirrored(tmp_path):
    c5m = candles(600, 300)
    c5m[3] = Candle(c5m[3].time, 100, 100.5, 98, 100, 1)
    path = build_db(tmp_path, [trade(1, 1.0, side="SHORT", sl=101.0, filled=T0 + 600, closed=T0 + 1800)])
    t = window_metrics(path, make_series(c5m), Mask.none())["trades"][0]
    assert t["mfe_r"] == pytest.approx(2.0) and t["mae_r"] == pytest.approx(0.5)


def test_prices_and_times_unmasked_in_trade_list(tmp_path):
    week = 604800
    m = Mask(week, 1.1)
    path = build_db(tmp_path, [trade(1, 1.0, fill=110.0, sl=108.9, filled=T0 + 600, closed=T0 + 1200)],
                    [dec(1, T0 + 500, "LONG", status="ACCEPTED", parsed='{"reason": "kuat"}')])
    series = make_series(candles(600, 300, price=110.0))
    out = window_metrics(path, series, m)
    t = out["trades"][0]
    assert t["fill_price"] == pytest.approx(100.0) and t["sl_initial"] == pytest.approx(99.0)
    assert t["filled_ts"] == T0 + 600 - week and t["closed_ts"] == T0 + 1200 - week
    assert t["r"] == 1.0
    d = out["decision_list"][0]
    assert d["ts"] == T0 + 500 - week and d["reason"] == "kuat" and d["role"] == "ENTRY"


def test_open_trade_marked_to_market_and_pending_ignored(tmp_path):
    c5m = candles(600, 300)
    c5m[-1] = Candle(c5m[-1].time, 100, 103, 100, 102, 1)
    open_t = trade(1, None, status="OPEN", closed=None, reason=None)
    open_t.closed_ts = None
    open_t.risk_usdt = 1.0
    pending = trade(2, None, status="PENDING", reason=None)
    pending.fill_price = None
    pending.filled_ts = None
    pending.closed_ts = None
    path = build_db(tmp_path, [open_t, pending, trade(3, -1.0, reason="SL")])
    out = window_metrics(path, make_series(c5m), Mask.none())
    ai = out["ai"]
    assert ai["trades"] == 2 and ai["open_marked"] == 1
    assert ai["total_r"] == pytest.approx(1.0)  # (102-100)/1 - 1
    assert [t["marked"] for t in out["trades"]] == [False, True]  # marked terakhir
    assert ai["exits"] == {"SL": 1, "MARKED_OPEN": 1}


def test_pm_counterfactual_totals_by_action(tmp_path):
    cfs = [Counterfactual(trade_id=1, first_action="CLOSE", first_action_ts=T0, actual_r=0.5, hold_r=-1.0, resolved=True),
           Counterfactual(trade_id=2, first_action="CLOSE", first_action_ts=T0, actual_r=1.0, hold_r=2.0, resolved=True),
           Counterfactual(trade_id=3, first_action="TRAIL", first_action_ts=T0, actual_r=1.0, hold_r=0.0, resolved=True),
           Counterfactual(trade_id=4, first_action="CLOSE", first_action_ts=T0, actual_r=None, hold_r=None, resolved=False)]
    out = window_metrics(build_db(tmp_path, cfs=cfs), make_series(), Mask.none())
    pm = out["pm"]
    assert pm["actual_r"] == pytest.approx(2.5) and pm["hold_r"] == pytest.approx(1.0)
    assert pm["by_action"]["CLOSE"] == {"n": 2, "actual_r": pytest.approx(1.5), "hold_r": pytest.approx(1.0)}
    assert pm["by_action"]["TRAIL"]["n"] == 1


def test_decision_counts_and_guard_rejects(tmp_path):
    ds = [dec(1, T0, "LONG", status="REJECTED", guard_reason="RR kecil"),
          dec(2, T0 + 1, "NO_TRADE"), dec(3, T0 + 2, "HOLD", role="MANAGE"),
          dec(4, T0 + 3, "LONG", role="REENTRY", status="REJECTED", guard_reason="RR kecil")]
    out = window_metrics(build_db(tmp_path, decisions=ds), make_series(), Mask.none())
    assert out["decisions"] == {"ENTRY": {"LONG": 2, "NO_TRADE": 1}, "MANAGE": {"HOLD": 1}}
    assert out["guard_rejects"] == {"RR kecil": 2}


def _audit_series(path_by_candle):
    """1h candle rentang 1 sebagai ATR 2.0 (range 2, tanpa gap); 5m candle datar kecuali `path_by_candle`."""
    c1h = [Candle(T0 + i * H, 100, 101, 99, 100, 1) for i in range(40)]
    c5m = candles(40 * 12, 300)
    for i, (hi, lo) in path_by_candle.items():
        c5m[i] = Candle(c5m[i].time, 100, hi, lo, 100, 1)
    return Series(c5m=c5m, c1h=c1h, c4h=[], c1d=[], funding=[])


def test_no_trade_audit_long_short_outcomes(tmp_path):
    ts = T0 + 30 * H + 305  # b+5, b = awal candle 361; candle 360 = candle tutup terakhir; ATR1h = 2.0 -> SL 2.0, TP 3.0
    k = 360
    series = _audit_series({k + 2: (103.5, 99.9), k + 40: (100.0, 97.5)})
    # LONG: TP (103 >= 103) di k+2 tanpa SL; SHORT: SL (high 103.5 >= 102) di k+2 lebih dulu
    out = window_metrics(build_db(tmp_path, decisions=[dec(1, ts, "NO_TRADE")]), series, Mask.none())
    a = out["no_trade_audit"][0]
    assert a["long"] == "TP" and a["short"] == "SL"
    assert a["up6h_atr"] == pytest.approx(1.75) and a["dn6h_atr"] == pytest.approx(-1.25)


def test_no_trade_audit_enters_at_last_closed_candle_close(tmp_path):
    ts = T0 + 30 * H + 305  # keputusan di b+5: candle 360 tutup di b, candle 361 baru berjalan
    series = _audit_series({})
    series.c5m[360] = Candle(series.c5m[360].time, 100, 100, 100, 100, 1)
    series.c5m[361] = Candle(series.c5m[361].time, 100, 102, 100, 101, 1)
    out = window_metrics(build_db(tmp_path, decisions=[dec(1, ts, "NO_TRADE")]), series, Mask.none())
    # entry = close candle 360 (100); candle 361 ikut jalur ke depan: (102 - 100) / ATR 2.0
    assert out["no_trade_audit"][0]["up6h_atr"] == pytest.approx(1.0)


def test_no_trade_audit_same_candle_counts_sl_and_none(tmp_path):
    ts = T0 + 30 * H + 305
    k = 360
    both = _audit_series({k + 1: (104.0, 97.0)})
    flat = _audit_series({})
    out1 = window_metrics(build_db(tmp_path, decisions=[dec(1, ts, "NO_TRADE")]), both, Mask.none())
    assert out1["no_trade_audit"][0]["long"] == "SL" and out1["no_trade_audit"][0]["short"] == "SL"
    p2 = tmp_path / "x"
    p2.mkdir()
    out2 = window_metrics(build_db(p2, decisions=[dec(1, ts, "NO_TRADE")]), flat, Mask.none())
    a = out2["no_trade_audit"][0]
    assert a["long"] == "NONE" and a["short"] == "NONE" and a["up6h_atr"] == 0.0


def test_zero_trades_gives_none_not_error(tmp_path):
    out = window_metrics(build_db(tmp_path), make_series(), Mask.none())
    for acc in ("ai", "t1"):
        s = out[acc]
        assert s["trades"] == 0 and s["exits"] == {}
        for k in ("win_rate", "avg_r", "total_r", "max_dd_r", "avg_mfe_r", "avg_mae_r"):
            assert s[k] is None
    assert out["pm"] == {"actual_r": 0, "hold_r": 0, "by_action": {}}
    assert combine([out])["ai"]["avg_r"] is None
    assert combine([])["t1"]["trades"] == 0


def test_combine_recomputes_from_all_trades(tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    w1 = window_metrics(build_db(a, [trade(1, 2.0), trade(2, -1.0, reason="SL")],
                                 [dec(1, T0, "NO_TRADE")]), make_series(), Mask.none())
    w2 = window_metrics(build_db(b, [trade(1, -1.0, reason="SL"), trade(2, 1.5),
                                     trade(3, 0.5, account="T1")],
                                 [dec(1, T0, "LONG", status="ACCEPTED")]), make_series(), Mask.none())
    c = combine([w1, w2])
    assert c["ai"]["trades"] == 4 and c["ai"]["avg_r"] == pytest.approx(0.375)  # bukan rata-rata 0.5 dan 0.25
    assert c["ai"]["max_dd_r"] == pytest.approx(2.0)
    assert c["t1"]["trades"] == 1 and c["decisions"]["ENTRY"] == {"NO_TRADE": 1, "LONG": 1}
    assert len(c["trades"]) == 5


def test_open_trade_marked_at_end_ts_not_series_end(tmp_path):
    c5m = candles(600, 300)
    c5m[100] = Candle(c5m[100].time, 100, 104, 100, 101, 1)   # candle terakhir yang tutup <= end_ts
    c5m[101] = Candle(c5m[101].time, 100, 150, 100, 140, 1)   # masa depan: tidak boleh dipakai
    c5m[-1] = Candle(c5m[-1].time, 100, 120, 100, 120, 1)
    open_t = trade(1, None, status="OPEN", closed=None, reason=None, filled=T0 + 600)
    open_t.closed_ts = None
    open_t.risk_usdt = 1.0
    path = build_db(tmp_path, [open_t])
    out = window_metrics(path, make_series(c5m), Mask.none(), end_ts=T0 + 101 * 300)
    t = out["trades"][0]
    assert t["r"] == pytest.approx(1.0) and t["mfe_r"] == pytest.approx(4.0)


def test_marked_r_includes_partial_realized_pnl(tmp_path):
    c5m = candles(600, 300)
    c5m[-1] = Candle(c5m[-1].time, 100, 102, 100, 102, 1)
    open_t = trade(1, None, status="OPEN", closed=None, reason=None, realized_pnl_usdt=5.0)
    open_t.closed_ts = None
    open_t.qty, open_t.qty_open, open_t.risk_usdt = 10, 5, 10.0
    out = window_metrics(build_db(tmp_path, [open_t]), make_series(c5m), Mask.none())
    # (5 + (102-100)*5) / 10 = 1.5
    assert out["trades"][0]["r"] == pytest.approx(1.5)


def test_ai_stats_per_category(tmp_path):
    trades = [trade(1, 1.0), trade(2, -1.0), trade(3, 3.0), trade(4, 5.0, account="T1")]
    trades[2].category = "BREAKOUT"
    m = window_metrics(build_db(tmp_path, trades), make_series(), Mask.none())
    assert set(m["ai_categories"]) == {"FIRST", "BREAKOUT"}
    assert m["ai_categories"]["BREAKOUT"]["trades"] == 1 and m["ai_categories"]["BREAKOUT"]["avg_r"] == 3.0
    both = combine([m, m])["ai_categories"]
    assert both["FIRST"]["trades"] == 4 and both["BREAKOUT"]["total_r"] == 6.0
