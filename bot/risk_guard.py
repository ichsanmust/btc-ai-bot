"""Risk Guard: hard rules checked before any paper order or SL/TP change."""
from __future__ import annotations

import math
from dataclasses import dataclass

from bot import broker
from bot.broker import FeeConfig, entry_ref
from bot.engine.scenario import Scenario, beyond, broken
from bot.models import Trade
from bot.position_sizer import SizedOrder, choose_leverage, size_order
from bot.settings_store import BotSettings

# Slack under min_rr so float error and TP rounding at the limit don't reject a valid setup.
RR_TOLERANCE = 0.01
SL_MIN_ATR = 0.5          # entry SL distance bounds, in ATR 1h
SL_MAX_ATR = 3
SPIKE_SL_ATR = 2.0  # SL awal entry ikut lonjakan
RISK_MIN_PCT = 0.1           # sisa batas risiko gabungan di bawah ini: entry ditolak
TIGHTEN_MIN_ATR = 0.3     # tightened SL at least this far from price, in ATR 1h
MARKET_BAND_ATR = 0.1      # entry within this distance of price fills MARKET, in ATR 1h
BEP_MIN_R = 0.5           # routine tighten must lock more than this many R
ROUTINE_TIGHTEN_MIN_R = 1.0  # routine tighten needs at least this much open profit, in R
RELEASE_MIN_R = 1.5       # RELEASE_TP needs at least this much open profit, in R
RELEASE_LOCK_R = 1.0  # untung yang dikunci SL saat TP dilepas
# AI Perencana
ZONE_MAX_ATR = 1.0        # lebar zona entry, dalam ATR 1h
ADD_MIN_R = 1.0           # untung berjalan minimal untuk menambah posisi
ADD_LOCK_R = 0.5          # SL seluruh posisi mengunci minimal ini setelah menambah
ADD_SL_GAP_R = 0.5        # dan paling jauh ini dari harga, supaya bagian tambahan tidak menghabiskan untung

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


def fit_tighten_sl(side: str, entry: float, sl_initial: float, sl_current: float, new_sl: float, price: float,
                   atr1h: float, emergency: bool) -> tuple[float, Rejection | None]:
    """The SL to use and why it is refused, if it is. The price moves while the AI answers, so an SL that is only too
    close is moved away to the minimum distance, as long as it still locks profit and is allowed there."""
    def check(sl: float) -> Rejection | None:
        return check_tighten_sl(side, entry, sl_initial, sl_current, sl, price, atr1h, emergency)

    rejected = check(new_sl)
    if rejected is None or rejected[0] != "too_close_to_price":
        return new_sl, rejected
    d = 1 if side == "LONG" else -1
    steps = math.floor((d * price - TIGHTEN_MIN_ATR * atr1h) * 10)  # kelipatan 0,1 menjauhi harga
    for n in (steps, steps - 1):  # satu langkah lagi bila pembulatan float membuat jaraknya masih kurang
        moved = d * n / 10
        if d * (moved - entry) > 0 and check(moved) is None:
            return moved, None
    return new_sl, rejected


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


# ---- AI Perencana --------------------------------------------------------------------
@dataclass
class AddOrder:
    new_sl: float
    leverage: int
    liq_price: float


def net_rr(side: str, entry: float, sl: float, tp: float, fees: FeeConfig) -> float:
    """R:R after costs: entry and SL are taker fills with slippage, TP is a maker fill."""
    taker = (fees.taker_pct + fees.slippage_pct) / 100
    d = 1 if side == "LONG" else -1
    gain = d * (tp - entry) - entry * taker - tp * fees.maker_pct / 100
    loss = d * (entry - sl) + (entry + sl) * taker
    return gain / loss


def _net_rr_rejection(side: str, entry: float, sl: float, tp: float, s: BotSettings, fees: FeeConfig) -> Rejection | None:
    rr = net_rr(side, entry, sl, tp, fees)
    if rr < s.min_rr - RR_TOLERANCE:
        return "net_rr_too_low", {"rr": rr, "min_rr": s.min_rr, "entry": entry, "sl": sl, "tp": tp}
    return None


def check_scenario(sc: Scenario, price: float, atr1h: float, s: BotSettings, fees: FeeConfig) -> Rejection | None:
    """A scenario as the AI wrote it, judged from its own confirm_price. None: allowed."""
    if not _finite(sc.zone_low, sc.zone_high, sc.confirm_price, sc.stop_loss, sc.take_profit, sc.invalid_price, price,
                   atr1h) or atr1h <= 0:
        return "invalid_number", None
    if sc.zone_low >= sc.zone_high:
        return "zone_invalid", {"low": sc.zone_low, "high": sc.zone_high}
    width = sc.zone_high - sc.zone_low
    if width > ZONE_MAX_ATR * atr1h:
        return "zone_too_wide", {"width": width, "atr_mult": width / atr1h, "limit_mult": ZONE_MAX_ATR,
                                 "limit_dist": ZONE_MAX_ATR * atr1h}
    far_edge = sc.zone_low if sc.side == "LONG" else sc.zone_high
    if beyond(sc.side, far_edge, sc.confirm_price) or not beyond(sc.side, sc.take_profit, sc.confirm_price):
        return "confirm_wrong_side", {"confirm": sc.confirm_price, "side": sc.side}
    if (beyond(sc.side, sc.stop_loss, sc.invalid_price) or beyond(sc.side, sc.invalid_price, far_edge)
            or broken(sc.side, price, sc.invalid_price)):
        return "invalid_level_wrong", {"invalid": sc.invalid_price, "price": price, "side": sc.side}
    dist = abs(sc.confirm_price - sc.stop_loss)
    for bad, reason, mult in ((dist < SL_MIN_ATR * atr1h, "sl_too_close", SL_MIN_ATR),
                              (dist > SL_MAX_ATR * atr1h, "sl_too_far", SL_MAX_ATR)):
        if bad:
            return reason, {"sl_dist": dist, "atr1h": atr1h, "atr_mult": dist / atr1h, "limit_mult": mult,
                            "limit_dist": mult * atr1h}
    return _net_rr_rejection(sc.side, sc.confirm_price, sc.stop_loss, sc.take_profit, s, fees)


def check_plan_entry(sc: Scenario, price: float, atr1h: float, equity: float, s: BotSettings, mmr: float,
                     liq_buffer_pct: float, fees: FeeConfig) -> GuardResult:
    """The confirmed scenario at the live price: always MARKET, every rule checked again."""
    if not _finite(price, atr1h):
        return _reject("invalid_number")
    r = _check_levels(EntryProposal(sc.side, price, sc.stop_loss, sc.take_profit), price, atr1h, equity, s, mmr,
                      liq_buffer_pct, market=True)
    if r.ok or r.reason == "rr_too_low":  # R:R sebelum biaya yang kurang pasti kurang juga sesudahnya
        rejected = _net_rr_rejection(sc.side, price, sc.stop_loss, sc.take_profit, s, fees)
        if rejected is not None:
            return _reject(rejected[0], **rejected[1])
    return r


def open_risk_pct(t: Trade | None, balance: float) -> float:
    """What the account loses when the current SL is hit, in % of its balance, before fees and slippage. 0 once the SL
    is at the entry or better."""
    if t is None:
        return 0.0
    if balance <= 0:
        return float("inf")
    d, entry = (1 if t.side == "LONG" else -1), t.entry_price if t.fill_price is None else t.fill_price
    return max(0.0, d * (entry - t.sl_current) * t.qty_open / balance * 100)


def entry_risk_pct(own: float, other: float, limit: float) -> float | None:
    """Risk of a new position next to the `other` account's open risk, or None when too little is left."""
    left = round(limit - other, 6)
    return min(own, left) if left >= RISK_MIN_PCT else None


def check_spike_entry(side: str, price: float, atr1h: float, equity: float, s: BotSettings, mmr: float,
                      liq_buffer_pct: float) -> GuardResult:
    """Market entry that follows a spike: no TP, so no R:R. The order's take_profit holds the entry price, unused."""
    if not _finite(price, atr1h) or atr1h <= 0:
        return _reject("invalid_number")
    sl = price - (1 if side == "LONG" else -1) * SPIKE_SL_ATR * atr1h
    order = size_order(side, "MARKET", price, sl, price, equity, s.risk_per_trade_pct, s.max_leverage, mmr, liq_buffer_pct)
    if order is None:
        return _reject("leverage_impossible", max_leverage=s.max_leverage, sl_dist_pct=_ratio(abs(price - sl) * 100, price))
    return GuardResult(True, None, order)


def check_add(t: Trade, price: float, atr1h: float, equity: float, s: BotSettings, mmr: float, liq_buffer_pct: float,
              fees: FeeConfig) -> tuple[Rejection | None, AddOrder | None]:
    """ADD on an open position -> (rejection, None) or (None, the new SL and leverage of the whole position)."""
    ref = entry_ref(t)
    if not _finite(ref, t.sl_initial, t.sl_current, price, atr1h) or atr1h <= 0:
        return ("invalid_number", None), None
    if t.added_ts is not None:
        return ("add_done", None), None
    if t.partial_done:
        return ("add_after_partial", None), None
    r_now = _r_multiple(t.side, ref, t.sl_initial, price)
    if r_now < ADD_MIN_R:
        return ("add_not_enough_profit", {"r_now": r_now, "min_r": ADD_MIN_R}), None
    risk = abs(ref - t.sl_initial)
    d, pick = (1, max) if t.side == "LONG" else (-1, min)
    new_sl = pick(t.sl_current, ref + d * ADD_LOCK_R * risk, price - d * ADD_SL_GAP_R * risk)
    dist = d * (price - new_sl)
    if dist < TIGHTEN_MIN_ATR * atr1h:
        return ("too_close_to_price", {"dist": dist, "atr1h": atr1h, "atr_mult": dist / atr1h,
                                       "limit_mult": TIGHTEN_MIN_ATR, "limit_dist": TIGHTEN_MIN_ATR * atr1h}), None
    if t.tp is not None:
        rejected = _net_rr_rejection(t.side, price, new_sl, t.tp, s, fees)
        if rejected is not None:
            return rejected, None
    extra = t.qty * broker.ADD_FRACTION
    qty = t.qty_open + extra
    avg = (t.fill_price * t.qty_open + price * extra) / qty
    chosen = choose_leverage(t.side, avg, new_sl, qty * avg, equity, s.max_leverage, mmr, liq_buffer_pct)
    if chosen is None:
        return ("leverage_impossible", {"max_leverage": s.max_leverage,
                                        "sl_dist_pct": _ratio(abs(avg - new_sl) * 100, avg)}), None
    return None, AddOrder(new_sl, *chosen)
