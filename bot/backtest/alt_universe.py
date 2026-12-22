"""30 alt teratas per bulan menurut volume USDT 30 hari sebelumnya. Pilihan bulan M hanya memakai candle
harian yang waktunya < awal bulan M, jadi data bulan berjalan tidak bocor."""
from __future__ import annotations

import bisect
from datetime import datetime, timezone

from bot.backtest.data import Bars

DAY = 86400
# BTC, stablecoin, indeks, emas/perak/platina, dan saham: bukan alt coin.
EXCLUDE: frozenset[str] = frozenset("""
BTCUSDT USDCUSDT BUSDUSDT TUSDUSDT FDUSDUSDT USDPUSDT BTCDOMUSDT DEFIUSDT FOOTBALLUSDT BLUEBIRDUSDT
BTCSTUSDT XAUUSDT XAGUSDT XAUTUSDT PAXGUSDT XPTUSDT TSLAUSDT NVDAUSDT MSFTUSDT
""".split())


def month_starts(start: int, end: int) -> list[int]:
    """Awal bulan (UTC) dari bulan yang memuat `start` sampai sebelum `end`."""
    if end <= start:
        return []
    first = datetime.fromtimestamp(start, tz=timezone.utc)
    index = first.year * 12 + first.month - 1
    out = []
    while (t := int(datetime(index // 12, index % 12 + 1, 1, tzinfo=timezone.utc).timestamp())) < end:
        out.append(t)
        index += 1
    return out


def monthly_universe(daily: dict[str, Bars], months: list[int], n: int = 30,
                     min_days: int = 60) -> dict[int, list[str]]:
    """{awal bulan: simbol, volume terbesar dulu, seri menurut nama}. `daily` bervolume USDT. Koin harus
    punya >= `min_days` candle sebelum bulan itu dan masih diperdagangkan di hari terakhir bulan lalu."""
    out = {}
    for month in months:
        ranked = []
        for symbol, bars in daily.items():
            if symbol in EXCLUDE:
                continue
            i = bisect.bisect_left(bars.time, month)
            if i < max(min_days, 1) or bars.time[i - 1] != month - DAY:
                continue
            j = bisect.bisect_left(bars.time, month - 30 * DAY)
            ranked.append((-sum(bars.volume[j:i]), symbol))
        out[month] = [symbol for _, symbol in sorted(ranked)[:n]]
    return out
