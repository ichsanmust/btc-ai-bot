import hashlib

import pytest

from bot import broker, risk_guard
from bot.ai import prompts
from bot.ai.prompts import (
    ENTRY_SYSTEM, MANAGE_SYSTEM, PLAN_MANAGE_SYSTEM, PLAN_SYSTEM, build_entry_prompt, build_manage_prompt,
    build_plan_manage_prompt, build_plan_prompt,
)
from bot.engine import scenario
from bot.market.trend import trend_1d
from bot.market.types import Candle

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


@pytest.mark.parametrize("name,role", [
    ("ENTRY_SYSTEM", "Entry Agent"), ("MANAGE_SYSTEM", "Position Manager"),
    ("PLAN_SYSTEM", "Perencana Trade"), ("PLAN_MANAGE_SYSTEM", "Position Manager"),
])
def test_every_prompt_opens_with_a_professional_role(name, role):
    text = getattr(prompts, name)
    first = text.split(". ")[0]
    assert first.startswith("Kamu adalah ") and "profesional berpengalaman" in first and role in first
    assert "disiplin menjaga risiko" in text and "paper" not in text.lower()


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


def test_entry_prompt_daily_trend_matches_code():
    # 27-28 Des 2026: AI membandingkan dengan hari sebelumnya, kode dengan 2 hari sebelumnya, jadi AI selalu menolak
    day = lambda high, low: Candle(0, 0, high, low, 0, 0)  # noqa: E731
    days = [day(49946.3, 46883.6), day(50669.7, 49075.4), day(50123, 48651.2)]  # 24, 25, 26 Des
    assert trend_1d(days) == "UP"
    assert "candle 2 hari sebelumnya (baris ketiga dari akhir)" in ENTRY_SYSTEM
    assert "bukan dengan candle sehari sebelumnya" in ENTRY_SYSTEM
    assert "beberapa hari terakhir" not in ENTRY_SYSTEM


@pytest.mark.parametrize("name,sha", [
    ("ENTRY_SYSTEM", "55c14acb77e3b5dedd56fa307a389bcccf367c8fc23307109f80f912dfe41132"),
    ("REENTRY_NOTE", "2c4cff1b652efddc8b290c0ee4476600b64f9e51824ec2459c2e1419d1755105"),
    ("MANAGE_SYSTEM", "6de7c726352d1adc1f56d8b81d3a5e5b2f73be6205ddfc9fbda2245084e3a876"),
])
def test_prompts_of_the_ai_account_are_unchanged(name, sha):
    # AI Perencana diperbandingkan dengan akun AI: instruksi akun AI tidak boleh ikut berubah. Bila memang
    # sengaja diubah, perbarui sidiknya di sini.
    assert hashlib.sha256(getattr(prompts, name).encode()).hexdigest() == sha


PLAN_CTX = {"price": 100000, "trend_filter": {"trend_4h": "UP", "trend_1d": "UP", "allowed": "LONG"},
            "candles_15m": [["2026-12-15T01:15:00Z", 100.0, 101.5, 99.0, 100.5, 7.25]]}


def test_plan_prompt_shows_15m_candles_and_live_scenarios_but_not_the_trend_filter():
    system, user = build_plan_prompt(PLAN_CTX, STATUS, [{"side": "SHORT", "state": "ARMED"}], "PLAN_MOVE")
    assert system == PLAN_SYSTEM and "PLAN_MOVE" in user and '"state": "ARMED"' in user
    assert '["12-15 01:15", 100, 101.5, 99, 100.5, 7.25]' in user
    for text in (system, user):
        assert "trend_filter" not in text and "allowed" not in text
    for k in ("REPLACE", "KEEP", "NONE", "zone_low", "zone_high", "confirm_price", "invalid_price", "target_net_rr",
              "tp_extra_dist", "zone_max_width"):
        assert k in system
    system, user = build_plan_manage_prompt(PLAN_CTX, STATUS, POS, "M15_CLOSE")
    assert system == PLAN_MANAGE_SYSTEM and "M15_CLOSE" in user and "trend_filter" not in user
    assert "ADD" in system and "add_blocked" in system and "reverse" not in system


def test_ai_account_prompts_have_no_15m_candles():
    for system, user in (build_entry_prompt(CTX, STATUS, "ENTRY"), build_manage_prompt(CTX, STATUS, POS, "HOUR_CLOSE")):
        assert "candles_15m" not in system + user and "ADD" not in system


def test_plan_prompt_numbers_match_the_code():
    assert f"habis setelah {scenario.SCENARIO_TTL_S // 3600} jam" in PLAN_SYSTEM
    assert f"1 atau {scenario.MAX_SCENARIOS} skenario" in PLAN_SYSTEM
    assert f"({risk_guard.ZONE_MAX_ATR:g}x ATR14 1h)" in PLAN_SYSTEM
    assert f"batas kode {risk_guard.SL_MIN_ATR:g}x sampai {risk_guard.SL_MAX_ATR:g}x ATR14 1h)" in PLAN_SYSTEM
    assert f"minimal {risk_guard.TIGHTEN_MIN_ATR:g}x ATR14 1h" in PLAN_MANAGE_SYSTEM
    assert "ARMED" in PLAN_SYSTEM and "+0.25R" in PLAN_MANAGE_SYSTEM
    assert broker.ADD_FRACTION == 0.5 and "setengah ukuran awal" in PLAN_MANAGE_SYSTEM
    assert f"minimal +{risk_guard.ADD_MIN_R:.1f}R, dan tidak" in PLAN_MANAGE_SYSTEM
    assert f"mengunci minimal +{risk_guard.ADD_LOCK_R}R" in PLAN_MANAGE_SYSTEM
    assert f"{risk_guard.ADD_SL_GAP_R}R dari harga" in PLAN_MANAGE_SYSTEM


def test_plan_prompt_explains_the_spike_block_without_inviting_a_trade():
    from bot.engine import spike
    assert "`spike`" in PLAN_SYSTEM and "blocked_side" in PLAN_SYSTEM and "blocked_side" not in PLAN_MANAGE_SYSTEM + ENTRY_SYSTEM
    assert f"{spike.BLOCK_S // 3600} jam" in PLAN_SYSTEM and "bukan ajakan" in PLAN_SYSTEM


def test_every_prompt_asks_to_quote_and_recheck_numbers():
    for text in (ENTRY_SYSTEM, MANAGE_SYSTEM, PLAN_SYSTEM, PLAN_MANAGE_SYSTEM):
        assert "dikutip persis dari data" in text and "jangan menebak" in text and "cek ulang sisi dan jarak" in text


def test_flow_is_explained_to_ai_perencana_only():
    for text in (PLAN_SYSTEM, PLAN_MANAGE_SYSTEM):
        for k in ("`flow`", "volume_vs_7d", "delta_pct", "dss", "bukan sinyal arah", "`null`"):
            assert k in text
    assert "bukan alasan menutup posisi" in PLAN_MANAGE_SYSTEM
    for text in (ENTRY_SYSTEM, MANAGE_SYSTEM):
        assert "flow" not in text and "delta" not in text and "dss" not in text.lower()


def test_plan_prompt_leaves_the_24h_breakout_to_the_code():
    from bot.engine import breakout
    assert f"minimal {breakout.VOLUME_MIN:g}x rata-rata 7 hari" in PLAN_SYSTEM and "kode masuk sendiri" in PLAN_SYSTEM
    assert "`confirm_price` di dalam rentang `range_24h`" in PLAN_SYSTEM


def test_plan_prompt_explains_the_range_and_recent_trades():
    from bot.engine import planner
    from bot.market import context
    for k in ("range_24h", "position_pct", "edge_low", "edge_high", "recent_by_side", "entry_position_pct"):
        assert k in PLAN_SYSTEM and k not in PLAN_MANAGE_SYSTEM + ENTRY_SYSTEM + MANAGE_SYSTEM
    assert f"rentang {context.RANGE_15M * 900 // 3600} jam" in PLAN_SYSTEM
    assert f"{context.RANGE_EDGE_PCT}% terbawah" in PLAN_SYSTEM
    assert f"{planner.RECENT_S // 3600} jam terakhir" in PLAN_SYSTEM and f"maksimal {planner.RECENT_PER_SIDE} per arah" in PLAN_SYSTEM
    assert "Breakout level di dalam rentang tetap boleh" in PLAN_SYSTEM and "`null`" in PLAN_SYSTEM
