from bot.ai.prompts import build_entry_prompt, build_manage_prompt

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
