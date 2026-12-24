"""Cek level dasar SL: contoh nyata trade #14/#15 (24 Des), saat AI menulis "di bawah low sesi Asia"."""
import pytest

from bot.market.levels import LEVEL_NAMES, check_sl_level, level_prices

ATR = 326.3
CTX = {
    "candles_1h": [["12-24 03:00", 47148, 47181.5, 46976.7, 47147.4, 1], ["12-24 04:00", 47147, 47274.7, 47109.8, 47176, 1],
                   ["12-24 05:00", 47176, 47956, 47090, 47720.5, 1], ["12-24 06:00", 47720, 47880, 47522, 47603.6, 1],
                   ["12-24 07:00", 47603, 47871.1, 47598.5, 47802.7, 1]],
    "indicators": {"ema20_1h": 47278.81, "ema50_1h": None},
    "levels": {"prev_day_low": 46106.4, "prev_day_high": 48136.8, "today_low": 46883.6, "today_high": 48274.2,
               "week_open": 46414.8, "round_above": 49000.0, "round_below": 48000.0,
               "sessions": {"asia": {"high": 47956.0, "low": 46883.6}, "london": {"high": 48274.2, "low": 47785.6},
                            "ny": None}},
}


def check(side="LONG", entry=48066.3, sl=47740.0, name="london_low", price=47785.6):
    return check_sl_level(side, entry, sl, name, price, CTX, ATR)


def test_trade_15_claim_rejected_and_true_level_accepted():
    d = check(name="asia_low", price=46883.6)
    assert d["problem"] == "side" and d["actual"] == 46883.6
    assert check() is None
    assert check(sl=46850.0, name="asia_low", price=46883.6) is None


def test_wrong_price_missing_and_unknown():
    d = check(name="asia_low", price=47785.6)
    assert d["problem"] == "price" and d["actual"] == 46883.6
    assert check(name=None)["problem"] == check(price=None)["problem"] == "missing"
    for name in ("ny_low", "ema50_1h", "support kuat", "mars_low", "asia"):  # ny belum mulai, ema50 belum ada
        assert check(name=name)["problem"] == "unknown"


def test_rounding_within_tolerance():
    assert check(price=47786) is None
    assert check(price=47785.6 + 0.06 * ATR)["problem"] == "price"


def test_sl_exactly_on_level_and_level_beyond_entry_rejected():
    assert check(sl=47785.6)["problem"] == "side"
    assert check(name="today_high", price=48274.2)["problem"] == "side"


def test_short_is_mirrored():
    assert check("SHORT", 48000.0, 48300.0, "london_high", 48274.2) is None
    assert check("SHORT", 48000.0, 48200.0, "london_high", 48274.2)["problem"] == "side"
    assert check("SHORT", 48000.0, 48300.0, "london_low", 47785.6)["problem"] == "side"


def test_swing_needs_neighbours_on_both_sides():
    # 03:00 dan 07:00 di tepi data: bukan swing. Low 05:00 lebih rendah dari 04:00 dan 06:00.
    assert level_prices(CTX, "swing_1h", "LONG") == [47090]
    assert level_prices(CTX, "swing_1h", "SHORT") == [47956]


@pytest.mark.parametrize("name", LEVEL_NAMES)
def test_every_offered_name_resolves_in_real_context(name):
    from bot.market.context import build_market_context
    from bot.market.types import Candle, Funding
    day0 = 1_798_070_400  # 24 Des 2026 00:00 UTC
    now = day0 + 22 * 3600  # semua sesi sudah berjalan

    def series(step, n):
        end = now // step * step
        return [Candle(end - (n - i) * step, 100 + i % 5, 103 + i % 5, 97 + i % 5, 101 + i % 5, 1.0) for i in range(n)]

    ctx = build_market_context(series(3600, 300), series(14400, 300), series(86400, 30), 101.0, now,
                               Funding(0.0001, now + 3600), [])
    assert level_prices(ctx, name, "LONG")
