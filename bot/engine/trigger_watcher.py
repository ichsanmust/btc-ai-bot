"""Trigger Watcher: pure rules deciding when the AI agents are called (spec 6.2)."""
from bot.market.types import Candle

HOUR_CLOSE = "HOUR_CLOSE"
EMERGENCY_MOVE = "EMERGENCY_MOVE"
EMERGENCY_VOLUME = "EMERGENCY_VOLUME"
EMERGENCY_NEAR_SL = "EMERGENCY_NEAR_SL"
STOP_HUNT = "STOP_HUNT"

ADVERSE_MOVE_ATR = 1.0
ADVERSE_WINDOW_S = 900  # jendela harga untuk adverse_move
EMERGENCY_MIN_GAP_S = 900
HOUR_CATCH_UP_S = 900  # cek per jam yang terlewat karena restart disusulkan paling lama sekian setelah jamnya
NEAR_SL_FRACTION = 0.2
STOP_HUNT_MIN_S = 3  # pantulan sepersekian detik setelah SL belum berarti harga kembali
VOLUME_MULT = 3.0
VOLUME_LOOKBACK = 20


def adverse_move(side: str, recent: list[tuple[int, float]], price: float, atr1h: float) -> bool:
    """True if price moved against the position by more than 1x ATR from the
    15-minute extreme. `recent` holds (ts, price) ticks of the last 15 minutes."""
    if not recent or atr1h <= 0:
        return False
    if side == "LONG":
        return max(p for _, p in recent) - price > ADVERSE_MOVE_ATR * atr1h
    return price - min(p for _, p in recent) > ADVERSE_MOVE_ATR * atr1h


def volume_spike(c5_closed: list[Candle]) -> bool:
    """Last closed 5m volume > 3x the mean of the 20 candles before it."""
    if len(c5_closed) < VOLUME_LOOKBACK + 1:
        return False
    prior = c5_closed[-VOLUME_LOOKBACK - 1:-1]
    avg = sum(c.volume for c in prior) / VOLUME_LOOKBACK
    return c5_closed[-1].volume > VOLUME_MULT * avg


def volume_against(side: str, c: Candle) -> bool:
    """The candle did not close in the position's favour."""
    return c.close <= c.open if side == "LONG" else c.close >= c.open


def near_sl(side: str, entry: float, sl_current: float, price: float) -> bool:
    """True if price is inside the last 20% of the entry->SL distance.
    False when the SL already sits on the profit side (or at entry)."""
    if side == "LONG":
        dist = entry - sl_current
        return dist > 0 and price <= sl_current + NEAR_SL_FRACTION * dist
    dist = sl_current - entry
    return dist > 0 and price >= sl_current - NEAR_SL_FRACTION * dist


def emergency_allowed(last_call_ts: int | None, now: int, min_gap: int = EMERGENCY_MIN_GAP_S) -> bool:
    return last_call_ts is None or now - last_call_ts >= min_gap


def stop_hunt(side: str, sl_price: float, sl_ts: int, price: float, now: int,
              window_minutes: int) -> bool:
    """After an SL hit, price is back beyond the SL level in the original
    direction, within the re-entry window but not in the first STOP_HUNT_MIN_S."""
    if now - sl_ts < STOP_HUNT_MIN_S or now - sl_ts > window_minutes * 60:
        return False
    return price > sl_price if side == "LONG" else price < sl_price
