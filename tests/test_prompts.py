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
