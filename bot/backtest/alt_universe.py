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
""".split()) | frozenset(f"{s}USDT" for s in """
AAOI AAPL ABBV ACN ADBE AGPU AKAM ALAB AMAT AMC AMD AMGN AMZN ANET ANTHROPIC APLD APP ARM ASML ASTS AVGO AXTI
BABA BAC BBX BE BITO BMNR BNC BOT BRKB BSP BWET BX BYD BZ CAT CBRS CEG CIEN CL COHR COIN COPPER COST CRCL CRDO
CRML CRM CRWD CRWV CSCO CSOPSAMSUNG2L CSOPSKHYNIX2L CVNA CXMT CYPH DDOG DELL DIS DJT DKNG DRAM EBAY EQT EWJ
EWT EWY EWZS EWZ FLEX FLNC FRHC FWDI GDX GEV GIGADEV GLW GME GOOGL GPRO GS GTLB HANMI HD HIMS HK0625 HK0700
HK0992 HK1810 HOOD HPE HUT HYUNDAI IBKR IBM INTC INTW IONQ IREN IWM JPM KLAC KODEX200 KORU KO KSTR KUAISHOU
LGELECTRONICS LITE LLY LRCX LYTE MARA MCD MDB MEITUAN MELI META MINIMAX MP MRK MRNA MRVL MSTR MSTU MU MUU MVLL
NATGAS NAVER NBIS NET NFLX NKE NOK NOW NVDL NVO OKLO ONDS OPENAI ORCL OXY PANW PATH PAYP PDD PENG PFE PLTR
POPMART PYPL QCOM QNTX QQQ RAM RDDT RDW RIVN RKLB RUM SAMSUNGEM SAMSUNG SECZ SHAZ SHOP SKDD SKHYNIX SKHY SKUU
SMCI SMH SMR SNDK SNOW SNPS SNXX SOFI SONY SOXL SOXS SPCX SPY SQQQ STM STRC STXX TBT TEAM TEM TENCENT TER TMF
TQQQ TSLL TSM TTWO TWST TXN TZA UBER UNH UNITREE URNM USAR USDBRL USDEX UVXY VKTX VRT VST V WDC WEN WMT XBI
XLE XOM XPD ZHIPU ZHONGJI ZM ZS
""".split())
# Daftar kedua: saham, ETF, komoditas, dan valas. Diklasifikasi 2026-12-22 dari volume akhir pekan < 0,42x hari
# kerja (kripto terendah: BTC 0,44) ditambah nama yang jelas bukan kripto, sebelum hasil backtest dilihat.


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


def drop_delisted(daily: dict[str, Bars]) -> dict[str, Bars]:
    """Hanya koin yang masih diperdagangkan di hari terakhir arsip (keputusan pemilik 2026-12-22). Ini memakai
    pengetahuan masa depan, jadi hasil backtest cenderung lebih bagus daripada kenyataan (spec §3)."""
    last = max((b.time[-1] for b in daily.values() if b.time), default=0)
    return {s: b for s, b in daily.items() if b.time and b.time[-1] == last}
