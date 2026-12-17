"""Tren 4h + 1d dinilai kode sebelum Entry Agent dipanggil."""
from bot.market.types import Candle

_ALLOWED = {"UP": "LONG", "DOWN": "SHORT"}


def trend_4h(price: float, ema20: float | None, ema50: float | None) -> str:
    """UP bila harga > ema20 > ema50, DOWN bila kebalikannya, selain itu FLAT."""
    if ema20 is None or ema50 is None:
        return "FLAT"
    if price > ema20 > ema50:
        return "UP"
    if price < ema20 < ema50:
        return "DOWN"
    return "FLAT"


def trend_1d(c1d: list[Candle]) -> str:
    """Candle 1d tertutup terakhir vs 2 hari sebelumnya: high dan low sama-sama naik/turun."""
    if len(c1d) < 3:
        return "FLAT"
    last, ref = c1d[-1], c1d[-3]
    if last.high > ref.high and last.low > ref.low:
        return "UP"
    if last.high < ref.high and last.low < ref.low:
        return "DOWN"
    return "FLAT"


def trend_filter(price: float, ema20_4h: float | None, ema50_4h: float | None, c1d: list[Candle]) -> dict:
    t4, t1 = trend_4h(price, ema20_4h, ema50_4h), trend_1d(c1d)
    return {"trend_4h": t4, "trend_1d": t1, "allowed": _ALLOWED.get(t4) if t4 == t1 else None}
