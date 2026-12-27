"""Trailing Stop: after the AI releases TP, code trails SL on each 1h close. Never loosens."""
from bot.broker import BrokerEvent, PaperBroker


TRAIL_ATR = 1.5


def trail_sl(side: str, sl_current: float, best_price: float, atr1h: float, mult: float = TRAIL_ATR) -> float:
    if side == "LONG":
        return max(sl_current, best_price - mult * atr1h)
    return min(sl_current, best_price + mult * atr1h)


def apply_trailing(broker: PaperBroker, atr1h: float, now: int) -> BrokerEvent | None:
    t = broker.active_trade()
    if t is None or t.status != "OPEN" or not t.trail_active or t.trail_best is None:
        return None
    new_sl = trail_sl(t.side, t.sl_current, t.trail_best, atr1h)
    if new_sl == t.sl_current:
        return None
    return broker.set_sl(t.id, new_sl, now, actor="Trailing Stop")
