"""Level pasar bernama dari Market Context, untuk mengecek level dasar SL yang disebut Entry Agent."""

LEVEL_TOL_ATR = 0.05  # selisih harga yang masih dianggap level yang sama (pembulatan AI), dalam ATR 1h

_PLAIN = ("prev_day_low", "prev_day_high", "today_low", "today_high", "week_open", "round_below", "round_above")
_SESSIONS = ("asia", "london", "ny")
_EMAS = ("ema20_1h", "ema50_1h", "ema200_1h", "ema20_4h", "ema50_4h", "ema200_4h")
LEVEL_NAMES = (*_PLAIN, *(f"{s}_{k}" for s in _SESSIONS for k in ("low", "high")), *_EMAS, "swing_1h")


def _swings(values: list[float], low: bool) -> list[float]:
    """Nilai yang lebih rendah (low) / lebih tinggi (high) dari candle tepat sebelum dan sesudahnya."""
    return [v for a, v, b in zip(values, values[1:], values[2:]) if (v < min(a, b) if low else v > max(a, b))]


def level_prices(context: dict, name: str, side: str) -> list[float]:
    """Harga sebenarnya dari level `name`; kosong bila tidak dikenal atau belum ada (mis. sesi belum mulai).
    `swing_1h` bisa banyak: swing low untuk LONG, swing high untuk SHORT."""
    if name == "swing_1h":
        col = 3 if side == "LONG" else 2
        return _swings([r[col] for r in context.get("candles_1h") or []], low=side == "LONG")
    levels = context.get("levels") or {}
    if name in _PLAIN:
        v = levels.get(name)
    elif name in _EMAS:
        v = (context.get("indicators") or {}).get(name)
    else:
        session, _, key = name.rpartition("_")
        v = ((levels.get("sessions") or {}).get(session) or {}).get(key) if session in _SESSIONS else None
    return [] if v is None else [v]


def check_sl_level(side: str, entry: float, stop_loss: float, name: str | None, price: float | None,
                   context: dict, atr1h: float) -> dict | None:
    """None bila level dasar SL benar: ada, harganya cocok, dan SL < level < entry (SHORT kebalikannya).
    Selain itu detail penolakan `sl_level_invalid` dengan `problem`:
    missing (tidak disebut), unknown (level tidak ada), price (harga tidak cocok), side (SL tidak di luar level)."""
    detail = {"side": side, "level": name, "level_price": price, "stop_loss": stop_loss, "entry": entry}
    if not name or price is None:
        return detail | {"problem": "missing"}
    actual = level_prices(context, name, side)
    if not actual:
        return detail | {"problem": "unknown"}
    real = min(actual, key=lambda v: abs(v - price))
    detail["actual"] = real
    if abs(real - price) > LEVEL_TOL_ATR * atr1h:
        return detail | {"problem": "price"}
    if not (stop_loss < real < entry if side == "LONG" else entry < real < stop_loss):
        return detail | {"problem": "side"}
    return None
