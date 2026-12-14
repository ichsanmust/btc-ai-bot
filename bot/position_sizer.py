"""Position Sizer: pure sizing and leverage selection."""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class SizedOrder:
    side: str
    order_type: str
    entry: float
    stop_loss: float
    take_profit: float
    qty: float
    leverage: int
    liq_price: float
    risk_usdt: float


def liquidation_price(side: str, entry: float, leverage: int, mmr: float) -> float:
    if side == "LONG":
        return entry * (1 - 1 / leverage + mmr)
    return entry * (1 + 1 / leverage - mmr)


def choose_leverage(
    side: str,
    entry: float,
    stop_loss: float,
    notional: float,
    equity: float,
    max_leverage: int,
    mmr: float,
    liq_buffer_pct: float,
) -> tuple[int, float] | None:
    leverage = max(1, math.ceil(notional / equity))
    if leverage > max_leverage:
        return None
    liq = liquidation_price(side, entry, leverage, mmr)
    buffer = liq_buffer_pct / 100
    if side == "LONG":
        safe = liq < stop_loss * (1 - buffer)
    else:
        safe = liq > stop_loss * (1 + buffer)
    return (leverage, liq) if safe else None


def size_order(
    side: str,
    order_type: str,
    entry: float,
    stop_loss: float,
    take_profit: float,
    equity: float,
    risk_pct: float,
    max_leverage: int,
    mmr: float,
    liq_buffer_pct: float,
) -> SizedOrder | None:
    risk_usdt = equity * risk_pct / 100
    qty = risk_usdt / abs(entry - stop_loss)
    chosen = choose_leverage(side, entry, stop_loss, qty * entry, equity, max_leverage, mmr, liq_buffer_pct)
    if chosen is None:
        return None
    leverage, liq = chosen
    return SizedOrder(side, order_type, entry, stop_loss, take_profit, qty, leverage, liq, risk_usdt)
