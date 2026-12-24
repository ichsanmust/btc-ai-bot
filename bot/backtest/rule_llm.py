"""RuleLLM: pengganti LLM di replay driver yang menjawab dengan aturan R1 (cek paritas, spec §6).
Membaca prompt yang sama dengan Entry Agent / Position Manager; mesin replay tidak diubah."""
from __future__ import annotations

import json

from bot.ai.llm import LLMResult
from bot.backtest.rules import (LOCK_R, SWING_LOOKBACK, Params, pick_level, proposal_from, swing_levels,
                                trend_1d_from, trend_4h_from)
from bot.market.levels import LEVEL_NAMES, level_prices
from bot.risk_guard import RELEASE_MIN_R

NO_TRADE = {"action": "NO_TRADE", "entry": None, "stop_loss": None, "take_profit": None, "reason": "aturan R1"}


def _field(user: str, prefix: str):
    for line in user.splitlines():
        if line.startswith(prefix):
            rest = line[len(prefix):].strip()
            return json.loads(rest) if rest[:1] in "{[" else rest
    return None


def entry_decision(ctx: dict, p: Params) -> dict:
    price = ctx["price"]
    ind, lv = ctx["indicators"], ctx["levels"]
    atr = ind.get("atr14_1h")
    if not atr:
        return NO_TRADE
    side = trend_4h_from(price, ind.get("ema20_4h"), ind.get("ema50_4h"))
    d1 = ctx["candles_1d"]
    if side is None or trend_1d_from([r[2] for r in d1], [r[3] for r in d1], p.n_days_1d) != side:
        return NO_TRADE
    long = side == "LONG"
    key = "low" if long else "high"
    cands = [lv.get("prev_day_low" if long else "prev_day_high")]
    cands += [(lv["sessions"].get(s) or {}).get(key) for s in ("asia", "london")]
    h1 = ctx["candles_1h"][-SWING_LOOKBACK:]
    cands += swing_levels([r[3] if long else r[2] for r in h1], p.swing_k, long)
    cands += [ind.get("ema20_1h"), ind.get("ema50_1h")]
    level = pick_level([c for c in cands if c is not None], side, price, atr)
    prop = None if level is None else proposal_from(side, level, price, atr, p)
    if prop is None:
        return NO_TRADE
    name = next((n for n in LEVEL_NAMES if level in level_prices(ctx, n, side)), None)
    return {"action": side, "entry": prop.entry, "stop_loss": round(prop.stop_loss, 1),
            "take_profit": round(prop.take_profit, 1), "sl_level": name, "sl_level_price": level, "reason": "aturan R1"}


def manage_decision(pos: dict, trigger: str, p: Params) -> dict:
    hold = {"action": "HOLD", "new_stop_loss": None, "reverse": None, "reason": "aturan R1"}
    if trigger != "HOUR_CLOSE" or pos.get("tp") == "trailing":
        return hold
    d = 1 if pos["side"] == "LONG" else -1
    risk = abs(pos["entry"] - pos["sl_initial"])
    if risk <= 0:
        return hold
    r_gross = d * (pos["price"] - pos["entry"]) / risk
    if p.release_tp and r_gross >= RELEASE_MIN_R:
        return {**hold, "action": "RELEASE_TP"}
    locked = d * (pos["sl_current"] - pos["entry"]) >= LOCK_R * risk - 1e-6
    rng = pos.get("routine_tighten_sl_range")
    if not locked and rng:
        return {**hold, "action": "TIGHTEN_SL", "new_stop_loss": rng[0] if d == 1 else rng[1]}
    return hold


class RuleLLM:
    def __init__(self, p: Params):
        self.p = p

    async def chat(self, model: str, system: str, user: str) -> LLMResult:
        if system.startswith("Kamu adalah Entry Agent"):
            ans = NO_TRADE if _field(user, "Mode:") == "REENTRY" else entry_decision(
                _field(user, "Konteks pasar:"), self.p)
        else:
            ans = manage_decision(_field(user, "Posisi:"), _field(user, "Pemicu:"), self.p)
        return LLMResult(json.dumps(ans), 0, 0, 0)
