"""Paper Broker: simulated exchange for every paper account."""
from __future__ import annotations

import json
from dataclasses import dataclass

from sqlalchemy import event, func
from sqlalchemy.orm import Session

from bot.market.types import Candle
from bot.models import Account, Trade, TradeEvent
from bot.position_sizer import SizedOrder
from bot.settings_store import current_period

LIMIT_TTL = 4 * 3600
PARTIAL_FRACTION = 0.5  # bagian posisi yang ditutup PARTIAL_CLOSE
ADD_FRACTION = 0.5  # ukuran tambahan ADD, dari ukuran awal
ACTIVE = ("PENDING", "OPEN")


_trades_version = 0  # naik setiap kali perubahan trade tersimpan, dari sesi mana pun di proses ini


@event.listens_for(Session, "after_flush")
def _trade_flushed(s: Session, _ctx) -> None:
    if any(isinstance(x, Trade) for group in (s.new, s.dirty, s.deleted) for x in group):
        s.info["trades_changed"] = True


@event.listens_for(Session, "do_orm_execute")
def _bulk_write(state) -> None:
    if not state.is_select:  # update massal tidak lewat objek Trade
        state.session.info["trades_changed"] = True


@event.listens_for(Session, "after_commit")
def _trades_committed(s: Session) -> None:
    global _trades_version
    if s.in_nested_transaction():  # savepoint: belum tersimpan
        return
    if s.info.pop("trades_changed", False):
        _trades_version += 1


@dataclass
class FeeConfig:
    taker_pct: float
    maker_pct: float
    slippage_pct: float


@dataclass
class BrokerEvent:
    kind: str  # FILLED, EXPIRED, SL, TP, TRAIL, LIQUIDATION, TIME, AI_CLOSE, MANUAL, SPIKE_FLIP, PERIOD_END, CANCELLED, PARTIAL, ADDED, SL_MOVED, TP_RELEASED
    trade_id: int
    price: float
    ts: int
    actor: str = "Paper Broker"


def _dir(trade: Trade) -> int:
    return 1 if trade.side == "LONG" else -1


def entry_ref(trade: Trade) -> float:
    """First fill: the price R levels are measured from. fill_price is the average once the position was added to."""
    return trade.fill_price if trade.base_price is None else trade.base_price


class PaperBroker:
    def __init__(self, account: str, session_factory, fees: FeeConfig):
        self.account = account
        self.session_factory = session_factory
        self.fees = fees
        self._seen: tuple[int, Trade | None] | None = None  # (_trades_version, trade aktif saat itu)

    # ---- helpers -------------------------------------------------------
    def _slip(self, trade: Trade, price: float) -> float:
        """Price after adverse slippage for closing this trade."""
        return price * (1 - _dir(trade) * self.fees.slippage_pct / 100)

    def _fee(self, rate_pct: float, qty: float, price: float) -> float:
        return qty * price * rate_pct / 100

    def _log(self, s: Session, trade: Trade, kind: str, ts: int, price: float, actor: str = "Paper Broker",
             decision_id: int | None = None, **detail) -> BrokerEvent:
        s.add(TradeEvent(trade_id=trade.id, ts=ts, kind=kind, actor=actor, price=price,
                         detail=json.dumps(detail), decision_id=decision_id))
        return BrokerEvent(kind, trade.id, price, ts, actor)

    def active(self, s: Session) -> Trade | None:
        return (s.query(Trade).filter(Trade.account == self.account, Trade.status.in_(ACTIVE))
                .order_by(Trade.id.desc()).first())

    def _get_open(self, s: Session, trade_id: int) -> Trade:
        t = s.get(Trade, trade_id)
        if t is None or t.status != "OPEN":
            raise ValueError(f"trade {trade_id} tidak OPEN")
        return t

    def _fill(self, s: Session, t: Trade, price: float, fee_pct: float, ts: int, **detail) -> BrokerEvent:
        t.status = "OPEN"
        t.fill_price = price
        t.filled_ts = ts
        t.deadline_ts = ts + t.max_hold_hours * 3600
        t.fees_usdt += self._fee(fee_pct, t.qty, price)
        return self._log(s, t, "FILLED", ts, price, **detail)

    def _reduce(self, s: Session, t: Trade, qty: float, price: float, fee_pct: float) -> None:
        """Book gross PnL (in realized_pnl_usdt until CLOSED) and fee for qty closed at price."""
        t.realized_pnl_usdt += _dir(t) * (price - t.fill_price) * qty
        t.fees_usdt += self._fee(fee_pct, qty, price)
        t.qty_open -= qty

    def _close(self, s: Session, t: Trade, price: float, fee_pct: float, kind: str, ts: int,
               actor: str = "Paper Broker", decision_id: int | None = None) -> BrokerEvent:
        self._reduce(s, t, t.qty_open, price, fee_pct)
        t.qty_open = 0.0
        t.realized_pnl_usdt = t.realized_pnl_usdt - t.fees_usdt - t.funding_usdt  # gross -> total net
        t.r_multiple = t.realized_pnl_usdt / t.risk_usdt
        t.status = "CLOSED"
        t.closed_ts = ts
        t.exit_price = price
        t.exit_reason = kind
        s.get(Account, t.account).balance += t.realized_pnl_usdt
        return self._log(s, t, kind, ts, price, actor, decision_id, pnl=t.realized_pnl_usdt, r=t.r_multiple)

    def _sl_kind(self, t: Trade) -> str:
        return "TRAIL" if t.trail_active and t.sl_current != t.sl_initial else "SL"

    def _check_open(self, s: Session, t: Trade, ts: int, hit_sl, hit_tp, sl_exit, time_exit,
                    liq_hit) -> list[BrokerEvent]:
        """Shared exit order: liquidation, SL, TP, TIME (pessimistic: SL before TP)."""
        if liq_hit:
            return [self._close(s, t, t.liq_price, self.fees.taker_pct, "LIQUIDATION", ts)]
        if hit_sl:
            return [self._close(s, t, sl_exit, self.fees.taker_pct, self._sl_kind(t), ts)]
        if hit_tp:
            return [self._close(s, t, t.tp, self.fees.maker_pct, "TP", ts)]
        if time_exit is not None:
            return [self._close(s, t, time_exit, self.fees.taker_pct, "TIME", ts)]
        return []

    # ---- public API ----------------------------------------------------
    def open(self, order: SizedOrder, category: str, max_hold_hours: int, now: int, ai_reason: str = "",
             decision_id: int | None = None, price: float | None = None, trail: bool = False,
             note: dict | None = None) -> Trade:
        """`trail`: tanpa TP, SL digeser mengikuti harga sejak awal. `note`: kenapa ukurannya lebih kecil, dicatat di
        kejadian FILLED order market."""
        with self.session_factory() as s:
            if self.active(s) is not None:
                raise RuntimeError(f"akun {self.account} sudah punya trade aktif")
            t = Trade(
                period_id=current_period(s).id, account=self.account, category=category, side=order.side,
                order_type=order.order_type, status="PENDING", entry_price=order.entry,
                sl_initial=order.stop_loss, sl_current=order.stop_loss, tp_initial=order.take_profit,
                tp=None if trail else order.take_profit, trail_active=trail, qty=order.qty, qty_open=order.qty,
                leverage=order.leverage, liq_price=order.liq_price, risk_usdt=order.risk_usdt,
                max_hold_hours=max_hold_hours, created_ts=now, fees_usdt=0.0, funding_usdt=0.0,
                realized_pnl_usdt=0.0, partial_done=False, ai_reason=ai_reason, entry_decision_id=decision_id,
            )
            s.add(t)
            s.flush()
            if order.order_type == "MARKET":
                ref = order.entry if price is None else price
                fill = ref * (1 + _dir(t) * self.fees.slippage_pct / 100)
                self._fill(s, t, fill, self.fees.taker_pct, now, **({} if note is None else {"reduced": note}))
                if trail:
                    t.trail_best = ref
            else:
                t.expires_ts = now + LIMIT_TTL
            s.commit()
            return t

    def active_trade(self) -> Trade | None:
        """Read only: a snapshot kept in memory until a trade changes, because every MEXC trade asks for it. A change
        gives a new object; one handed out earlier stays as it was. Rows edited by another process are not seen."""
        version = _trades_version  # sebelum membaca: perubahan selama membaca berarti baca ulang
        if self._seen is None or self._seen[0] != version:
            with self.session_factory() as s:
                self._seen = (version, self.active(s))
        return self._seen[1]

    def _touches(self, t: Trade, price: float, now: int) -> bool:
        """Whether this price changes anything on the trade. Same conditions as on_tick below."""
        d = _dir(t)
        if t.status == "PENDING":
            return now >= t.expires_ts or d * (price - t.entry_price) <= 0
        return (d * (price - t.sl_current) <= 0 or d * (price - t.liq_price) <= 0
                or (t.tp is not None and d * (price - t.tp) >= 0) or now >= t.deadline_ts
                or (t.trail_active and (t.trail_best is None or d * (price - t.trail_best) > 0)))

    def on_tick(self, price: float, now: int) -> list[BrokerEvent]:
        seen = self.active_trade()
        if seen is None or not self._touches(seen, price, now):
            return []
        with self.session_factory() as s:
            t = self.active(s)
            if t is None:
                return []
            events: list[BrokerEvent] = []
            if t.status == "PENDING":
                if now >= t.expires_ts:
                    t.status = "EXPIRED"
                    t.closed_ts = now
                    events.append(self._log(s, t, "EXPIRED", now, t.entry_price))
                    s.commit()
                    return events
                d = _dir(t)
                if d * (price - t.entry_price) <= 0:
                    events.append(self._fill(s, t, t.entry_price, self.fees.maker_pct, now))
                else:
                    return []
            d = _dir(t)
            if t.trail_active:
                t.trail_best = price if t.trail_best is None else (
                    max(t.trail_best, price) if d == 1 else min(t.trail_best, price))
            events += self._check_open(
                s, t, now,
                hit_sl=d * (price - t.sl_current) <= 0,
                hit_tp=t.tp is not None and d * (price - t.tp) >= 0,
                sl_exit=self._slip(t, price),
                time_exit=self._slip(t, price) if now >= t.deadline_ts else None,
                liq_hit=d * (price - t.liq_price) <= 0,
            )
            s.commit()
            return events

    def close(self, trade_id: int, price: float, now: int, reason: str = "AI_CLOSE",
              decision_id: int | None = None, actor: str = "Paper Broker") -> BrokerEvent:
        with self.session_factory() as s:
            t = self._get_open(s, trade_id)
            ev = self._close(s, t, self._slip(t, price), self.fees.taker_pct, reason, now, actor,
                             decision_id=decision_id)
            s.commit()
            return ev

    def cancel(self, trade_id: int, now: int, actor: str) -> BrokerEvent:
        """Withdraw a limit order that has not been filled."""
        with self.session_factory() as s:
            t = s.get(Trade, trade_id)
            if t is None or t.status != "PENDING":
                raise ValueError(f"trade {trade_id} tidak PENDING")
            t.status = "CANCELLED"
            t.closed_ts = now
            ev = self._log(s, t, "CANCELLED", now, t.entry_price, actor)
            s.commit()
            return ev

    def finish(self, s: Session, price: float, now: int, actor: str) -> BrokerEvent | None:
        """End whatever this account still has, for a new paper period: an order is withdrawn, a position closed at
        market. No commit: part of the caller's transaction."""
        t = self.active(s)
        if t is None:
            return None
        if t.status == "PENDING":
            t.status, t.closed_ts = "CANCELLED", now
            return self._log(s, t, "CANCELLED", now, t.entry_price, actor)
        return self._close(s, t, self._slip(t, price), self.fees.taker_pct, "PERIOD_END", now, actor)

    def partial_close(self, trade_id: int, price: float, now: int, fraction: float = PARTIAL_FRACTION,
                      decision_id: int | None = None) -> BrokerEvent:
        with self.session_factory() as s:
            t = self._get_open(s, trade_id)
            if t.partial_done:
                raise ValueError("partial close sudah dilakukan")
            exit_price = self._slip(t, price)
            qty = t.qty_open * fraction
            self._reduce(s, t, qty, exit_price, self.fees.taker_pct)
            t.partial_done = True
            ev = self._log(s, t, "PARTIAL", now, exit_price, decision_id=decision_id, qty=qty)
            s.commit()
            return ev

    def add(self, trade_id: int, price: float, new_sl: float, leverage: int, liq_price: float, now: int,
            decision_id: int | None = None) -> BrokerEvent:
        """Buy/sell ADD_FRACTION of the first size at market and move the SL of the whole position, in one step.
        risk_usdt stays: R is always the first risk. Levels are checked by risk_guard.check_add before this."""
        with self.session_factory() as s:
            t = self._get_open(s, trade_id)
            if t.added_ts is not None or t.partial_done:
                raise ValueError("posisi sudah ditambah atau sudah ditutup sebagian")
            fill = price * (1 + _dir(t) * self.fees.slippage_pct / 100)
            qty, old_sl = t.qty * ADD_FRACTION, t.sl_current
            t.base_price = t.fill_price
            t.fill_price = (t.fill_price * t.qty_open + fill * qty) / (t.qty_open + qty)
            t.qty += qty
            t.qty_open += qty
            t.fees_usdt += self._fee(self.fees.taker_pct, qty, fill)
            t.added_ts, t.sl_current, t.leverage, t.liq_price = now, new_sl, leverage, liq_price
            ev = self._log(s, t, "ADDED", now, fill, "Position Manager", decision_id, qty=qty, old_sl=old_sl,
                           new_sl=new_sl)
            s.commit()
            return ev

    def set_sl(self, trade_id: int, new_sl: float, now: int, actor: str,
               decision_id: int | None = None, asked: float | None = None) -> BrokerEvent:
        """`asked`: the SL the AI wanted, recorded when Risk Guard moved it."""
        with self.session_factory() as s:
            t = self._get_open(s, trade_id)
            old = t.sl_current
            t.sl_current = new_sl
            ev = self._log(s, t, "SL_MOVED", now, new_sl, actor, decision_id, old=old, new=new_sl,
                           **({} if asked in (None, new_sl) else {"asked": asked}))
            s.commit()
            return ev

    def release_tp(self, trade_id: int, new_sl: float, price: float, now: int,
                   decision_id: int | None = None) -> BrokerEvent:
        with self.session_factory() as s:
            t = self._get_open(s, trade_id)
            old_tp, old_sl = t.tp, t.sl_current
            t.tp = None
            t.trail_active = True
            t.trail_best = price
            t.sl_current = new_sl
            ev = self._log(s, t, "TP_RELEASED", now, price, "Position Manager", decision_id,
                           old_tp=old_tp, old_sl=old_sl, new_sl=new_sl)
            s.commit()
            return ev

    def apply_funding(self, rate: float, price: float, now: int, settled_ts: int | None = None) -> None:
        """`settled_ts`: when the rate was settled; a position filled after that does not pay it."""
        with self.session_factory() as s:
            t = self.active(s)
            if t is None or t.status != "OPEN" or (settled_ts is not None and t.filled_ts > settled_ts):
                return
            t.funding_usdt += _dir(t) * rate * t.qty_open * price
            s.commit()

    def changed_ts(self) -> int:
        """When the active trade last changed (created, filled, SL moved, TP released, partly closed)."""
        with self.session_factory() as s:
            t = self.active(s)
            if t is None:
                return 0
            last = s.query(func.max(TradeEvent.ts)).filter(TradeEvent.trade_id == t.id).scalar()
            return max(t.created_ts, last or 0)

    def replay_candle(self, c: Candle, end: int | None = None) -> list[BrokerEvent]:
        """Recovery from a 1m candle, pessimistic: liquidation/SL before TP; SL wins a same-candle tie.
        `end`: when the candle was read, for one that is still running."""
        end = c.time + 60 if end is None else end
        with self.session_factory() as s:
            t = self.active(s)
            if t is None:
                return []
            events: list[BrokerEvent] = []
            d = _dir(t)
            best = c.high if d == 1 else c.low
            if t.status == "PENDING":
                if end <= t.created_ts:  # candle ended before the order existed
                    return []
                touched = c.low <= t.entry_price if t.side == "LONG" else c.high >= t.entry_price
                if touched and c.time < t.expires_ts:
                    events.append(self._fill(s, t, t.entry_price, self.fees.maker_pct, c.time))
                    if d * (c.open - t.entry_price) > 0:  # terisi di tengah candle: puncaknya bisa dari sebelum itu
                        best = c.close
                elif end >= t.expires_ts:
                    t.status = "EXPIRED"
                    t.closed_ts = end
                    events.append(self._log(s, t, "EXPIRED", end, t.entry_price))
                    s.commit()
                    return events
                else:
                    return []
            worst = c.low if d == 1 else c.high
            if t.trail_active:
                t.trail_best = best if t.trail_best is None else (
                    max(t.trail_best, best) if d == 1 else min(t.trail_best, best))
            events += self._check_open(
                s, t, end,
                hit_sl=d * (worst - t.sl_current) <= 0,
                hit_tp=t.tp is not None and d * (best - t.tp) >= 0,
                sl_exit=self._slip(t, min(c.open, t.sl_current) if d == 1 else max(c.open, t.sl_current)),
                time_exit=self._slip(t, c.close) if end >= t.deadline_ts else None,
                liq_hit=d * (worst - t.liq_price) <= 0,
            )
            s.commit()
            return events

    def unrealized_r(self, trade: Trade, price: float) -> float:
        """Net R now: banked gross + open gross - fees paid so far - funding, over initial risk."""
        if trade.status != "OPEN":
            return 0.0
        gross = trade.realized_pnl_usdt + _dir(trade) * (price - trade.fill_price) * trade.qty_open
        return (gross - trade.fees_usdt - trade.funding_usdt) / trade.risk_usdt
