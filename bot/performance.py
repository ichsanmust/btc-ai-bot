"""Performance Tracker: R statistics and the "AI managed vs held" counterfactual."""
import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass

from sqlalchemy import func
from sqlalchemy.orm import Session

from bot import planner_versions
from bot.broker import FeeConfig
from bot.exits import CLOSE_KINDS
from bot.market.types import Candle
from bot.ai.agents import NOT_LLM
from bot.engine.planner import REVIEW_TRADES, SPIKE_CATEGORY, STOP_TOTAL_R, VOLUME_CATEGORY
from bot.models import FOLLOW_CATEGORIES, Account, AIDecision, Counterfactual, PaperPeriod, Trade, TradeEvent

T1_EXPECTED = {"pf": 1.24, "win_rate": 32.2, "trades_per_month": 4.6, "avg_r": 0.165}
# T1-LONG: backtest resmi 2020-01..2025-11, 174 trade (docs/superpowers/specs/2026-12-21-backtest-t1-long-design.md)
T1L_EXPECTED = {"pf": 1.49, "win_rate": 35.1, "trades_per_month": 2.45, "avg_r": 0.335}
TARGET_TRADES = 50  # trade akun AI sebelum rapornya dinilai; AI Perencana memakai REVIEW_TRADES
TP_SL_FIX_TS = 1_798_535_100  # 29 Des 2026 16:05 WIB: sejak ini setiap transaksi MEXC diperiksa untuk SL dan TP
ACTIONS = ("CLOSE_NOW", "PARTIAL_CLOSE", "TIGHTEN_SL", "RELEASE_TP")
PLANNER_ACTIONS = (*ACTIONS, "ADD")  # akun AIP
# Fee API futures MEXC, untuk melihat hasil paper bila order dikirim lewat API
MEXC_TAKER_PCT = 0.08
MEXC_MAKER_PCT = 0.06


def account_flows(session: Session, account: str, period_id: int) -> dict:
    """Paper balance and where it came from this period: inflow = net PnL of winning closes,
    outflow = net loss of losing closes (both already net of fees and funding)."""
    pnls = [(t.realized_pnl_usdt, t.fees_usdt, t.funding_usdt) for t in session.query(Trade).filter(
        Trade.account == account, Trade.period_id == period_id, Trade.status == "CLOSED")]
    balance = session.get(Account, account).balance
    net = sum(p for p, _, _ in pnls)
    return {
        "balance": round(balance, 2),
        "start": round(balance - net, 2),
        "inflow": round(sum(p for p, _, _ in pnls if p > 0), 2),
        "outflow": round(-sum(p for p, _, _ in pnls if p < 0), 2),
        "fees": round(sum(f for _, f, _ in pnls), 2),
        "funding": round(sum(f for _, _, f in pnls), 2),
        "closed": len(pnls),
    }


@dataclass
class Stats:
    trades: int
    win_rate: float
    total_r: float
    avg_r: float
    pf: float | None
    max_dd_r: float


def compute_stats(rs: list[float]) -> Stats:
    n = len(rs)
    if n == 0:
        return Stats(0, 0.0, 0.0, 0.0, None, 0.0)
    gain = sum(r for r in rs if r > 0)
    loss = -sum(r for r in rs if r < 0)
    cum = peak = max_dd = 0.0
    for r in rs:
        cum += r
        peak = max(peak, cum)
        max_dd = min(max_dd, cum - peak)
    return Stats(n, 100.0 * sum(1 for r in rs if r > 0) / n, cum, cum / n,
                 gain / loss if loss > 0 else None, max_dd)


def mexc_r(trade: Trade, events: Sequence[TradeEvent]) -> float | None:
    """R of a closed trade with its fees replaced by MEXC's, rebuilt from its events (prices already carry slippage).
    Maker: a filled LIMIT entry and a TP exit; everything else is taker. None when the events are incomplete."""
    d = 1 if trade.side == "LONG" else -1
    by_kind: dict[str, list[tuple[float, float]]] = {"FILLED": [], "ADDED": [], "PARTIAL": [], "CLOSE": []}
    close_kind = None
    for e in events:
        kind = "CLOSE" if e.kind in CLOSE_KINDS else e.kind
        if kind not in by_kind:
            continue
        if e.price is None:
            return None
        qty = 0.0  # entry pertama dan penutupan: dihitung dari ukuran posisi
        if kind in ("ADDED", "PARTIAL"):
            try:
                qty = float(json.loads(e.detail)["qty"])
            except (TypeError, ValueError, KeyError):
                return None
        if kind == "CLOSE":
            close_kind = e.kind
        by_kind[kind].append((e.price, qty))
    if len(by_kind["FILLED"]) != 1 or len(by_kind["CLOSE"]) != 1 or not trade.risk_usdt:
        return None
    added, partial = by_kind["ADDED"], by_kind["PARTIAL"]
    first_qty = trade.qty - sum(q for _, q in added)  # trade.qty sudah termasuk tambahan
    entry_pct = MEXC_MAKER_PCT if trade.order_type == "LIMIT" else MEXC_TAKER_PCT
    entries = [(by_kind["FILLED"][0][0], first_qty, entry_pct), *((p, q, MEXC_TAKER_PCT) for p, q in added)]
    exit_pct = MEXC_MAKER_PCT if close_kind == "TP" else MEXC_TAKER_PCT
    exits = [(p, q, MEXC_TAKER_PCT) for p, q in partial]
    exits.append((by_kind["CLOSE"][0][0], trade.qty - sum(q for _, q in partial), exit_pct))
    gross = d * (sum(p * q for p, q, _ in exits) - sum(p * q for p, q, _ in entries))
    fees = sum(p * q * pct / 100 for p, q, pct in entries + exits)
    return (gross - fees - trade.funding_usdt) / trade.risk_usdt


def _mexc_rs(session: Session, trades: list[Trade]) -> list[float]:
    """mexc_r of every trade whose events are complete, from one query for all their events."""
    events: dict[int, list[TradeEvent]] = {}
    q = session.query(TradeEvent).filter(TradeEvent.trade_id.in_([t.id for t in trades]))
    for e in q.order_by(TradeEvent.ts, TradeEvent.id):
        events.setdefault(e.trade_id, []).append(e)
    rs = (mexc_r(t, events.get(t.id, [])) for t in trades)
    return [r for r in rs if r is not None]


def _avg(rs: list[float]) -> float | None:
    return sum(rs) / len(rs) if rs else None


def hold_exit(side: str, fill_price: float, qty: float, risk_usdt: float, sl: float, tp: float,
              start_ts: int, deadline_ts: int, candles_1m: list[Candle], fees: FeeConfig,
              order_type: str, filled_ts: int | None = None,
              funding: Sequence[tuple[int, float]] = ()) -> tuple[float, int] | None:
    """(R, exit ts) if the position had simply been left alone from start_ts (SL first on ties). `funding`: (settle ts, rate);
    those after filled_ts and before the exit are paid, at the entry price when settled before start_ts. The 1m candle containing start_ts counts; the entry fee is maker for a LIMIT fill, else taker."""
    d = 1 if side == "LONG" else -1
    slip = fees.slippage_pct / 100
    entry_fee = qty * fill_price * (fees.maker_pct if order_type == "LIMIT" else fees.taker_pct) / 100
    opened = start_ts if filled_ts is None else filled_ts
    due = sorted(f for f in funding if f[0] >= opened)
    paid = 0.0
    for c in sorted(candles_1m, key=lambda x: x.time):
        if c.time + 60 <= start_ts:
            continue
        while due and due[0][0] <= c.time:
            ts, rate = due.pop(0)
            paid += d * rate * qty * (fill_price if ts < start_ts else c.open)
        worst, best = (c.low, c.high) if d == 1 else (c.high, c.low)
        if d * (worst - sl) <= 0:
            exit_p, fee_pct = sl * (1 - d * slip), fees.taker_pct
        elif d * (best - tp) >= 0:
            exit_p, fee_pct = tp, fees.maker_pct
        elif c.time + 60 >= deadline_ts:
            exit_p, fee_pct = c.close * (1 - d * slip), fees.taker_pct
        else:
            continue
        net = d * (exit_p - fill_price) * qty - entry_fee - qty * exit_p * fee_pct / 100 - paid
        return net / risk_usdt, c.time + 60
    return None


def simulate_hold(*args, **kwargs) -> float | None:
    """The R of hold_exit."""
    out = hold_exit(*args, **kwargs)
    return None if out is None else out[0]


def _first_position(session: Session, t: Trade) -> tuple[float, float]:
    """(price, size) of the first fill: what "hold" would have kept when the position was added to later."""
    if t.base_price is None:
        return t.fill_price, t.qty
    added = session.query(TradeEvent.detail).filter(TradeEvent.trade_id == t.id, TradeEvent.kind == "ADDED")
    return t.base_price, t.qty - sum(float(json.loads(detail)["qty"]) for detail, in added)


async def resolve_counterfactuals(session: Session, fetch_1m: Callable[[int, int], Awaitable[list[Candle]]],
                                  fees: FeeConfig, now: int,
                                  fetch_funding: Callable[[int, int], Awaitable[list[tuple[int, float]]]] | None = None,
                                  ) -> int:
    rows = (session.query(Counterfactual, Trade).join(Trade, Trade.id == Counterfactual.trade_id)
            .filter(Counterfactual.resolved.is_(False), Trade.status == "CLOSED").all())
    done = 0
    for cf, t in rows:
        if t.deadline_ts is None or t.fill_price is None:
            continue
        candles = await fetch_1m(cf.first_action_ts - cf.first_action_ts % 60, min(now, t.deadline_ts + 60))
        funding = [] if fetch_funding is None else await fetch_funding(t.filled_ts - 1, min(now, t.deadline_ts))
        price, qty = _first_position(session, t)
        hold_r = simulate_hold(t.side, price, qty, t.risk_usdt, t.sl_initial, t.tp_initial,
                               cf.first_action_ts, t.deadline_ts, candles, fees, t.order_type,
                               t.filled_ts, funding)
        if hold_r is None:
            continue
        cf.actual_r = t.r_multiple
        cf.hold_r = hold_r
        cf.resolved = True
        done += 1
    session.commit()
    return done


def _closed(session: Session, period_id: int | None) -> list[Trade]:
    q = session.query(Trade).filter(Trade.status == "CLOSED", Trade.r_multiple.isnot(None))
    if period_id is not None:
        q = q.filter(Trade.period_id == period_id)
    return q.order_by(Trade.closed_ts, Trade.id).all()


def _curve(trades: list[Trade]) -> list[list[float]]:
    cum, out = 0.0, []
    for t in trades:
        cum += t.r_multiple
        out.append([t.closed_ts, cum])
    return out


def _delta(rows: list[Counterfactual]) -> dict:
    actual = sum(r.actual_r for r in rows)
    hold = sum(r.hold_r for r in rows)
    return {"trades": len(rows), "actual_r": actual, "hold_r": hold, "delta_r": actual - hold}


def _manage_vs_hold(session: Session, period_id: int | None, account: str = "AI", actions: Sequence[str] = ACTIONS) -> dict:
    q = (session.query(Counterfactual).join(Trade, Trade.id == Counterfactual.trade_id)
         .filter(Counterfactual.resolved.is_(True), Trade.account == account,
                 func.coalesce(Trade.exit_reason, "").notin_(("MANUAL", "SPIKE_FLIP", "PERIOD_END"))))  # bukan Position Manager yang menutup
    if period_id is not None:
        q = q.filter(Trade.period_id == period_id)
    rows = q.all()
    return {"total": _delta(rows),
            "by_action": {a: _delta([r for r in rows if r.first_action == a]) for a in actions}}


def period_bounds(session: Session, period_id: int | None) -> tuple[int | None, int | None]:
    """(start, end) of a paper period; None = open."""
    if period_id is None:
        return None, None
    nxt = (session.query(PaperPeriod.started_ts).filter(PaperPeriod.id > period_id)
           .order_by(PaperPeriod.id).first())
    return session.get(PaperPeriod, period_id).started_ts, nxt[0] if nxt is not None else None


def _llm(session: Session, period_id: int | None, closed: int, account: str = "AI") -> dict:
    q = session.query(func.count(), func.sum(AIDecision.prompt_tokens), func.sum(AIDecision.completion_tokens)
                      ).filter(AIDecision.account == account, AIDecision.model.notin_(NOT_LLM))  # tanpa memuat prompt
    start, end = period_bounds(session, period_id)
    if start is not None:
        q = q.filter(AIDecision.ts >= start)
    if end is not None:
        q = q.filter(AIDecision.ts < end)
    calls, prompt, completion = q.one()
    prompt, completion = int(prompt or 0), int(completion or 0)
    return {"calls": calls, "prompt_tokens": prompt, "completion_tokens": completion,
            "tokens_per_closed_trade": (prompt + completion) / closed if closed else None}


def _report(session: Session, trades: list[Trade], target: int) -> dict:
    """How an AI account did, judged by its own closed trades. T1 and T1-LONG are only shown in the statistics."""
    st = compute_stats([t.r_multiple for t in trades])
    rs = _mexc_rs(session, trades)
    avg = _avg(rs)
    verdict = "few" if st.trades < target else "no_fee" if avg is None else "continue" if avg > 0 else "not_yet"
    return {"verdict": verdict, "trades": st.trades, "target_trades": target, "avg_r_mexc": avg, "mexc_trades": len(rs),
            "total_r": st.total_r, "max_dd_r": st.max_dd_r,
            "before_fix": sum(t.closed_ts < TP_SL_FIX_TS for t in trades)}


def _planner_report(session: Session) -> dict:
    """The running version, like the limits it is judged by. It must also beat the AI account over the same dates: the
    AI trades opened since the first one of this version. `versions`: every version, newest first."""
    trades, starts = _closed(session, None), planner_versions.starts(session)
    by_version = {x: [] for x in starts}
    for t in trades:
        if t.account == "AIP":
            by_version[planner_versions.start_at(starts, t.created_ts)].append(t)
    everything, number = by_version[starts[-1]], len(starts)
    mine = [t for t in everything if t.category not in FOLLOW_CATEGORIES]  # skenario AI; yang dibuka kode dinilai sendiri
    start = min((t.created_ts for t in mine), default=None)
    peers = [] if start is None else [t for t in trades if t.account == "AI" and t.created_ts >= start]
    peer_rs = _mexc_rs(session, peers)
    rep, peer = _report(session, mine, REVIEW_TRADES), _avg(peer_rs)
    rep["total_r"] = compute_stats([t.r_multiple for t in everything]).total_r  # batas berhenti menghitung semuanya
    if rep["total_r"] <= STOP_TOTAL_R:
        rep["verdict"] = "stopped"
    elif rep["verdict"] == "continue" and peer is None:
        rep["verdict"] = "no_peer"
    elif rep["verdict"] == "continue" and rep["avg_r_mexc"] <= peer:
        rep["verdict"] = "not_yet"
    versions = [_version(session, i, x, by_version[x]) for i, x in enumerate(starts, 1)][::-1]
    return rep | {"new_prompt": _new_prompt(session, mine) if number == 1 else None,  # versi berikutnya sudah baru semua
                  "peer_avg_r_mexc": peer, "peer_trades": len(peer_rs),
                  **{name: _followed(session, everything, category) for name, category in
                     (("spike", SPIKE_CATEGORY), ("volume", VOLUME_CATEGORY))}, "stop_r": STOP_TOTAL_R,
                  "version": number, "since": starts[-1] or None, "versions": versions}


def _followed(session: Session, trades: list[Trade], category: str) -> dict:
    """Trades the code opened by itself, judged apart from the scenarios."""
    mine = [t for t in trades if t.category == category]
    return {"trades": len(mine), "avg_r_mexc": _avg(_mexc_rs(session, mine))}


def _version(session: Session, number: int, start: int, trades: list[Trade]) -> dict:
    """One row of the results per version: all its trades, scenarios and spikes together."""
    st = compute_stats([t.r_multiple for t in trades])
    return {"number": number, "started_ts": start or min((t.created_ts for t in trades), default=None),
            "trades": st.trades, "win_rate": st.win_rate, "total_r": st.total_r, "avg_r_mexc": _avg(_mexc_rs(session, trades))}


NEW_PROMPT_MARK = "recent_by_side"  # hanya ada di instruksi rencana sejak 30 Des 2026


def _new_prompt(session: Session, mine: list[Trade]) -> dict:
    """The trades planned with the range_24h instructions (30 Des 2026), judged apart from the older ones."""
    ids = {i for i, in session.query(AIDecision.id).filter(
        AIDecision.id.in_([t.entry_decision_id for t in mine if t.entry_decision_id]),
        AIDecision.prompt.contains(NEW_PROMPT_MARK, autoescape=True))}
    new = [t for t in mine if t.entry_decision_id in ids]
    return {"trades": len(new), "avg_r_mexc": _avg(_mexc_rs(session, new))}


def _planner(session: Session, period_id: int | None, closed: int) -> dict:
    """The AI Perencana cards."""
    return {"manage_vs_hold": _manage_vs_hold(session, period_id, "AIP", PLANNER_ACTIONS),
            "llm": _llm(session, period_id, closed, "AIP"), "report": _planner_report(session)}


def performance_summary(session: Session, period_id: int | None) -> dict:
    trades = _closed(session, period_id)
    ai = [t for t in trades if t.account == "AI"]
    aip = [t for t in trades if t.account == "AIP"]
    t1 = [t for t in trades if t.account == "T1"]
    t1l = [t for t in trades if t.account == "T1L"]

    def stats(ts: list[Trade]) -> dict:
        return asdict(compute_stats([t.r_multiple for t in ts]))

    st = {"AI": stats(ai),
          **{f"AI_{c}": stats([t for t in ai if t.category == c]) for c in ("FIRST", "REENTRY")},
          "AIP": stats(aip), "T1": stats(t1), "T1L": stats(t1l)}
    report = _report(session, ai, TARGET_TRADES)
    st["AI"]["avg_r_mexc"], st["AIP"]["avg_r_mexc"] = report["avg_r_mexc"], _avg(_mexc_rs(session, aip))
    return {
        "stats": st,
        "equity_curve": {"AI": _curve(ai), "AIP": _curve(aip), "T1": _curve(t1), "T1L": _curve(t1l)},
        "manage_vs_hold": _manage_vs_hold(session, period_id),
        "llm": _llm(session, period_id, len(ai)),
        "planner": _planner(session, period_id, len(aip)),
        "report": report,
        "t1_expected": T1_EXPECTED,
        "t1l_expected": T1L_EXPECTED,
    }
