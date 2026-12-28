"""Skenario AI Perencana: aturan murni dari rencana sampai entry, tanpa AI dan tanpa database.
WAITING -> ARMED (harga menyentuh zona) -> candle 15m tutup melewati confirm_price -> entry oleh PlannerRunner."""
from __future__ import annotations

from dataclasses import dataclass

from bot.market.types import Candle

SCENARIO_TTL_S = 2 * 3600  # sejak ditulis atau di-KEEP
MAX_SCENARIOS = 2
CANDLE_S = 900

WAITING, ARMED = "WAITING", "ARMED"
INVALID, EXPIRED = "INVALID", "EXPIRED"  # selesai tanpa entry
ENTERED, REJECTED = "ENTERED", "REJECTED"  # jadi trade; ditolak Risk Guard atau Daily Brake
REPLACED, DROPPED = "REPLACED", "DROPPED"  # diganti rencana atau entry lain; dihapus
LIVE = (WAITING, ARMED)


@dataclass
class Scenario:
    side: str
    zone_low: float
    zone_high: float
    confirm_price: float
    stop_loss: float
    take_profit: float
    invalid_price: float
    reason: str = ""
    ts: int = 0  # ditulis
    renewed_ts: int = 0  # ditulis atau terakhir di-KEEP
    state: str = WAITING
    touched_ts: int | None = None
    last_price: float | None = None
    row_id: int | None = None  # plan_scenarios.id
    decision_id: int | None = None  # ai_decisions.id yang menulisnya


def beyond(side: str, price: float, level: float) -> bool:
    """`price` is past `level` in the direction of the trade."""
    return price > level if side == "LONG" else price < level


def broken(side: str, price: float, invalid_price: float) -> bool:
    return not beyond(side, price, invalid_price)


def _touch(sc: Scenario, now: int) -> None:
    sc.state, sc.touched_ts = ARMED, now


def on_price(sc: Scenario, price: float, now: int) -> str | None:
    """New state when this price changed it, else None. A jump over the zone counts as a touch, from either side."""
    if sc.state not in LIVE:
        return None
    last, sc.last_price = sc.last_price, price
    if now - sc.renewed_ts >= SCENARIO_TTL_S:
        sc.state = EXPIRED
        return EXPIRED
    if broken(sc.side, price, sc.invalid_price):
        sc.state = INVALID
        return INVALID
    low, high = (price, price) if last is None else (min(last, price), max(last, price))
    if sc.state == WAITING and low <= sc.zone_high and high >= sc.zone_low:
        _touch(sc, now)
        return ARMED
    return None


def on_missed_minute(sc: Scenario, c: Candle, last_close: int) -> str | None:
    """The rules of on_price for a 1m candle nobody watched (restart, price gap): the new state, else None. When one
    candle touches both the zone and invalid_price, the scenario is over. `last_close`: the newest 15m close, still
    checked by `confirmed`; an earlier close that confirmed is an entry that was missed, so the scenario is dropped."""
    if sc.state not in LIVE or c.time + 60 <= sc.ts:
        return None
    if c.time - sc.renewed_ts >= SCENARIO_TTL_S:
        sc.state = EXPIRED
        return EXPIRED
    low, high = (c.low, c.high) if c.time >= sc.ts else (c.close, c.close)  # menit saat rencana ditulis: tutupnya saja
    if sc.last_price is not None:
        low, high = min(low, sc.last_price), max(high, sc.last_price)
    sc.last_price = c.close
    if broken(sc.side, low if sc.side == "LONG" else high, sc.invalid_price):
        sc.state = INVALID
        return INVALID
    end, new = c.time + 60, None
    if sc.state == WAITING and low <= sc.zone_high and high >= sc.zone_low:
        _touch(sc, end - 1)
        new = ARMED
    if (end % CANDLE_S == 0 and end < last_close and sc.state == ARMED and sc.touched_ts < end
            and beyond(sc.side, c.close, sc.confirm_price)):
        sc.state = DROPPED
        return DROPPED
    return new


def confirmed(sc: Scenario, c15: Candle) -> bool:
    """A closed 15m candle confirms: closed beyond confirm_price, and the zone was touched before that close.
    High and low only count when the whole candle came after the plan was written."""
    if sc.state not in LIVE:
        return False
    end = c15.time + CANDLE_S
    if c15.time >= sc.ts:
        if broken(sc.side, c15.low if sc.side == "LONG" else c15.high, sc.invalid_price):
            sc.state = INVALID
            return False
        if sc.state == WAITING and c15.low <= sc.zone_high and c15.high >= sc.zone_low:
            _touch(sc, end - 1)
    return sc.state == ARMED and sc.touched_ts < end and beyond(sc.side, c15.close, sc.confirm_price)
