"""SimBroker: rumus PaperBroker.on_tick (slippage, fee, funding, urutan keluar) tanpa database, untuk backtest
6 tahun yang cepat. Hanya order MARKET (strategi backtest tidak memakai limit)."""
from __future__ import annotations

from dataclasses import dataclass

from bot.broker import FeeConfig
from bot.daily_brake import DayState
from bot.position_sizer import SizedOrder
from bot.timeutil import wib_day_start


@dataclass
class SimTrade:
    strategy: str
    side: str
    fill_price: float
    sl_initial: float
    sl_current: float
    tp: float | None
    qty: float
    risk_usdt: float
    liq_price: float
    filled_ts: int
    deadline_ts: int
    trail_active: bool = False
    trail_best: float | None = None
    lock_done: bool = False
    risk_dist: float = 0.0  # jarak SL awal dari harga masuk, untuk trailing yang memakai risiko awal
    fees: float = 0.0
    funding: float = 0.0
    closed_ts: int | None = None
    exit_price: float | None = None
    exit_reason: str | None = None
    r: float | None = None
    pnl: float | None = None

    @property
    def d(self) -> int:
        return 1 if self.side == "LONG" else -1


class SimBroker:
    def __init__(self, fees: FeeConfig, equity: float):
        self.fees = fees
        self.equity = equity
        self.active: SimTrade | None = None
        self.closed: list[SimTrade] = []

    def _fee(self, rate_pct: float, qty: float, price: float) -> float:
        return qty * price * rate_pct / 100

    def _slip(self, t: SimTrade, price: float) -> float:
        return price * (1 - t.d * self.fees.slippage_pct / 100)

    def open_market(self, order: SizedOrder, ref_price: float, now: int, max_hold_hours: int,
                    strategy: str) -> SimTrade:
        if self.active is not None:
            raise RuntimeError("sudah ada posisi aktif")
        d = 1 if order.side == "LONG" else -1
        fill = ref_price * (1 + d * self.fees.slippage_pct / 100)
        t = SimTrade(strategy, order.side, fill, order.stop_loss, order.stop_loss, order.take_profit, order.qty,
                     order.risk_usdt, order.liq_price, now, now + max_hold_hours * 3600)
        t.fees = self._fee(self.fees.taker_pct, t.qty, fill)
        self.active = t
        return t

    def _close(self, t: SimTrade, price: float, fee_pct: float, reason: str, now: int) -> SimTrade:
        gross = t.d * (price - t.fill_price) * t.qty
        t.fees += self._fee(fee_pct, t.qty, price)
        t.pnl = gross - t.fees - t.funding
        t.r = t.pnl / t.risk_usdt
        t.closed_ts, t.exit_price, t.exit_reason = now, price, reason
        self.equity += t.pnl
        self.active = None
        self.closed.append(t)
        return t

    def on_tick(self, price: float, now: int) -> SimTrade | None:
        """Satu tick; mengembalikan trade bila baru ditutup. Urutan: likuidasi, SL/TRAIL, TP, TIME."""
        t = self.active
        if t is None:
            return None
        d = t.d
        if t.trail_active:
            t.trail_best = price if t.trail_best is None else (
                max(t.trail_best, price) if d == 1 else min(t.trail_best, price))
        if d * (price - t.liq_price) <= 0:
            return self._close(t, t.liq_price, self.fees.taker_pct, "LIQUIDATION", now)
        if d * (price - t.sl_current) <= 0:
            return self._close(t, self._slip(t, price), self.fees.taker_pct,
                               "TRAIL" if t.trail_active else "SL", now)
        if t.tp is not None and d * (price - t.tp) >= 0:
            return self._close(t, t.tp, self.fees.maker_pct, "TP", now)
        if now >= t.deadline_ts:
            return self._close(t, self._slip(t, price), self.fees.taker_pct, "TIME", now)
        return None

    def close_now(self, price: float, now: int, reason: str = "END") -> SimTrade:
        t = self.active
        return self._close(t, self._slip(t, price), self.fees.taker_pct, reason, now)

    def set_sl(self, new_sl: float) -> None:
        self.active.sl_current = new_sl

    def release_tp(self, new_sl: float, price: float) -> None:
        t = self.active
        t.tp, t.trail_active, t.trail_best, t.sl_current = None, True, price, new_sl

    def apply_funding(self, rate: float, price: float) -> None:
        t = self.active
        if t is not None:
            t.funding += t.d * rate * t.qty * price

    def unrealized_r(self, price: float) -> float:
        t = self.active
        if t is None:
            return 0.0
        gross = t.d * (price - t.fill_price) * t.qty
        return (gross - t.fees - t.funding) / t.risk_usdt


def day_state(broker: SimBroker, now: int) -> DayState:
    """Sama seperti daily_brake.load_day_state (tanpa reset manual), dari trade di memori."""
    day0 = wib_day_start(now)
    trades = broker.closed + ([broker.active] if broker.active else [])
    entries = sum(1 for t in trades if t.filled_ts >= day0)
    today = [t for t in broker.closed if t.closed_ts >= day0]  # closed sudah urut waktu tutup
    streak = 0
    for t in reversed(today):
        if t.r is None or t.r >= 0:
            break
        streak += 1
    realized = sum(t.pnl for t in today)
    last_sl = next((t.closed_ts for t in reversed(broker.closed) if t.exit_reason == "SL" and t.r < 0), None)
    return DayState(entries, streak, realized, broker.equity - realized, last_sl)
