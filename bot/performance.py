"""Performance Tracker: R statistics and the "AI managed vs held" counterfactual."""
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass

from sqlalchemy import func
from sqlalchemy.orm import Session

from bot.broker import FeeConfig
from bot.market.types import Candle
from bot.ai.agents import NOT_LLM
from bot.models import Account, AIDecision, Counterfactual, PaperPeriod, Trade

T1_EXPECTED = {"pf": 1.24, "win_rate": 32.2, "trades_per_month": 4.6, "avg_r": 0.165}
# T1-LONG: backtest resmi 2020-01..2025-11, 174 trade (docs/superpowers/specs/2026-12-21-backtest-t1-long-design.md)
T1L_EXPECTED = {"pf": 1.49, "win_rate": 35.1, "trades_per_month": 2.45, "avg_r": 0.335}
TARGET_TRADES = 50
TARGET_PF = 1.2
COMPARE_MIN_TRADES = 20  # AI dan T1 baru dibandingkan setelah masing-masing punya sebanyak ini
ACTIONS = ("CLOSE_NOW", "PARTIAL_CLOSE", "TIGHTEN_SL", "RELEASE_TP")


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


def simulate_hold(side: str, fill_price: float, qty: float, risk_usdt: float, sl: float, tp: float,
                  start_ts: int, deadline_ts: int, candles_1m: list[Candle], fees: FeeConfig,
                  order_type: str, filled_ts: int | None = None,
                  funding: Sequence[tuple[int, float]] = ()) -> float | None:
    """R if the position had simply been left alone from start_ts (SL first on ties). `funding`: (settle ts, rate);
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
        return net / risk_usdt
    return None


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
        hold_r = simulate_hold(t.side, t.fill_price, t.qty, t.risk_usdt, t.sl_initial, t.tp_initial,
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


def _manage_vs_hold(session: Session, period_id: int | None) -> dict:
    q = (session.query(Counterfactual).join(Trade, Trade.id == Counterfactual.trade_id)
         .filter(Counterfactual.resolved.is_(True),
                 func.coalesce(Trade.exit_reason, "") != "MANUAL"))  # hasilnya ditentukan pemilik, bukan Position Manager
    if period_id is not None:
        q = q.filter(Trade.period_id == period_id)
    rows = q.all()
    return {"total": _delta(rows),
            "by_action": {a: _delta([r for r in rows if r.first_action == a]) for a in ACTIONS}}


def period_bounds(session: Session, period_id: int | None) -> tuple[int | None, int | None]:
    """(start, end) of a paper period; None = open."""
    if period_id is None:
        return None, None
    nxt = (session.query(PaperPeriod.started_ts).filter(PaperPeriod.id > period_id)
           .order_by(PaperPeriod.id).first())
    return session.get(PaperPeriod, period_id).started_ts, nxt[0] if nxt is not None else None


def _llm(session: Session, period_id: int | None, ai_closed: int) -> dict:
    q = session.query(func.count(), func.sum(AIDecision.prompt_tokens), func.sum(AIDecision.completion_tokens)
                      ).filter(AIDecision.account == "AI", AIDecision.model.notin_(NOT_LLM))  # tanpa memuat prompt
    start, end = period_bounds(session, period_id)
    if start is not None:
        q = q.filter(AIDecision.ts >= start)
    if end is not None:
        q = q.filter(AIDecision.ts < end)
    calls, prompt, completion = q.one()
    prompt, completion = int(prompt or 0), int(completion or 0)
    return {"calls": calls, "prompt_tokens": prompt, "completion_tokens": completion,
            "tokens_per_closed_trade": (prompt + completion) / ai_closed if ai_closed else None}


def performance_summary(session: Session, period_id: int | None) -> dict:
    trades = _closed(session, period_id)
    ai = [t for t in trades if t.account == "AI"]
    t1 = [t for t in trades if t.account == "T1"]
    t1l = [t for t in trades if t.account == "T1L"]

    def stats(ts: list[Trade]) -> dict:
        return asdict(compute_stats([t.r_multiple for t in ts]))

    st = {"AI": stats(ai),
          **{f"AI_{c}": stats([t for t in ai if t.category == c]) for c in ("FIRST", "REENTRY")},
          "T1": stats(t1), "T1L": stats(t1l)}
    ai_pf, t1_pf = st["AI"]["pf"], st["T1"]["pf"]
    return {
        "stats": st,
        "equity_curve": {"AI": _curve(ai), "T1": _curve(t1), "T1L": _curve(t1l)},
        "manage_vs_hold": _manage_vs_hold(session, period_id),
        "llm": _llm(session, period_id, len(ai)),
        "progress": {"ai_trades": len(ai), "target_trades": TARGET_TRADES, "ai_pf": ai_pf,
                     "target_pf": TARGET_PF,
                     "t1_trades": len(t1), "compare_min": COMPARE_MIN_TRADES,
                     "beats_t1": None if ai_pf is None or t1_pf is None or min(len(ai), len(t1)) < COMPARE_MIN_TRADES
                     else ai_pf > t1_pf},
        "t1_expected": T1_EXPECTED,
        "t1l_expected": T1L_EXPECTED,
    }
