"""Laporan HTML replay: angka utama, peringatan, escape, jendela tanpa trade, compare."""
from bot.replay.metrics import combine
from bot.replay.report import render_compare, render_run


def stats(n, avg=0.5):
    if n == 0:
        return {"trades": 0, "win_rate": None, "avg_r": None, "total_r": None, "max_dd_r": None,
                "avg_mfe_r": None, "avg_mae_r": None, "exits": {}, "open_marked": 0}
    return {"trades": n, "win_rate": 0.6, "avg_r": avg, "total_r": avg * n, "max_dd_r": 1.0,
            "avg_mfe_r": 1.2, "avg_mae_r": 0.4, "exits": {"TP": n}, "open_marked": 0}


def trade(side="LONG", r=1.0, reason="alasan AI", account="AI"):
    return {"id": 1, "account": account, "side": side, "category": "FIRST", "marked": False, "fill_price": 100.0,
            "sl_initial": 99.0, "tp_initial": 102.0, "exit_price": 102.0, "filled_ts": 1000, "closed_ts": 2000,
            "exit_reason": "TP", "risk_usdt": 10, "r": r, "mfe_r": 1.0, "mae_r": 0.2, "ai_reason": reason,
            "pm": [{"ts": 1500, "action": "HOLD", "status": "NO_ACTION", "guard_reason": None}]}


def many(n=35):
    return [trade(account=a) for a in ("AI", "T1") for _ in range(n)]


def window(n=0, trades=(), decisions=(), pm=None, audit=()):
    return {"ai": stats(n), "t1": stats(n), "decisions": {"ENTRY": {}, "MANAGE": {}}, "guard_rejects": {},
            "pm": pm or {"actual_r": 0, "hold_r": 0, "by_action": {}}, "no_trade_audit": list(audit),
            "trades": list(trades), "decision_list": list(decisions)}


def decision(ts, action, reason="r"):
    return {"ts": ts, "role": "ENTRY", "trigger": "hourly", "action": action, "status": "NO_ACTION",
            "guard_reason": None, "reason": reason}


META = {"label": "uji-1", "run_id": "r1", "commit": "abc123", "dirty": True, "model": "model-x",
        "settings": {"paper_start_equity": 1000}, "duration_s": 120, "seed": 1, "masked": True,
        "windows": [{"name": "w1", "regime": "trend", "start_real": "2023-01-01", "calls": 5,
                     "prompt_tokens": 100, "completion_tokens": 20, "stopped": "max_calls", "open_at_stop": 1,
                     "mask": {"time_shift": 604800, "price_factor": 1.1}}]}


def run_html(w):
    return render_run(META, {"w1": w}, combine([w]))


def test_run_report_contains_headline_numbers_and_limits():
    w = window(35, many(), [decision(1000, "LONG")])
    html = run_html(w)
    for s in ("uji-1", "model-x", "AI", "T1", "waktu berpikir", "+0.50", "dihentikan: batas panggilan", "dirty"):
        assert s in html
    assert "http://" not in html and "https://" not in html


def test_run_report_warns_under_30_trades():
    assert "kurang dari 30" in run_html(window(5, [trade()]))
    assert "kurang dari 30" not in run_html(window(35, many()))


def test_ai_reason_is_html_escaped():
    w = window(1, [trade(reason="<script>alert(1)</script>")], [decision(1000, "LONG", "<script>x</script>")])
    html = run_html(w)
    assert "&lt;script&gt;" in html and "<script>alert" not in html and "<script>x" not in html


def test_zero_trade_window_renders_dash():
    html = run_html(window(0))
    assert "—" in html and "nan" not in html.lower().replace("finance", "")


def test_compare_lists_hours_with_different_entry_actions():
    a = window(1, [trade("LONG", 1.5)], [decision(1000, "LONG"), decision(4600, "NO_TRADE")])
    b = window(0, [], [decision(1000, "NO_TRADE"), decision(4600, "NO_TRADE")])
    html = render_compare(META, combine([a]), {"w1": a}, {**META, "label": "uji-2"}, combine([b]), {"w1": b})
    assert "uji-2" in html and "LONG +1.50R" in html and "NO_TRADE" in html
    assert html.count("1970-01-01 00:16") == 1  # ts 1000 berbeda; ts 4600 sama, tidak dicantumkan


def test_report_shows_decision_counts_and_guard_rejects():
    w = window(1, [trade()])
    w["decisions"] = {"ENTRY": {"LONG": 3, "NO_TRADE": 2}, "MANAGE": {"HOLD": 4}}
    w["guard_rejects"] = {"RR kecil": 2}
    html = run_html(w)
    assert "ENTRY LONG:3" in html and "ENTRY NO_TRADE:2" in html and "MANAGE HOLD:4" in html
    assert "RR kecil:2" in html and html.count("RR kecil:2") == 2  # jendela + TOTAL


def test_window_status_shows_open_count_when_time_cap_stop():
    meta = {**META, "windows": [{**META["windows"][0], "stopped": None, "open_at_stop": 1}]}
    html = render_run(meta, {"w1": window(1, [trade()])}, combine([window(1, [trade()])]))
    assert "batas waktu, 1 trade T1 terbuka (ditandai pasar)" in html


def test_header_shows_trading_env():
    meta = {**META, "env": {"taker_fee_pct": 0.02, "slippage_pct": 0.05}}
    html = render_run(meta, {"w1": window(0)}, combine([window(0)]))
    assert "taker_fee_pct 0.02" in html and "slippage_pct 0.05" in html


def test_compare_max_dd_color_inverted():
    a, b = window(1, [trade()]), window(1, [trade()])
    b["ai"] = {**b["ai"], "max_dd_r": 2.0}  # DD naik = lebih buruk (merah), a punya 1.0
    html = render_compare(META, combine([a]), {"w1": a}, META, combine([b]), {"w1": b})
    row = next(r for r in html.split("<tr>") if "Max DD (R)" in r and "AI" in r and "w1" in r)
    assert "<td class=\"down\">+1.00" in row


def test_run_report_splits_ai_by_category():
    html = run_html(window(2, [trade(), trade(r=3.0) | {"category": "BREAKOUT"}]))
    part = html[html.index("AI per jalur"):]
    assert "FIRST" in part and "BREAKOUT" in part and "+3.00" in part
