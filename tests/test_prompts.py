import hashlib
import json

from bot.ai.prompts import (
    ENTRY_SYSTEM, MANAGE_SYSTEM, REENTRY_NOTE, build_breakout_prompt, build_entry_prompt, build_manage_prompt,
)

CTX = {"price": 100000}
STATUS = {"equity": 1000}
POS = {"side": "LONG", "entry": 100000, "r_running": 1.2}


def test_prompts_contain_contract_keys_and_names():
    s, u = build_entry_prompt(CTX, STATUS, "ENTRY")
    assert "Entry Agent" in s and "Risk Guard" in s and "Daily Brake" in s
    for k in ("action", "entry", "stop_loss", "take_profit", "reason", "NO_TRADE"):
        assert k in s
    assert "Bahasa Indonesia" in s and "100000" in u and "equity" in u

    s, u = build_entry_prompt(CTX, STATUS, "REENTRY", sl_event={"sl_price": 99000})
    assert "99000" in u and "REENTRY" in u

    s, u = build_manage_prompt(CTX, STATUS, POS, "ROUTINE")
    assert "Position Manager" in s and "Trailing Stop" in s
    for k in ("HOLD", "CLOSE_NOW", "PARTIAL_CLOSE", "TIGHTEN_SL", "RELEASE_TP", "new_stop_loss", "reverse"):
        assert k in s
    assert "+1.5R" in s and "ROUTINE" in u and "r_running" in u


def test_prompts_carry_live_risk_numbers():
    status = {"equity": 1000, "risk_rules": {"min_rr": 2.5, "atr14_1h": 500, "sl_dist_min": 250,
                                             "sl_dist_max": 1500, "market_band": 50}}
    for s, u in (build_entry_prompt(CTX, status, "ENTRY"), build_manage_prompt(CTX, status, POS, "ROUTINE")):
        assert "risk_rules" in s and "0.1x ATR" in s
        assert '"min_rr": 2.5' in u and '"sl_dist_min": 250' in u and '"sl_dist_max": 1500' in u
        assert '"market_band": 50' in u


def test_market_band_explained_as_order_type_not_a_restriction():
    # Decisions #7, #8, #26, #35 chose NO_TRADE because price was "inside the market band" of a
    # support/EMA/round number. The band only picks MARKET vs LIMIT, measured from the current price.
    s, _ = build_entry_prompt(CTX, STATUS, "ENTRY")
    rules = s[s.index("Aturan kode"):]
    hard, after = rules.split("Jenis order", 1)
    assert "market_band" not in hard  # not listed among the rules that discard an answer
    assert "bukan syarat atau larangan" in after and "dari harga sekarang" in after
    assert "support" in after  # not measured from a support / EMA / round-number level
    assert "LONG di bawah harga sekarang" in after and "SHORT di atas harga sekarang" in after


def test_daily_brake_is_code_checked_not_judged_by_ai():
    # Decisions on 17 Dec 04:00-06:00 WIB chose NO_TRADE "Daily Brake aktif ... losing_streak: 2"
    # while the limit was 3: the AI saw the streak without the limit and guessed it was reached.
    s, _ = build_entry_prompt(CTX, STATUS, "ENTRY")
    assert "daily_brake" in s and "max_losing_streak" in s
    assert "sudah dicek kode" in s and "jangan memilih NO_TRADE karena Daily Brake" in s


def test_manage_prompt_explains_reverse_checked_by_daily_brake_after_close():
    # `daily_brake.active` for the PM is computed before CLOSE_NOW; a losing close can raise
    # losing_streak / daily loss so code then rejects the reverse.
    s, _ = build_manage_prompt(CTX, STATUS, POS, "ROUTINE")
    assert "reverse dicek Daily Brake setelah posisi ditutup" in s
    assert "losing_streak" in s and "reverse ditolak" in s


CANDLE_CTX = {
    "price": 45716.5, "time_utc": "2026-12-15T01:00:05Z",
    "candles_1h": [["2026-12-14T23:00:00Z", 45305.8, 45859.4, 45065.3, 45716.5, 49125904.0],
                   ["2026-12-15T00:00:00Z", 45716.5, 45886.8, 45580.4, 45710.0, 26472345.25]],
    "candles_4h": [["2026-12-14T20:00:00Z", 46630.1, 46987.0, 46379.1, 46940.8, 75437300.0]],
    "candles_1d": [["2026-12-14T00:00:00Z", 47000.0, 47400.0, 45000.0, 45305.8, 482980377.0]],
    "indicators": {"atr14_1h": 500.0},
}


def test_candles_shortened_inside_same_json():
    # A table reformat shifted decisions (stored-prompt check, 17 Dec); keep the JSON shape and only
    # drop the repeated year/seconds and meaningless ".0" from candle rows.
    for s, u in (build_entry_prompt(CANDLE_CTX, STATUS, "ENTRY"),
                 build_manage_prompt(CANDLE_CTX, STATUS, POS, "HOUR_CLOSE")):
        assert "2026-12-14T23:00:00Z" not in u
        assert '"candles_1h": [["12-14 23:00", 45305.8, 45859.4, 45065.3, 45716.5, 49125904], ' in u
        assert '["12-15 00:00", 45716.5, 45886.8, 45580.4, 45710, 26472345.25]]' in u
        assert '"candles_4h": [["12-14 20:00", 46630.1, 46987, 46379.1, 46940.8, 75437300]]' in u
        assert '"candles_1d": [["12-14", 47000, 47400, 45000, 45305.8, 482980377]]' in u
        assert '"time_utc": "2026-12-15T01:00:05Z"' in u
        # key order unchanged: candles stay between time_utc and indicators, 1h before 4h before 1d
        assert u.index('"time_utc"') < u.index('"candles_1h"') < u.index('"candles_4h"') < u.index('"candles_1d"') < u.index('"indicators"')


def test_candle_context_not_mutated():
    build_entry_prompt(CANDLE_CTX, STATUS, "ENTRY")
    assert CANDLE_CTX["candles_1h"][0][0] == "2026-12-14T23:00:00Z"


def test_manage_prompt_states_routine_tighten_rule():
    assert "+1.0R" in MANAGE_SYSTEM and "+0.5R" in MANAGE_SYSTEM
    assert "0.25R" not in MANAGE_SYSTEM


def test_entry_prompt_is_selective():
    for s in ("NO_TRADE adalah jawaban bawaan", "ema20_4h", "ema50_4h", "candles_1d", "1–2 trade per hari", "REENTRY"):
        assert s in ENTRY_SYSTEM
    assert '{"action": "LONG|SHORT|NO_TRADE"' in ENTRY_SYSTEM
    sys_, _ = build_entry_prompt(CTX, STATUS, "REENTRY")
    assert "NO_TRADE adalah jawaban bawaan" in sys_


def test_trend_filter_not_shown_to_ai():
    # versi hemat: filter kode hanya melewati jam; AI menilai tren sendiri seperti entry-tighten
    ctx = {"price": 100000, "trend_filter": {"trend_4h": "UP", "trend_1d": "UP", "allowed": "LONG"}}
    _, user = build_entry_prompt(ctx, STATUS, "ENTRY")
    assert "trend_filter" not in user and "allowed" not in user
    _, user = build_manage_prompt(ctx, STATUS, POS, "HOUR_CLOSE")
    assert "trend_filter" not in user
    assert "trend_filter" not in ENTRY_SYSTEM


def test_breakout_prompt():
    b = {"side": "LONG", "move_atr": 3.4, "level": 100050.0, "close": 101300.0,
         "candles_15m": [["2026-12-23T03:15:00Z", 100000.0, 101300.0, 99950.0, 101300.0, 12.5]]}
    s, u = build_breakout_prompt(CTX | {"trend_filter": {"allowed": None}}, STATUS, b)
    assert s.startswith("Kamu adalah Entry Agent") and "Mode BREAKOUT" in s and "NO_TRADE" in s
    assert "Tren 4h searah" not in s and "Risk Guard" in s
    for k in ("action", "entry", "stop_loss", "take_profit", "reason"):
        assert k in s
    lines = u.splitlines()
    assert lines[0] == "Mode: BREAKOUT" and "trend_filter" not in u
    got = json.loads(next(x for x in lines if x.startswith("Lonjakan: "))[len("Lonjakan: "):])
    assert got["side"] == "LONG" and got["move_atr"] == 3.4 and got["level"] == 100050.0
    assert got["candles_15m"] == [["12-23 03:15", 100000, 101300, 99950, 101300, 12.5]]


def test_existing_prompts_unchanged():
    # Jalur breakout tidak boleh menggeser keputusan jalur tren (spec 2026-12-23 §5): hash dari main 40c6e47.
    def h(t):
        return hashlib.sha256(t.encode()).hexdigest()
    assert h(ENTRY_SYSTEM) == "55bfab37b5338a94bf12ba902212760a5f26d22e5253d774d2b5c7c4feebf3fd"
    assert h(REENTRY_NOTE) == "2c4cff1b652efddc8b290c0ee4476600b64f9e51824ec2459c2e1419d1755105"
    assert h(MANAGE_SYSTEM) == "e9a2087881d56cac09e8d440b7c9491bf28f85aee427ab33beaa12a04db4f59a"


def test_breakout_prompt_separates_the_two_atrs():
    s, _ = build_breakout_prompt(CTX, STATUS, {"side": "LONG", "candles_15m": []})
    assert "ATR sebelum lonjakan" in s
