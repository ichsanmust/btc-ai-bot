"""Rapor keputusan AI Perencana: what its discarded scenarios would have done, a baseline without AI, and which rallies
and crashes it caught. Only reads trades and scenarios; writes report_trades and report_moves.
Desain: docs/superpowers/specs/2026-12-29-rapor-keputusan-design.md"""
from __future__ import annotations

import asyncio
import logging
from bisect import bisect_left
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from bot.broker import FeeConfig
from bot.engine.ai_runner import _guard_text
from bot.engine.planner import ENTRY_SLIP_ATR, TARGET_RR_MARGIN, account_settings
from bot.engine.scenario import (
    ARMED, CANDLE_S, ENTERED, EXPIRED, INVALID, LIVE, REJECTED, SCENARIO_TTL_S, WAITING, Scenario, beyond, on_missed_minute,
)
from bot.engine.spike import COOLDOWN_S, N_15M, MOVE_BARS, spike_signal
from bot.market.indicators import atr_simple
from bot.market.types import Candle
from bot.models import AIDecision, PlanScenario, ReportMove, ReportTrade, Trade
from bot.performance import MEXC_MAKER_PCT, MEXC_TAKER_PCT, compute_stats, hold_exit
from bot.risk_guard import check_plan_entry, check_scenario
from bot.settings_store import BotSettings, get_state, load_settings, set_state

log = logging.getLogger(__name__)

H = 3600
DAY = 86400
WATCH_S = 4 * H         # skenario yang dibuang dipantau selama ini sejak ditulis atau terakhir diteruskan
MOVE_WAIT_S = 4 * H     # rally atau crash dinilai selama ini setelah terdeteksi
SLOW_MOVE_PCT = 4.0     # gerak dalam 24 jam yang dihitung rally atau crash
SLOW_BARS = DAY // CANDLE_S
MIN_RESULTS = 20        # hasil per kelompok sebelum disimpulkan
MOVES_SHOWN = 10
SPAN_S = 6 * DAY        # candle 1 menit paling banyak sekali jalan
LOST_S = 2 * DAY        # sesudah batas waktunya lewat selama ini tanpa candle, hasilnya tidak dicari lagi
HISTORY_S = 28 * DAY    # MEXC menyimpan candle 1 menit sekitar 30 hari
STATE = "decision_report"  # bot_state: {"baseline": ts, "moves": ts}, sudah dihitung sampai sini

# Pembanding tanpa AI, dalam ATR 1 jam dari support atau resistance
SWING_BARS = 48
SWING_SIDE = 2
ZONE_HALF_ATR = 0.25
CONFIRM_ATR = 0.5
INVALID_ATR = 0.5
SL_ATR = 0.75

SKIPPED, BASELINE = "SKIPPED", "BASELINE"  # ENTERED: skenario yang jadi trade
PENDING = "PENDING"  # candle-nya belum cukup

Fetch = Callable[[str, int, int], Awaitable[list[Candle]]]
FetchFunding = Callable[[int, int], Awaitable[list[tuple[int, float]]]]


@dataclass(frozen=True)
class Rules:
    """What the live account would use right now."""
    settings: BotSettings
    fees: FeeConfig  # fee simulasi: untuk syarat R:R, sama dengan akun AIP
    mmr: float
    liq_buffer_pct: float

    @property
    def mexc(self) -> FeeConfig:
        return FeeConfig(MEXC_TAKER_PCT, MEXC_MAKER_PCT, self.fees.slippage_pct)


@dataclass
class Tape:
    """Closed candles, oldest first."""
    m1: list[Candle]
    m15: list[Candle] = field(default_factory=list)
    h1: list[Candle] = field(default_factory=list)
    funding: list[tuple[int, float]] = field(default_factory=list)

    def __post_init__(self):
        self._t1, self._t15, self._th = ([c.time for c in x] for x in (self.m1, self.m15, self.h1))

    @property
    def end(self) -> int:
        return self.m1[-1].time + 60 if self.m1 else 0

    def minutes(self, start: int) -> list[Candle]:
        """From the minute that contains `start`; empty when the candles of that moment are gone."""
        i = bisect_left(self._t1, start // 60 * 60)
        return self.m1[i:] if i < len(self.m1) and self._t1[i] - start <= CANDLE_S else []

    def close_at(self, ts: int) -> float | None:
        """Price at `ts`, a minute boundary."""
        i = bisect_left(self._t1, ts - 60)
        return self.m1[i].close if i < len(self.m1) and self._t1[i] == ts - 60 else None

    def closed_15m(self, ts: int, n: int) -> list[Candle]:
        i = bisect_left(self._t15, ts - CANDLE_S + 1)
        return self.m15[max(0, i - n):i]

    def closed_1h(self, ts: int, n: int) -> list[Candle]:
        i = bisect_left(self._th, ts - H + 1)
        return self.h1[max(0, i - n):i]

    def atr(self, ts: int) -> float | None:
        out = atr_simple(self.closed_1h(ts, 30), 14)
        return out[-1] if out else None


# ---- one simulated position ----------------------------------------------------------
def hold(side: str, fill: float, sl: float, tp: float, start: int, hours: int, tape: Tape,
         fees: FeeConfig) -> tuple[float, int] | None:
    """(R, exit ts) of a market entry left alone until SL, TP or the time limit. None: not finished in these candles."""
    return hold_exit(side, fill, 1.0, abs(fill - sl), sl, tp, start, start + hours * H, tape.minutes(start), fees,
                     "MARKET", start, tape.funding)


def _entry(side: str, price: float, sl: float, tp: float, fees: FeeConfig) -> float | None:
    """Fill price, or None when the price is not between SL and TP."""
    fill = price * (1 + (1 if side == "LONG" else -1) * fees.slippage_pct / 100)
    return fill if beyond(side, fill, sl) and beyond(side, tp, fill) else None


# ---- scenarios of the AI ------------------------------------------------------------------
def watch(sc: Scenario, start: int, state: str, until: int, tape: Tape) -> tuple[str, int, float]:
    """The live rules on the 1m candles from `start`: (ENTERED, 15m close, price), or how it ended without an entry."""
    w = Scenario(sc.side, sc.zone_low, sc.zone_high, sc.confirm_price, sc.stop_loss, sc.take_profit, sc.invalid_price,
                 ts=start, renewed_ts=until - SCENARIO_TTL_S, state=state, touched_ts=start if state == ARMED else None)
    for c in tape.minutes(start):
        end = c.time + 60
        if on_missed_minute(w, c, 0) in (INVALID, EXPIRED):
            return w.state, end, c.close
        if (end % CANDLE_S == 0 and end > start and w.state == ARMED and w.touched_ts < end
                and beyond(w.side, c.close, w.confirm_price)):
            return ENTERED, end, c.close
    return PENDING, tape.end, 0.0


def judge_scenario(row: PlanScenario, trade: Trade | None, tape: Tape, rules: Rules, now: int) -> ReportTrade | None:
    """The report row of one ended scenario, None when it cannot be known yet. `now`: the end of the candles asked for."""
    hours = rules.settings.max_hold_hours
    out = ReportTrade(source=SKIPPED, scenario_id=row.id, side=row.side, ts=row.ended_ts, stop_loss=row.stop_loss,
                      take_profit=row.take_profit)
    if row.state == ENTERED and trade is not None and trade.filled_ts is not None:
        out.source, out.stop_loss, out.take_profit = ENTERED, trade.sl_initial, trade.tp_initial
        start, fill, hours = trade.filled_ts, trade.base_price or trade.fill_price, trade.max_hold_hours
    else:
        if row.state == INVALID:
            out.note = "harga batal tertembus"
            return out
        until = row.renewed_ts + WATCH_S
        if row.state == REJECTED and row.ended_ts > row.ts:  # ditolak saat konfirmasi: harganya sudah pasti
            start = row.ended_ts // CANDLE_S * CANDLE_S
            price = tape.close_at(start)
            kind = PENDING if price is None else ENTERED
        else:
            kind, start, price = watch(row, row.ended_ts, ARMED if row.touched_ts else WAITING, until, tape)
        if kind == PENDING:
            if now < max(until, row.ended_ts) + LOST_S:
                return None
            out.note = "candle tidak tersedia"
            return out
        if kind != ENTERED:
            out.note = "harga batal tertembus" if kind == INVALID else "tidak terkonfirmasi"
            return out
        fill = _entry(row.side, price, row.stop_loss, row.take_profit, rules.fees)
        if fill is None:
            out.note = "harga masuk di luar SL dan TP"
            return out
    result = hold(row.side, fill, out.stop_loss, out.take_profit, start, hours, tape, rules.mexc)
    if result is None:
        if now < start + hours * H + LOST_S:
            return None
        out.note = "candle tidak tersedia"
        return out
    out.entry_ts, out.entry_price, (out.r, out.exit_ts) = start, fill, result
    return out


# ---- baseline without AI -----------------------------------------------------------------
def levels(h1: list[Candle], price: float) -> tuple[float | None, float | None]:
    """Nearest (support below, resistance above) the price: 1h swings and yesterday's low and high."""
    bars, k = h1[-SWING_BARS:], SWING_SIDE
    lows, highs = [], []
    for i in range(k, len(bars) - k):
        around = bars[i - k:i] + bars[i + 1:i + k + 1]
        if all(bars[i].low < b.low for b in around):
            lows.append(bars[i].low)
        if all(bars[i].high > b.high for b in around):
            highs.append(bars[i].high)
    if h1:
        today = (h1[-1].time + H) // DAY * DAY
        prev = [c for c in h1 if today - DAY <= c.time < today]
        if len(prev) == 24:
            lows.append(min(c.low for c in prev))
            highs.append(max(c.high for c in prev))
    return max((x for x in lows if x < price), default=None), min((x for x in highs if x > price), default=None)


def plan_without_ai(tape: Tape, ts: int, price: float, rules: Rules) -> list[Scenario]:
    atr = tape.atr(ts)
    if not atr:
        return []
    fees, target = rules.fees, rules.settings.min_rr + TARGET_RR_MARGIN
    taker, out = (fees.taker_pct + fees.slippage_pct) / 100, []
    for side, level in zip(("LONG", "SHORT"), levels(tape.closed_1h(ts, SWING_BARS + 24), price)):
        if level is None:
            continue
        d = 1 if side == "LONG" else -1
        confirm, sl = level + d * CONFIRM_ATR * atr, level - d * SL_ATR * atr
        # rumus yang sama dengan target_net_rr dan tp_extra_dist di prompt AI (PlannerRunner._risk_rules)
        extra = confirm * (2 * target * taker + taker + fees.maker_pct / 100) + ENTRY_SLIP_ATR * atr * (target + 1)
        sc = Scenario(side, level - ZONE_HALF_ATR * atr, level + ZONE_HALF_ATR * atr, confirm, sl,
                      confirm + d * (target * abs(confirm - sl) + extra), level - d * INVALID_ATR * atr,
                      ts=ts, renewed_ts=ts)
        if check_scenario(sc, price, atr, rules.settings, fees) is None:
            out.append(sc)
    return out


def run_baseline(cursor: int, tape: Tape, rules: Rules) -> tuple[list[ReportTrade], int]:
    """Finished baseline trades from `cursor`, an hour boundary with nothing pending, and the next such boundary.
    An unfinished trade leaves the cursor before its plan, so the next run finds the same trade again."""
    done: list[ReportTrade] = []
    live: list[Scenario] = []
    at = cursor
    candles, i = tape.m1[bisect_left(tape._t1, cursor):], 0
    while i < len(candles):
        c = candles[i]
        if c.time % H == 0 and not any(sc.state == ARMED for sc in live):
            cursor, live = c.time, plan_without_ai(tape, c.time, c.open, rules)
        at, i = c.time + 60, i + 1
        entered = None
        for sc in live:
            on_missed_minute(sc, c, 0)
            if (entered is None and at % CANDLE_S == 0 and sc.state == ARMED and sc.touched_ts < at
                    and beyond(sc.side, c.close, sc.confirm_price)):
                entered = sc
        live = [sc for sc in live if sc.state in LIVE]
        if entered is None:
            continue
        atr = tape.atr(at)
        ok = atr and check_plan_entry(entered, c.close, atr, rules.settings.paper_start_equity, rules.settings, rules.mmr,
                                      rules.liq_buffer_pct, rules.fees).ok
        fill = _entry(entered.side, c.close, entered.stop_loss, entered.take_profit, rules.fees) if ok else None
        if fill is None:
            live = [sc for sc in live if sc is not entered]
            continue
        result = hold(entered.side, fill, entered.stop_loss, entered.take_profit, at, rules.settings.max_hold_hours, tape,
                      rules.mexc)
        if result is None:
            return done, cursor
        r, exit_ts = result
        done.append(ReportTrade(source=BASELINE, side=entered.side, ts=entered.ts, entry_ts=at, entry_price=fill,
                                stop_loss=entered.stop_loss, take_profit=entered.take_profit, exit_ts=exit_ts, r=r))
        cursor, live = -(-exit_ts // H) * H, []
        while i < len(candles) and candles[i].time < cursor:
            i += 1
    return done, cursor


# ---- rallies and crashes -------------------------------------------------------------------
@dataclass(frozen=True)
class Move:
    ts: int  # candle 15 menit yang mendeteksinya tutup
    start_ts: int  # titik terendah atau tertinggi asal geraknya
    side: str  # LONG: rally, SHORT: crash
    pct: float


def _from_extreme(bars: list[Candle], side: str) -> tuple[float, int, bool]:
    """(% to the last close, candle time) from the lowest low (LONG) or the highest high (SHORT), and whether the last
    close is the furthest one since: the move is still running."""
    if side == "LONG":
        i = min(range(len(bars)), key=lambda k: bars[k].low)
        origin, running = bars[i].low, bars[-1].close >= max(c.close for c in bars[i:])
    else:
        i = max(range(len(bars)), key=lambda k: bars[k].high)
        origin, running = bars[i].high, bars[-1].close <= min(c.close for c in bars[i:])
    return 100 * (bars[-1].close / origin - 1), bars[i].time, running


def find_moves(after: int, until: int, tape: Tape, last: dict[str, int], since: int) -> list[Move]:
    """Moves detected at a 15m close in (after, until]. `last`: newest known detection per side. A move that began
    before `since`, when AI Perencana was switched on, does not count."""
    out, last = [], dict(last)
    for t in range(after // CANDLE_S * CANDLE_S + CANDLE_S, until + 1, CANDLE_S):
        bars = tape.closed_15m(t, N_15M)
        if not bars or bars[-1].time != t - CANDLE_S:
            continue
        spike, found = spike_signal(bars, tape.closed_1h(t, 30), t), []
        for side in ("LONG", "SHORT"):
            gap = t - last.get(side, 0)
            if spike is not None and spike.side == ("UP" if side == "LONG" else "DOWN") and gap >= COOLDOWN_S:
                pct, start, _ = _from_extreme(bars[-MOVE_BARS:], side)
            else:
                pct, start, running = _from_extreme(bars[-SLOW_BARS:], side)
                if abs(pct) < SLOW_MOVE_PCT or gap < DAY or not running:
                    continue
            if start >= since:
                found.append(Move(t, start, side, pct))
        if found:  # pasar bolak-balik: satu candle, satu gerak
            out.append(max(found, key=lambda m: abs(m.pct)))
            last[out[-1].side] = t
    return out


def judge_move(m: Move, trades: list[Trade], scenarios: list[PlanScenario], decisions: list[AIDecision]) -> ReportMove:
    end = m.ts + MOVE_WAIT_S
    row = ReportMove(ts=m.ts, start_ts=m.start_ts, side=m.side, pct=m.pct, result="MISSED")
    there = [t for t in trades if t.filled_ts is not None and t.filled_ts <= end
             and (t.filled_ts >= m.start_ts or t.closed_ts is None or t.closed_ts > m.ts)]
    for side, result in ((m.side, "CAUGHT"), (None, "WRONG_SIDE")):
        hit = next((t for t in there if side in (None, t.side)), None)
        if hit is not None:
            row.result, row.trade_id = result, hit.id
            return row
    seen = [x for x in scenarios if x.ts <= end and (x.ended_ts is None or x.ended_ts >= m.start_ts)]
    same = [x for x in seen if x.side == m.side]
    refused = [x for x in same if x.state == REJECTED]
    if refused:
        row.result, row.reason = "REJECTED", _guard_text(refused[-1].end_reason or "", None)[:255]
    elif any(x.touched_ts for x in same):
        row.reason = f"skenario {m.side} tidak terkonfirmasi"
    elif same:
        row.reason = f"harga tidak masuk zona skenario {m.side}"
    elif seen:
        row.reason = f"tidak ada skenario {m.side}, hanya arah sebaliknya"
    else:
        asked = [d for d in decisions if m.start_ts <= d.ts <= end]
        row.reason = ("AI gagal menjawab" if asked and all(d.status == "FAILED" for d in asked)
                      else "AI tidak melihat peluang" if any(d.action == "NONE" for d in asked) else "tidak ada skenario")
    return row


# ---- hourly job ----------------------------------------------------------------------------
async def update_report(session_factory, fetch: Fetch, fetch_funding: FetchFunding, fees: FeeConfig, mmr: float,
                        liq_buffer_pct: float, now: int) -> int:
    """Judge everything that has become knowable. Returns the number of new rows."""
    with session_factory() as s:
        live = load_settings(s)
        first = s.query(PlanScenario.ts).order_by(PlanScenario.ts).limit(1).scalar()
        if first is None:
            return 0
        rules = Rules(account_settings(live), fees, mmr, liq_buffer_pct)
        state = {"baseline": -(-first // H) * H, "moves": first, "since": first} | (get_state(s, STATE) or {})
        judged = s.query(ReportTrade.scenario_id).filter(ReportTrade.scenario_id.isnot(None))
        open_rows = (s.query(PlanScenario).filter(PlanScenario.state.notin_(LIVE), PlanScenario.id.notin_(judged))
                     .order_by(PlanScenario.id).all())
        by_id = {t.id: t for t in s.query(Trade).filter(Trade.id.in_([x.trade_id for x in open_rows if x.trade_id]))}
        last = {side: s.query(ReportMove.ts).filter(ReportMove.side == side).order_by(ReportMove.ts.desc()).limit(1).scalar()
                or 0 for side in ("LONG", "SHORT")}
    if not rules.settings.bot_enabled:  # akunnya mati: pembanding juga berhenti, dan gerak selama itu tidak dinilai
        state |= {"baseline": -(-now // H) * H, "moves": now, "since": now}
    starts = [by_id[x.trade_id].filled_ts if x.trade_id in by_id else x.ended_ts for x in open_rows]
    lo = min([state["baseline"], state["moves"], now, *(t for t in starts if t)]) // CANDLE_S * CANDLE_S - CANDLE_S
    lo = max(lo, now - HISTORY_S)
    hi = min(now, lo + SPAN_S)
    m1, m15, h1 = [await fetch(tf, a, hi) for tf, a in (("Min1", lo), ("Min15", lo - 2 * DAY), ("Min60", lo - 5 * DAY))]
    if not m1:
        return 0
    tape = Tape(m1, m15, h1, await fetch_funding(lo, hi))
    until = min(tape.end, now) - MOVE_WAIT_S

    def compute():
        rows = [judge_scenario(x, by_id.get(x.trade_id), tape, rules, hi) for x in open_rows]
        trades, cursor = run_baseline(state["baseline"], tape, rules) if state["baseline"] < tape.end else ([], state["baseline"])
        return [r for r in rows if r is not None] + trades, cursor, find_moves(state["moves"], until, tape, last, state["since"])

    rows, cursor, moves = await asyncio.to_thread(compute)  # tidak menahan harga live
    with session_factory() as s:
        for m in moves:
            around = (m.start_ts, m.ts + MOVE_WAIT_S)
            trades = s.query(Trade).filter(Trade.account == "AIP", Trade.filled_ts <= around[1]).order_by(Trade.filled_ts.desc()).all()
            scenarios = s.query(PlanScenario).filter(PlanScenario.ts <= around[1]).order_by(PlanScenario.id).all()
            decisions = (s.query(AIDecision).filter(AIDecision.account == "AIP", AIDecision.role == "PLAN",
                                                    AIDecision.ts.between(*around)).all())
            rows.append(judge_move(m, trades, scenarios, decisions))
        s.add_all(rows)
        set_state(s, STATE, {"baseline": cursor, "moves": max(state["moves"], until), "since": state["since"]})  # commit
    return len(rows)


# ---- summary for the web page ---------------------------------------------------------------
def _one_at_a_time(rows: list[ReportTrade]) -> list[ReportTrade]:
    """Like one account: a scenario that enters while the previous one is still running is left out."""
    out: list[ReportTrade] = []
    for r in sorted(rows, key=lambda x: (x.entry_ts, x.id)):
        if not out or r.entry_ts >= out[-1].exit_ts:
            out.append(r)
    return out


def summary(session) -> dict:
    rows = session.query(ReportTrade).all()
    groups = {}
    for source in (ENTERED, SKIPPED, BASELINE):
        mine = [r for r in rows if r.source == source and r.r is not None]
        st = compute_stats([r.r for r in (_one_at_a_time(mine) if source == SKIPPED else mine)])
        groups[source] = {"trades": st.trades, "win_rate": st.win_rate, "avg_r": st.avg_r if st.trades else None}
    ended = session.query(PlanScenario.id).filter(PlanScenario.state.notin_(LIVE)).count()
    ai, base = groups[ENTERED], groups[BASELINE]
    few = min(ai["trades"], base["trades"]) < MIN_RESULTS
    moves = session.query(ReportMove).order_by(ReportMove.ts.desc(), ReportMove.id.desc()).all()
    r_of = dict(session.query(Trade.id, Trade.r_multiple).filter(Trade.id.in_([m.trade_id for m in moves if m.trade_id])))
    return {
        "verdict": "few" if few else "better" if ai["avg_r"] > base["avg_r"] else "worse",
        "min_results": MIN_RESULTS, "groups": groups,
        "no_entry": sum(r.source == SKIPPED and r.r is None for r in rows),
        "waiting": ended - sum(r.scenario_id is not None for r in rows),
        "moves_total": len(moves), "moves_caught": sum(m.result == "CAUGHT" for m in moves),
        "moves": [{"ts": m.ts, "side": m.side, "pct": m.pct, "result": m.result, "reason": m.reason,
                   "trade_id": m.trade_id, "r": r_of.get(m.trade_id)} for m in moves[:MOVES_SHOWN]],
    }
