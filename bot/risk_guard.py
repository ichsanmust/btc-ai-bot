"""Risk Guard: hard rules checked before any paper order or SL/TP change."""
from __future__ import annotations

import math
from dataclasses import dataclass

from bot.position_sizer import SizedOrder, size_order
from bot.settings_store import BotSettings

# Slack under min_rr so float error and TP rounding at the limit don't reject a valid setup.
RR_TOLERANCE = 0.01
SL_MIN_ATR = 0.5          # entry SL distance bounds, in ATR 1h
SL_MAX_ATR = 3
TIGHTEN_MIN_ATR = 0.3     # tightened SL at least this far from price, in ATR 1h
MARKET_BAND_ATR = 0.1      # entry within this distance of price fills MARKET, in ATR 1h
BEP_MIN_R = 0.5           # routine tighten must lock more than this many R
ROUTINE_TIGHTEN_MIN_R = 1.0  # routine tighten needs at least this much open profit, in R
RELEASE_MIN_R = 1.5       # RELEASE_TP needs at least this much open profit, in R
RELEASE_LOCK_R = 1.0  # untung yang dikunci SL saat TP dilepas

# A rejection: (reason code, numbers behind it or None). None as a whole = allowed.
Rejection = tuple[str, dict | None]


@dataclass
class EntryProposal:
    side: str
    entry: float
    stop_loss: float
    take_profit: float


@dataclass
class GuardResult:
    ok: bool
    reason: str | None = None
    order: SizedOrder | None = None
    detail: dict | None = None  # numbers behind the rejection (see guard_text), None when ok or not applicable


def _reject(reason: str, **detail) -> GuardResult:
    return GuardResult(False, reason, detail=detail or None)


def _ratio(a: float, b: float) -> float | None:
    """a / b for detail numbers; None instead of raising on b == 0 (detail must never change the outcome)."""
    return a / b if b else None


def _finite(*xs: float) -> bool:
    return all(math.isfinite(x) for x in xs)


def check_entry(
    p: EntryProposal,
    price: float,
    atr1h: float,
    equity: float,
    s: BotSettings,
    mmr: float,
    liq_buffer_pct: float,
) -> GuardResult:
    if not _finite(p.entry, p.stop_loss, p.take_profit, price, atr1h):
        return _reject("invalid_number")
    market = abs(p.entry - price) <= MARKET_BAND_ATR * atr1h
    r = _check_levels(p, price, atr1h, equity, s, mmr, liq_buffer_pct, market)
    if market and r.reason == "rr_too_low":
        # Price drifted toward TP inside the market band while the AI answered: at the live price the
        # R:R is too low, but the AI's own entry is now a pullback. Same as a drift beyond the band:
        # a LIMIT at the AI's entry, re-checked by every rule (side, SL distance, min R:R, leverage).
        lim = _check_levels(p, price, atr1h, equity, s, mmr, liq_buffer_pct, market=False)
        if lim.ok:
            return lim
    return r


def _check_levels(p: EntryProposal, price: float, atr1h: float, equity: float, s: BotSettings,
                  mmr: float, liq_buffer_pct: float, market: bool) -> GuardResult:
    long = p.side == "LONG"
    order_type = "MARKET" if market else "LIMIT"
    entry = price if market else p.entry

    if (p.stop_loss >= entry) if long else (p.stop_loss <= entry):
        return _reject("sl_wrong_side", side=p.side, entry=entry, level=p.stop_loss, order_type=order_type)
    if (p.take_profit <= entry) if long else (p.take_profit >= entry):
        return _reject("tp_wrong_side", side=p.side, entry=entry, level=p.take_profit, order_type=order_type)
    if not market and ((p.entry >= price) if long else (p.entry <= price)):
        return _reject("limit_wrong_side", side=p.side, limit=p.entry, price=price)
    sl_dist = abs(entry - p.stop_loss)
    sl_detail = {"sl_dist": sl_dist, "atr1h": atr1h, "atr_mult": _ratio(sl_dist, atr1h), "entry": entry,
                 "order_type": order_type}
    if sl_dist < SL_MIN_ATR * atr1h:
        return _reject("sl_too_close", **sl_detail, limit_mult=SL_MIN_ATR, limit_dist=SL_MIN_ATR * atr1h)
    if sl_dist > SL_MAX_ATR * atr1h:
        return _reject("sl_too_far", **sl_detail, limit_mult=SL_MAX_ATR, limit_dist=SL_MAX_ATR * atr1h)
    reward = abs(p.take_profit - entry)
    rr = reward / sl_dist
    if rr < s.min_rr - RR_TOLERANCE:
        tp_needed = entry + s.min_rr * sl_dist if long else entry - s.min_rr * sl_dist
        return _reject("rr_too_low", rr=rr, min_rr=s.min_rr, order_type=order_type, entry=entry, risk=sl_dist,
                       reward=reward, atr1h=atr1h, tp_needed=tp_needed, side=p.side)
    order = size_order(
        p.side, order_type, entry, p.stop_loss, p.take_profit,
        equity, s.risk_per_trade_pct, s.max_leverage, mmr, liq_buffer_pct,
    )
    if order is None:
        return _reject("leverage_impossible", max_leverage=s.max_leverage, sl_dist_pct=_ratio(sl_dist * 100, entry))
    return GuardResult(True, None, order)


def _r_multiple(side: str, entry: float, sl_initial: float, level: float) -> float:
    """Signed distance of `level` from entry in units of the initial risk."""
    risk = abs(entry - sl_initial)
    return ((level - entry) if side == "LONG" else (entry - level)) / risk


def check_tighten_sl(
    side: str,
    entry: float,
    sl_initial: float,
    sl_current: float,
    new_sl: float,
    price: float,
    atr1h: float,
    emergency: bool,
) -> Rejection | None:
    """None if the new SL is allowed, else (reason, detail)."""
    if not _finite(entry, sl_initial, sl_current, new_sl, price, atr1h):
        return "invalid_number", None
    long = side == "LONG"
    if (new_sl <= sl_current) if long else (new_sl >= sl_current):
        return "not_tighter", {"sl_current": sl_current, "new_sl": new_sl, "side": side}
    if (new_sl >= price) if long else (new_sl <= price):
        return "wrong_side", {"new_sl": new_sl, "price": price, "side": side}
    dist = abs(price - new_sl)
    if dist < TIGHTEN_MIN_ATR * atr1h:
        return "too_close_to_price", {"dist": dist, "atr1h": atr1h, "atr_mult": dist / atr1h,
                                      "limit_mult": TIGHTEN_MIN_ATR, "limit_dist": TIGHTEN_MIN_ATR * atr1h}
    if not emergency:
        r_now = _r_multiple(side, entry, sl_initial, price)
        if r_now < ROUTINE_TIGHTEN_MIN_R:
            return "r_too_low", {"r_now": r_now, "min_r": ROUTINE_TIGHTEN_MIN_R}
        lock_r = _r_multiple(side, entry, sl_initial, new_sl)
        if lock_r <= BEP_MIN_R:
            return "bep_zone", {"lock_r": lock_r, "min_r": BEP_MIN_R}
    return None


def check_release_tp(
    side: str, entry: float, sl_initial: float, price: float, trail_active: bool
) -> Rejection | None:
    """None if RELEASE_TP is allowed, else (reason, detail)."""
    if not _finite(entry, sl_initial, price):
        return "invalid_number", None
    if trail_active:
        return "already_released", None
    profit_r = _r_multiple(side, entry, sl_initial, price)
    if profit_r < RELEASE_MIN_R:
        return "not_enough_profit", {"profit_r": profit_r, "need_r": RELEASE_MIN_R}
    return None


def release_lock_sl(side: str, entry: float, sl_initial: float, sl_current: float) -> float:
    risk = abs(entry - sl_initial)
    if side == "LONG":
        return max(sl_current, entry + RELEASE_LOCK_R * risk)
    return min(sl_current, entry - RELEASE_LOCK_R * risk)
