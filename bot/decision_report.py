"""Rapor keputusan AI Perencana: what its discarded scenarios would have done, a baseline without AI, and which rallies
and crashes it caught; the last also for Lonjakan. Only reads trades and scenarios; writes report_trades and report_moves.
Desain: docs/superpowers/specs/2026-12-29-rapor-keputusan-design.md"""
from __future__ import annotations

import asyncio
import logging
from bisect import bisect_left
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field

from sqlalchemy import func

from bot import planner_versions
from bot.broker import FeeConfig
from bot.daily_brake import RESET_KEY, DayState, _key, brakes_block
from bot.engine.ai_runner import _guard_text
from bot.engine.follow import ACCOUNT as SPIKE_ACCOUNT
from bot.engine.follow import GAP, SKIPPED as SKIPPED_SIGNALS
from bot.engine.follow import account_settings as spike_settings
from bot.engine.planner import CATEGORY, ENTRY_SLIP_ATR, TARGET_RR_MARGIN, account_settings
from bot.engine.scenario import (
    ARMED, CANDLE_S, ENTERED, EXPIRED, INVALID, LIVE, REJECTED, SCENARIO_TTL_S, WAITING, Scenario, beyond, on_missed_minute,
)
from bot.engine.spike import COOLDOWN_S, N_15M, MOVE_BARS, spike_signal
from bot.market.indicators import atr_simple
from bot.market.types import Candle
from bot.models import AIDecision, PlanScenario, ReportMove, ReportTrade, Trade
from bot.performance import MEXC_MAKER_PCT, MEXC_TAKER_PCT, compute_stats, hold_exit
from bot.risk_guard import SL_MIN_ATR, check_plan_entry, check_scenario
from bot.settings_store import BotSettings, get_state, load_settings, set_state
from bot.timeutil import wib_day_start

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
GAP_WAIT_S = 6 * H      # candle yang bolong ditunggu selama ini, sesudahnya dianggap memang tidak ada di MEXC
DEAD_S = 3 * H          # tidak ada hitungan selama ini: bot dianggap mati
# bot_state: "baseline" dan "moves" sudah dihitung sampai sini, "since" skenario pertama, "run" hitungan terakhir,
# "off" rentang akun atau bot mati, "gaps" candle bolong dan kapan pertama terlihat
# "spike": "since", "moves", dan "off" milik Lonjakan, ada sejak akunnya pertama kali terlihat menyala
STATE = "decision_report"
FAST, SLOW = "FAST", "SLOW"

# Pembanding tanpa AI, dalam ATR 1 jam dari support atau resistance
SWING_BARS = 48
SWING_SIDE = 2
ZONE_HALF_ATR = 0.25
CONFIRM_ATR = 0.5
INVALID_ATR = 0.5
SL_ATR = 0.75

SKIPPED, BASELINE = "SKIPPED", "BASELINE"  # ENTERED: skenario yang jadi trade
MISSED_CONFIRM = "konfirmasi terlewat"  # end_reason dari PlannerRunner._report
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


def _is_off(off, start: int, end: int) -> bool:
    """Whether [start, end) touches a stretch in which the account or the bot was off."""
    return any(a < end and (b is None or b > start) for a, b in off)


# ---- one simulated position ----------------------------------------------------------
def hold(side: str, fill: float, sl: float, tp: float, start: int, hours: int, tape: Tape,
         fees: FeeConfig) -> tuple[float, int] | None:
    """(R, exit ts) of a market entry left alone until SL, TP or the time limit. None: not finished in these candles."""
    return hold_exit(side, fill, 1.0, abs(fill - sl), sl, tp, start, start + hours * H, tape.minutes(start), fees,
                     "MARKET", start + 1, tape.funding)  # funding tepat saat masuk tidak ikut dibayar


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
        spiked = row.end_reason == "against_spike" and row.ended_ts > row.ts  # berakhir tanpa menunggu konfirmasi
        if (row.state == REJECTED and row.ended_ts > row.ts and not spiked) or row.end_reason == MISSED_CONFIRM:  # harganya sudah pasti
            start = row.ended_ts // CANDLE_S * CANDLE_S
            price = tape.close_at(start)
            kind = PENDING if price is None else ENTERED
        else:
            # candle yang tutup saat skenario dihapus karena lonjakan belum diperiksa, jadi ikut dinilai
            begin = max(row.ts, row.ended_ts // CANDLE_S * CANDLE_S - 60) if spiked else row.ended_ts
            kind, start, price = watch(row, begin, ARMED if row.touched_ts else WAITING, until, tape)
        if kind == PENDING:
            if now < max(until, row.ended_ts) + LOST_S:
                return None
            out.note = "candle tidak tersedia"
            return out
        if kind != ENTERED:
            out.note = "harga batal tertembus" if kind == INVALID else "tidak terkonfirmasi"
            return out
        atr = tape.atr(start)
        if atr and abs(price - row.stop_loss) < SL_MIN_ATR * atr:  # R dari jarak sekecil itu tidak berarti
            out.note = "SL terlalu dekat"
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


def run_baseline(cursor: int, tape: Tape, rules: Rules, off=()) -> tuple[list[ReportTrade], int]:
    """Finished baseline trades from `cursor`, an hour boundary with nothing pending, and the next such boundary.
    An unfinished trade leaves the cursor before its plan, so the next run finds the same trade again.
    Nothing is planned or entered while `off`; a trade already open then runs on."""
    done: list[ReportTrade] = []
    live: list[Scenario] = []
    at = cursor
    candles, i = tape.m1[bisect_left(tape._t1, cursor):], 0
    while i < len(candles):
        c = candles[i]
        gone = _is_off(off, c.time, c.time + 60)
        if gone:
            live = []
        if c.time % H == 0 and not any(sc.state == ARMED for sc in live):
            cursor, live = c.time, [] if gone else plan_without_ai(tape, c.time, c.open, rules)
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
    kind: str  # FAST: lonjakan 1 jam, SLOW: gerak 24 jam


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


def find_moves(after: int, until: int, tape: Tape, last: dict[tuple[str, str], int], since: int, off=()) -> list[Move]:
    """Moves detected at a 15m close in (after, until]. `last`: newest known detection per (side, kind). A move that
    began before `since`, the first scenario, or that ran while the account was `off`, does not count. A fast move does
    not hide the long one it grows into; `summary` shows the two as one."""
    out, last = [], dict(last)
    for t in range(after // CANDLE_S * CANDLE_S + CANDLE_S, until + 1, CANDLE_S):
        bars = tape.closed_15m(t, N_15M)
        if not bars or bars[-1].time != t - CANDLE_S:
            continue
        spike, found = spike_signal(bars, tape.closed_1h(t, 30), t), []
        for side in ("LONG", "SHORT"):
            slow, fast = last.get((side, SLOW), 0), last.get((side, FAST), 0)
            pct, start, running = _from_extreme(bars[-SLOW_BARS:], side)
            if abs(pct) >= SLOW_MOVE_PCT and running and t - slow >= DAY:
                kind = SLOW
            elif (spike is not None and spike.side == ("UP" if side == "LONG" else "DOWN")
                  and t - max(slow, fast) >= COOLDOWN_S):
                kind = FAST
                pct, start, _ = _from_extreme(bars[-MOVE_BARS:], side)
            else:
                continue
            if start >= since and not _is_off(off, start, t):
                found.append(Move(t, start, side, pct, kind))
        if found:  # pasar bolak-balik: satu candle, satu gerak
            m = max(found, key=lambda m: abs(m.pct))
            out.append(m)
            last[m.side, m.kind] = t
    return out


def brake_at(ts: int, trades: list[Trade], st: BotSettings, reset_ts: int = 0) -> tuple[str, dict] | None:
    """What stopped AI Perencana from asking for a plan at a past moment, with today's settings: the same limits as
    PlannerRunner._brake, from its trades up to then."""
    closed = sorted((t for t in trades if t.closed_ts is not None and t.closed_ts <= ts), key=lambda t: t.closed_ts)
    day0 = max(wib_day_start(ts), reset_ts if reset_ts <= ts else 0)
    today = [t for t in closed if t.closed_ts >= day0]
    streak = 0
    for t in reversed(today):
        if t.r_multiple is None or t.r_multiple >= 0:
            break
        streak += 1
    before = sum(t.realized_pnl_usdt or 0.0 for t in closed if t.closed_ts < day0)
    day = DayState(sum(day0 <= t.created_ts <= ts for t in trades), streak, sum(t.realized_pnl_usdt or 0.0 for t in today),
                   st.paper_start_equity + before, None)
    return brakes_block(day, st, ts, CATEGORY)


def _rode(m: Move, trades: list[Trade], account: str) -> ReportMove:
    """CAUGHT or WRONG_SIDE when one of the trades was open during the move, else MISSED without a reason yet."""
    end = m.ts + MOVE_WAIT_S
    row = ReportMove(account=account, ts=m.ts, start_ts=m.start_ts, side=m.side, pct=m.pct, kind=m.kind, result="MISSED")
    there = [t for t in trades if t.filled_ts is not None and t.filled_ts <= end
             and (t.filled_ts >= m.start_ts or t.closed_ts is None or t.closed_ts > m.ts)]
    for side, result in ((m.side, "CAUGHT"), (None, "WRONG_SIDE")):
        hit = next((t for t in there if side in (None, t.side)), None)
        if hit is not None:
            row.result, row.trade_id = result, hit.id
            return row
    return row


def judge_followed(m: Move, trades: list[Trade], skipped: list[list]) -> ReportMove:
    """For Lonjakan. `trades`: its own; `skipped`: the signals it did not follow (follow.SKIPPED). The first real refusal
    explains more than the gap after it."""
    row = _rode(m, trades, SPIKE_ACCOUNT)
    if row.trade_id is not None:
        return row
    mine = [x for x in skipped if x[1] == m.side and m.start_ts <= x[0] <= m.ts + MOVE_WAIT_S]
    why = next((x for x in mine if x[2] != GAP), mine[0] if mine else None)
    if why is not None:
        row.result, row.reason = "REJECTED", why[3]
    else:
        row.reason = "tidak ada sinyal lonjakan atau tembus volume kuat"
    return row


def judge_move(m: Move, trades: list[Trade], scenarios: list[PlanScenario], decisions: list[AIDecision],
               brake: tuple[str, dict] | None = None) -> ReportMove:
    """`trades`: of AI Perencana and Lonjakan, so a move either of them rode counts as caught."""
    end = m.ts + MOVE_WAIT_S
    row = _rode(m, trades, "AIP")
    if row.trade_id is not None:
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
    elif brake is not None:
        row.result, row.reason = "REJECTED", _guard_text(*brake)[:255]
    elif seen:
        row.reason = f"tidak ada skenario {m.side}, hanya arah sebaliknya"
    else:
        asked = [d for d in decisions if m.start_ts <= d.ts <= end]
        row.reason = ("AI gagal menjawab" if asked and all(d.status == "FAILED" for d in asked)
                      else "AI tidak melihat peluang" if any(d.action == "NONE" for d in asked) else "tidak ada skenario")
    return row


def missing(candles: list[Candle], step: int, start: int) -> list[int]:
    """Where candles are missing from `start` on: the time of the first candle after each hole."""
    want, out = -(-start // step) * step, []
    for c in candles:
        if c.time > want:
            out.append(c.time)
        want = c.time + step
    return out


# ---- hourly job ----------------------------------------------------------------------------
def _mark_off(off: list, run: int | None, enabled: bool, now: int) -> None:
    """Remember when the account was switched off or the bot was not running, so nothing before it is lost. `run`: the
    previous count."""
    is_open = bool(off) and off[-1][1] is None
    if run and now - run >= DEAD_S and not is_open:
        off.append([run, now])
    if not enabled and not is_open:
        off.append([now, None])
    elif enabled and is_open:
        off[-1][1] = now


async def update_report(session_factory, fetch: Fetch, fetch_funding: FetchFunding, fees: FeeConfig, mmr: float,
                        liq_buffer_pct: float, now: int) -> int:
    """Judge everything that has become knowable. Returns the number of new rows."""
    with session_factory() as s:
        live = load_settings(s)
        known, follows = get_state(s, STATE) or {}, spike_settings(live).bot_enabled
        spike = known.get("spike") or ({"since": now, "moves": now, "off": []} if follows else None)
        first = s.query(PlanScenario.ts).order_by(PlanScenario.ts).limit(1).scalar()
        if first is None:
            if spike is None:
                return 0
            first = spike["since"]
        rules = Rules(account_settings(live), fees, mmr, liq_buffer_pct)
        state = {"baseline": -(-first // H) * H, "moves": first, "since": first, "off": [], "gaps": {}, "run": None}
        state |= known | {"spike": spike}
        _mark_off(state["off"], state["run"], rules.settings.bot_enabled, now)
        if spike is not None:
            _mark_off(spike["off"], state["run"], follows, now)
        set_state(s, STATE, state | {"run": now})  # langsung disimpan: juga saat candle-nya gagal diambil
        judged = s.query(ReportTrade.scenario_id).filter(ReportTrade.scenario_id.isnot(None))
        open_rows = (s.query(PlanScenario).filter(PlanScenario.state.notin_(LIVE), PlanScenario.id.notin_(judged))
                     .order_by(PlanScenario.id).all())
        by_id = {t.id: t for t in s.query(Trade).filter(Trade.id.in_([x.trade_id for x in open_rows if x.trade_id]))}
        last: dict[str, dict] = {"AIP": {}, SPIKE_ACCOUNT: {}}
        for account, side, kind, ts in (s.query(ReportMove.account, ReportMove.side, ReportMove.kind, func.max(ReportMove.ts))
                                        .group_by(ReportMove.account, ReportMove.side, ReportMove.kind)):
            last[account][side, kind] = ts
        reset_ts = get_state(s, _key(RESET_KEY, "AIP")) or 0
    state["run"], off = now, state["off"]
    starts = [by_id[x.trade_id].filled_ts if x.trade_id in by_id else x.ended_ts for x in open_rows]
    lo = min([state["baseline"], state["moves"], spike["moves"] if spike else now, now, *(t for t in starts if t)]) // CANDLE_S * CANDLE_S - CANDLE_S
    lo = max(lo, now - HISTORY_S)
    hi = min(now, lo + SPAN_S)
    wanted = (("Min1", 60, lo), ("Min15", CANDLE_S, lo - 2 * DAY), ("Min60", H, lo - 5 * DAY))
    m1, m15, h1 = got = [await fetch(tf, a, hi) for tf, _, a in wanted]
    if not all(got):
        return 0
    holes = [f"{tf} {ts}" for (tf, step, a), x in zip(wanted, got) for ts in missing(x, step, a)]
    state["gaps"] = {k: state["gaps"].get(k, now) for k in holes}
    if any(now - seen < GAP_WAIT_S for seen in state["gaps"].values()):  # dihitung sekarang berarti hilang selamanya
        log.warning("rapor keputusan menunggu candle yang bolong: %s", ", ".join(holes[:5]))
        with session_factory() as s:
            set_state(s, STATE, state)
        return 0
    # menit sesudah candle 15 menit atau 1 jam terbaru yang ada menunggu giliran berikutnya
    limit = min(h1[-1].time + 2 * H, m15[-1].time + 2 * CANDLE_S)
    m1 = [c for c in m1 if c.time + 60 < limit]
    if not m1:
        return 0
    tape = Tape(m1, m15, h1, await fetch_funding(lo, hi))
    until = min(tape.end, now) - MOVE_WAIT_S

    def compute():
        rows = [judge_scenario(x, by_id.get(x.trade_id), tape, rules, hi) for x in open_rows]
        trades, cursor = run_baseline(state["baseline"], tape, rules, off) if state["baseline"] < tape.end else ([], state["baseline"])
        moves = find_moves(state["moves"], until, tape, last["AIP"], state["since"], off)
        followed = [] if spike is None else find_moves(spike["moves"], until, tape, last[SPIKE_ACCOUNT], spike["since"],
                                                       spike["off"])
        return [r for r in rows if r is not None] + trades, cursor, moves, followed

    rows, cursor, moves, followed = await asyncio.to_thread(compute)  # tidak menahan harga live
    with session_factory() as s:
        for m in moves:
            around = (m.start_ts, m.ts + MOVE_WAIT_S)
            trades = (s.query(Trade).filter(Trade.account.in_(("AIP", SPIKE_ACCOUNT)), Trade.filled_ts <= around[1])
                      .order_by(Trade.filled_ts.desc()).all())
            own = [t for t in trades if t.account == "AIP"]
            scenarios = s.query(PlanScenario).filter(PlanScenario.ts <= around[1]).order_by(PlanScenario.id).all()
            decisions = (s.query(AIDecision).filter(AIDecision.account == "AIP", AIDecision.role == "PLAN",
                                                    AIDecision.ts.between(*around)).all())
            rows.append(judge_move(m, trades, scenarios, decisions, brake_at(m.ts, own, rules.settings, reset_ts)))
        if followed:
            skipped = get_state(s, SKIPPED_SIGNALS) or []
            own = s.query(Trade).filter(Trade.account == SPIKE_ACCOUNT).order_by(Trade.filled_ts.desc()).all()
            rows += [judge_followed(m, own, skipped) for m in followed]
        s.add_all(rows)
        if spike is not None:
            spike["moves"] = max(spike["moves"], until)
            spike["off"] = [x for x in spike["off"] if x[1] is None or x[1] > spike["moves"] - 2 * DAY]
        state |= {"baseline": cursor, "moves": max(state["moves"], until)}
        oldest = min(state["baseline"], state["moves"]) - 2 * DAY
        state["off"] = [x for x in off if x[1] is None or x[1] > oldest]
        set_state(s, STATE, state)  # commit, bersama hasilnya
    return len(rows)


# ---- summary for the web page ---------------------------------------------------------------
def _one_at_a_time(rows: list[ReportTrade]) -> list[ReportTrade]:
    """Like one account: a scenario that enters while the previous one is still running is left out."""
    out: list[ReportTrade] = []
    for r in sorted(rows, key=lambda x: (x.entry_ts, x.id)):
        if not out or r.entry_ts >= out[-1].exit_ts:
            out.append(r)
    return out


def _moves_of(session, account: str) -> tuple[list[ReportMove], dict]:
    """(moves of the account, newest first, R per trade id)."""
    moves = (session.query(ReportMove).filter(ReportMove.account == account)
             .order_by(ReportMove.ts.desc(), ReportMove.id.desc()).all())
    return moves, dict(session.query(Trade.id, Trade.r_multiple).filter(Trade.id.in_([m.trade_id for m in moves if m.trade_id])))


def followed_moves(session) -> list[dict]:
    """Rallies and crashes per Lonjakan version, newest first."""
    starts = planner_versions.starts(session, SPIKE_ACCOUNT)
    moves, r_of = _moves_of(session, SPIKE_ACCOUNT)
    return [{"version": n, "since": start or None}
            | _moves([m for m in moves if planner_versions.start_at(starts, m.ts) == start], r_of)
            for n, start in reversed(list(enumerate(starts, 1)))]


def by_version(session) -> list[dict]:
    """One report per AI Perencana version, newest first. A scenario belongs to the version that wrote it."""
    starts = planner_versions.starts(session)
    scenarios = session.query(PlanScenario.id, PlanScenario.ts, PlanScenario.state).all()
    written = {i: ts for i, ts, _ in scenarios}
    rows = session.query(ReportTrade).all()
    moves, r_of = _moves_of(session, "AIP")

    def of(ts: int) -> int:
        return planner_versions.start_at(starts, ts)
    return [{"version": n, "since": start or None}
            | _summary([r for r in rows if of(written.get(r.scenario_id, r.ts)) == start],
                       sum(state not in LIVE and of(ts) == start for _, ts, state in scenarios),
                       [m for m in moves if of(m.ts) == start], r_of)
            for n, start in reversed(list(enumerate(starts, 1)))]


def _moves(moves: list[ReportMove], r_of: dict) -> dict:
    slow = [m for m in moves if m.kind == SLOW]
    moves = [m for m in moves if m.kind == SLOW or not any(  # awal dari gerak panjang yang sama
        x.side == m.side and x.start_ts <= m.ts <= x.ts for x in slow)]
    return {"moves_total": len(moves), "moves_caught": sum(m.result == "CAUGHT" for m in moves),
            "moves": [{"ts": m.ts, "side": m.side, "pct": m.pct, "result": m.result, "reason": m.reason,
                       "trade_id": m.trade_id, "r": r_of.get(m.trade_id)} for m in moves[:MOVES_SHOWN]]}


def _summary(rows: list[ReportTrade], ended: int, moves: list[ReportMove], r_of: dict) -> dict:
    groups = {}
    done = {k: [r for r in rows if r.source == k and r.r is not None] for k in (ENTERED, SKIPPED, BASELINE)}
    # ditulis ulang AI lalu versi barunya masuk: gerak yang sama, sudah dihitung di ENTERED
    done[SKIPPED] = [r for r in done[SKIPPED] if not any(
        e.side == r.side and r.entry_ts < e.exit_ts and e.entry_ts < r.exit_ts for e in done[ENTERED])]
    for source in (ENTERED, SKIPPED, BASELINE):
        mine = done[source]
        st = compute_stats([r.r for r in (_one_at_a_time(mine) if source == SKIPPED else mine)])
        groups[source] = {"trades": st.trades, "win_rate": st.win_rate, "avg_r": st.avg_r if st.trades else None}
    ai, base = groups[ENTERED], groups[BASELINE]
    few = min(ai["trades"], base["trades"]) < MIN_RESULTS
    return {
        "verdict": "few" if few else "better" if ai["avg_r"] > base["avg_r"] else "worse",
        "min_results": MIN_RESULTS, "groups": groups,
        "no_entry": sum(r.source == SKIPPED and r.r is None for r in rows),
        "waiting": ended - sum(r.scenario_id is not None for r in rows),
    } | _moves(moves, r_of)
