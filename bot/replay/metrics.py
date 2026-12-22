"""Metrik dari database replay: AI vs T1, MFE/MAE, Position Manager, audit NO_TRADE."""
from __future__ import annotations

import bisect
import json
import math
from collections import Counter
from pathlib import Path

from sqlalchemy import select

from bot.db import make_engine, make_session_factory
from bot.engine.runner import N_ATR
from bot.market.indicators import atr_simple
from bot.models import AIDecision, Counterfactual, Trade
from bot.replay.data import Mask, Series

CANDLE = 300
HOUR = 3600
AUDIT_HORIZON = 24 * HOUR
AUDIT_LOOKAHEAD = 6 * HOUR
AUDIT_SL_ATR = 1.0
AUDIT_TP_ATR = 1.5
ACCOUNTS = ("AI", "T1")


def _direction(side: str) -> int:
    return 1 if side == "LONG" else -1


def _excursions(series: Series, times: list[int], side: str, fill: float, risk: float,
                t0: int, t1: int) -> tuple[float | None, float | None]:
    """(MFE, MAE) dalam R dari candle 5m yang tumpang tindih dengan [t0, t1]; keduanya >= 0."""
    if risk <= 0:
        return None, None
    i = bisect.bisect_right(times, t0 - CANDLE)  # candle pertama dengan time + 300 > t0
    j = bisect.bisect_right(times, t1 - 1)       # candle terakhir dengan time < t1 (atau t0 bila sama)
    cs = series.c5m[i:max(j, i + 1)]
    if not cs:
        return 0.0, 0.0
    hi, lo = max(c.high for c in cs), min(c.low for c in cs)
    d = _direction(side)
    fav, adv = (hi - fill, fill - lo) if d > 0 else (fill - lo, hi - fill)
    return max(0.0, fav / risk), max(0.0, adv / risk)


def _stats(trades: list[dict]) -> dict:
    """Statistik satu akun dari trade berurutan (urutan tutup, marked terakhir)."""
    n = len(trades)
    marked = sum(1 for t in trades if t["marked"])
    if n == 0:
        return {"trades": 0, "win_rate": None, "avg_r": None, "total_r": None, "max_dd_r": None,
                "avg_mfe_r": None, "avg_mae_r": None, "exits": {}, "open_marked": 0}
    rs = [t["r"] for t in trades]
    peak = cum = dd = 0.0
    for r in rs:
        cum += r
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    mfe = [t["mfe_r"] for t in trades if t["mfe_r"] is not None]
    mae = [t["mae_r"] for t in trades if t["mae_r"] is not None]
    exits = Counter("MARKED_OPEN" if t["marked"] else (t["exit_reason"] or "?") for t in trades)
    return {"trades": n, "win_rate": sum(1 for r in rs if r > 0) / n, "avg_r": sum(rs) / n,
            "total_r": sum(rs), "max_dd_r": dd,
            "avg_mfe_r": sum(mfe) / len(mfe) if mfe else None,
            "avg_mae_r": sum(mae) / len(mae) if mae else None,
            "exits": dict(exits), "open_marked": marked}


def _pm_summary(rows: list[tuple[str, float, float]]) -> dict:
    by: dict[str, dict] = {}
    for action, actual, hold in rows:
        b = by.setdefault(action, {"n": 0, "actual_r": 0.0, "hold_r": 0.0})
        b["n"] += 1
        b["actual_r"] += actual
        b["hold_r"] += hold
    return {"actual_r": sum(r[1] for r in rows), "hold_r": sum(r[2] for r in rows), "by_action": by}


def _atr_at(series: Series, ts: int) -> float | None:
    times = [c.time for c in series.c1h]
    end = bisect.bisect_right(times, ts - HOUR)
    atr = atr_simple(series.c1h[max(0, end - N_ATR):end], 14)
    v = atr[-1] if atr else None
    return v if v is not None and math.isfinite(v) and v > 0 else None


def _audit_one(series: Series, times: list[int], ts: int) -> dict:
    out = {"ts": ts, "up6h_atr": None, "dn6h_atr": None, "long": None, "short": None}
    # entry = close candle 5m terakhir yang sudah TUTUP (keputusan dicatat di b+5, candle b masih berjalan)
    k = bisect.bisect_right(times, ts - CANDLE) - 1
    atr = _atr_at(series, ts)
    if k < 0 or atr is None:
        return out
    entry = series.c5m[k].close
    nxt = series.c5m[k + 1:]
    horizon = [c for c in nxt if c.time < ts + AUDIT_HORIZON]
    ahead = [c for c in horizon if c.time < ts + AUDIT_LOOKAHEAD]
    if ahead:
        out["up6h_atr"] = (max(c.high for c in ahead) - entry) / atr
        out["dn6h_atr"] = (min(c.low for c in ahead) - entry) / atr
    sl, tp = AUDIT_SL_ATR * atr, AUDIT_TP_ATR * atr
    for key, d in (("long", 1), ("short", -1)):
        res = "NONE"
        for c in horizon:
            hit_sl = c.low <= entry - sl if d > 0 else c.high >= entry + sl
            hit_tp = c.high >= entry + tp if d > 0 else c.low <= entry - tp
            if hit_sl or hit_tp:
                res = "SL" if hit_sl else "TP"  # satu candle kena keduanya: hitung SL
                break
        out[key] = res
    return out


def _by_category(trades: list[dict]) -> dict[str, dict]:
    ai = [t for t in trades if t["account"] == "AI"]
    return {c: _stats([t for t in ai if t["category"] == c]) for c in sorted({t["category"] for t in ai})}


def window_metrics(db_path: Path, series: Series, mask: Mask, end_ts: int | None = None) -> dict:
    """Metrik satu jendela dari database replay. Waktu/harga di daftar keluaran sudah dibuka samarannya.

    `end_ts` (waktu tersamar, = WindowResult.ended_ts): trade OPEN ditandai ke harga candle 5m terakhir yang
    tutup <= end_ts; None = akhir series."""
    ts_off, pf = mask.time_shift, mask.price_factor
    times = [c.time for c in series.c5m]
    if end_ts is None:
        mark_c = series.c5m[-1] if series.c5m else None
    else:
        i = bisect.bisect_right(times, end_ts - CANDLE)  # candle terakhir dengan time + 300 <= end_ts
        mark_c = series.c5m[i - 1] if i else None
    mark_price = mark_c.close if mark_c else None
    mark_end = mark_c.time + CANDLE if mark_c else None
    engine = make_engine(f"sqlite:///{db_path}")
    try:
        with make_session_factory(engine)() as s:
            tr_rows = list(s.scalars(select(Trade).where(Trade.status.in_(("CLOSED", "OPEN")))
                                     .where(Trade.fill_price.is_not(None)).order_by(Trade.id)))
            dec_rows = list(s.scalars(select(AIDecision).order_by(AIDecision.ts, AIDecision.id)))
            cf_rows = list(s.scalars(select(Counterfactual).where(Counterfactual.resolved.is_(True))))
    finally:
        engine.dispose()

    pm_by_trade: dict[int, list[dict]] = {}
    for d in dec_rows:
        if d.role == "MANAGE" and d.trade_id is not None:
            pm_by_trade.setdefault(d.trade_id, []).append(
                {"ts": d.ts - ts_off, "action": d.action, "status": d.status, "guard_reason": d.guard_reason})

    trades: list[dict] = []
    for t in tr_rows:
        risk = abs(t.fill_price - t.sl_initial)
        marked = t.status == "OPEN"
        if marked:
            if mark_price is None or risk <= 0:
                continue
            qty_open = t.qty if t.qty_open is None else t.qty_open
            pnl = (t.realized_pnl_usdt or 0.0) + _direction(t.side) * (mark_price - t.fill_price) * qty_open
            r = pnl / t.risk_usdt if t.risk_usdt else _direction(t.side) * (mark_price - t.fill_price) / risk
            exit_price, closed_ts = None, None
            t1 = mark_end
        else:
            if t.r_multiple is None:
                continue
            r, exit_price, closed_ts, t1 = t.r_multiple, t.exit_price, t.closed_ts, t.closed_ts
        mfe, mae = _excursions(series, times, t.side, t.fill_price, risk, t.filled_ts, t1 or t.filled_ts)
        trades.append({
            "id": t.id, "account": t.account, "side": t.side, "category": t.category, "marked": marked,
            "fill_price": t.fill_price / pf, "sl_initial": t.sl_initial / pf, "tp_initial": t.tp_initial / pf,
            "exit_price": exit_price / pf if exit_price is not None else None,
            "filled_ts": t.filled_ts - ts_off, "closed_ts": closed_ts - ts_off if closed_ts is not None else None,
            "exit_reason": t.exit_reason, "risk_usdt": t.risk_usdt, "r": r, "mfe_r": mfe, "mae_r": mae,
            "ai_reason": t.ai_reason, "pm": pm_by_trade.get(t.id, []),
            "_close_key": (1, 0) if marked else (0, t.closed_ts),
        })
    trades.sort(key=lambda x: (x["_close_key"], x["id"]))
    for x in trades:
        del x["_close_key"]

    decisions = {"ENTRY": Counter(), "MANAGE": Counter()}
    guard = Counter()
    decision_list = []
    audit = []
    for d in dec_rows:
        decisions["MANAGE" if d.role == "MANAGE" else "ENTRY"][d.action] += 1
        if d.status == "REJECTED" and d.guard_reason:
            guard[d.guard_reason] += 1
        reason = ""
        if d.parsed:
            try:
                reason = json.loads(d.parsed).get("reason", "") or ""
            except (ValueError, AttributeError):
                pass
        decision_list.append({"ts": d.ts - ts_off, "role": d.role, "trigger": d.trigger, "action": d.action,
                              "status": d.status, "guard_reason": d.guard_reason, "reason": reason})
        if d.role != "MANAGE" and d.action == "NO_TRADE":
            a = _audit_one(series, times, d.ts)
            a["ts"] = d.ts - ts_off
            audit.append(a)

    return {
        **{acc.lower(): _stats([t for t in trades if t["account"] == acc]) for acc in ACCOUNTS},
        "ai_categories": _by_category(trades),
        "decisions": {k: dict(v) for k, v in decisions.items()},
        "guard_rejects": dict(guard),
        "pm": _pm_summary([(c.first_action, c.actual_r, c.hold_r) for c in cf_rows
                           if c.actual_r is not None and c.hold_r is not None]),
        "no_trade_audit": audit,
        "trades": trades,
        "decision_list": decision_list,
    }


def _merge_counts(dicts: list[dict]) -> dict:
    out: Counter = Counter()
    for d in dicts:
        out.update(d)
    return dict(out)


def combine(per_window: list[dict]) -> dict:
    """Total semua jendela: trade digabung (urutan jendela, lalu urutan tutup), statistik dihitung ulang."""
    trades = [t for w in per_window for t in w["trades"]]
    pm_by: dict[str, dict] = {}
    for w in per_window:
        for action, b in w["pm"]["by_action"].items():
            m = pm_by.setdefault(action, {"n": 0, "actual_r": 0.0, "hold_r": 0.0})
            for k in m:
                m[k] += b[k]
    return {
        **{acc.lower(): _stats([t for t in trades if t["account"] == acc]) for acc in ACCOUNTS},
        "ai_categories": _by_category(trades),
        "decisions": {k: _merge_counts([w["decisions"][k] for w in per_window]) for k in ("ENTRY", "MANAGE")},
        "guard_rejects": _merge_counts([w["guard_rejects"] for w in per_window]),
        "pm": {"actual_r": sum(w["pm"]["actual_r"] for w in per_window),
               "hold_r": sum(w["pm"]["hold_r"] for w in per_window), "by_action": pm_by},
        "no_trade_audit": [a for w in per_window for a in w["no_trade_audit"]],
        "trades": trades,
        "decision_list": [d for w in per_window for d in w["decision_list"]],
    }
