"""Indikator murni (tanpa I/O). atr_simple dan adx identik dengan _atr / adx_series project lama (paritas T1)."""
from bot.market.types import Candle


def ema(values: list[float], period: int) -> list[float | None]:
    """EMA dengan seed SMA `period` nilai pertama."""
    n = len(values)
    out: list[float | None] = [None] * n
    if period <= 0 or n < period:
        return out
    k = 2.0 / (period + 1)
    cur = sum(values[:period]) / period
    out[period - 1] = cur
    for i in range(period, n):
        cur = values[i] * k + cur * (1 - k)
        out[i] = cur
    return out


def atr_simple(candles: list[Candle], period: int = 14) -> list[float | None]:
    """ATR sederhana: rata-rata TR `period` candle yang berakhir di indeks k; None bila k < period."""
    n = len(candles)
    out: list[float | None] = [None] * n
    for k in range(period, n):
        total = 0.0
        for i in range(k - period + 1, k + 1):
            pc = candles[i - 1].close
            c = candles[i]
            total += max(c.high - c.low, abs(c.high - pc), abs(c.low - pc))
        out[k] = total / period
    return out


def rsi(closes: list[float], period: int = 14) -> list[float | None]:
    """RSI Wilder."""
    n = len(closes)
    out: list[float | None] = [None] * n
    if n <= period:
        return out
    gain = loss = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        gain += max(d, 0.0)
        loss += max(-d, 0.0)
    avg_g, avg_l = gain / period, loss / period

    def val() -> float:
        if avg_l == 0:
            return 50.0 if avg_g == 0 else 100.0
        return 100.0 - 100.0 / (1.0 + avg_g / avg_l)

    out[period] = val()
    for i in range(period + 1, n):
        d = closes[i] - closes[i - 1]
        avg_g = (avg_g * (period - 1) + max(d, 0.0)) / period
        avg_l = (avg_l * (period - 1) + max(-d, 0.0)) / period
        out[i] = val()
    return out


def adx(candles: list[Candle], period: int = 14) -> list[float | None]:
    """ADX Wilder per indeks candle (None sampai cukup data)."""
    highs = [c.high for c in candles]
    lows = [c.low for c in candles]
    closes = [c.close for c in candles]
    n = len(closes)
    out: list[float | None] = [None] * n
    if n < 2 * period + 1:
        return out
    tr_s = pdm_s = mdm_s = 0.0
    dxs: list[float] = []
    cur: float | None = None
    for i in range(1, n):
        up = highs[i] - highs[i - 1]
        dn = lows[i - 1] - lows[i]
        pdm = up if up > dn and up > 0 else 0.0
        mdm = dn if dn > up and dn > 0 else 0.0
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        if i <= period:
            tr_s += tr
            pdm_s += pdm
            mdm_s += mdm
            if i < period:
                continue
        else:
            tr_s = tr_s - tr_s / period + tr
            pdm_s = pdm_s - pdm_s / period + pdm
            mdm_s = mdm_s - mdm_s / period + mdm
        if tr_s <= 0:
            continue
        pdi, mdi = 100.0 * pdm_s / tr_s, 100.0 * mdm_s / tr_s
        dx = 100.0 * abs(pdi - mdi) / (pdi + mdi) if (pdi + mdi) > 0 else 0.0
        if cur is None:
            dxs.append(dx)
            if len(dxs) == period:
                cur = sum(dxs) / period
        else:
            cur = (cur * (period - 1) + dx) / period
        out[i] = cur
    return out


def _sto(closes: list[float], highs: list[float], lows: list[float], period: int) -> list[float]:
    """Letak close di rentang `period` candle terakhir, 0-100. 50 bila rentangnya nol."""
    out = []
    for i, c in enumerate(closes):
        a = max(0, i - period + 1)
        lo, hi = min(lows[a:i + 1]), max(highs[a:i + 1])
        out.append(50.0 if hi == lo else 100.0 * (c - lo) / (hi - lo))
    return out


def _ema_first(values: list[float], period: int) -> list[float]:
    """EMA yang mulai dari nilai pertama."""
    k, out = 2.0 / (period + 1), []
    for v in values:
        out.append(v if not out else out[-1] + k * (v - out[-1]))
    return out


def dss(candles: list[Candle], period: int, smooth: int) -> list[float]:
    """Double Smoothed Stochastic (Bressert), 0-100. Candle awal belum stabil: pakai setelah 2 x (period + smooth)."""
    s = _ema_first(_sto([c.close for c in candles], [c.high for c in candles], [c.low for c in candles], period), smooth)
    return _ema_first(_sto(s, s, s, period), smooth)
