import json

from bot.ai.prompts import build_entry_prompt, build_manage_prompt
from scripts.llm_format_check import replayable, split_prompt, to_new_format

CTX = {"price": 45716.5, "time_utc": "2026-12-15T01:00:05Z",
       "candles_1h": [["2026-12-14T23:00:00Z", 45305.8, 45859.4, 45065.3, 45716.5, 49125904.0]]}
STATUS = {"equity": 1000, "risk_rules": {"atr14_1h": 500.0}}


def _old(system: str, user: str) -> str:
    # how prompts were stored before the compact format: JSON with default separators
    return f"{system}\n\n{user}"


def test_old_stored_prompt_converts_to_same_text_as_new_builder():
    s, new_user = build_entry_prompt(CTX, STATUS, "ENTRY")
    old_user = "\n".join(["Mode: ENTRY", f"Konteks pasar: {json.dumps(CTX, ensure_ascii=False)}", f"Status bot: {json.dumps(STATUS)}"])
    system, user = split_prompt(_old(s, old_user))
    assert system == s and user == old_user
    assert to_new_format(user) == new_user


def test_manage_prompt_split_and_convert():
    pos = {"side": "LONG", "entry": 45000.0}
    s, new_user = build_manage_prompt(CTX, STATUS, pos, "HOUR_CLOSE")
    old_user = "\n".join(["Pemicu: HOUR_CLOSE", f"Posisi: {json.dumps(pos)}", f"Konteks pasar: {json.dumps(CTX, ensure_ascii=False)}",
                          f"Status bot: {json.dumps(STATUS)}"])
    system, user = split_prompt(_old(s, old_user))
    assert system == s and to_new_format(user) == new_user


def test_trend_filter_and_failed_rows_not_replayed():
    from types import SimpleNamespace as NS
    assert replayable(NS(status="NO_ACTION", model="m"))
    assert not replayable(NS(status="FAILED", model="m"))
    assert not replayable(NS(status="NO_ACTION", model="trend-filter"))
