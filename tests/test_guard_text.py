from bot.events import activity
from bot.guard_text import GUARD_REASON_ID, explain_guard_reason


def test_known_code():
    assert explain_guard_reason("rr_too_low") == "rasio R:R di bawah batas minimum setting (rr_too_low)"


def test_reverse_prefix():
    assert explain_guard_reason("reverse: daily_loss") == \
        "Balik arah ditolak: batas rugi harian sudah tercapai (daily_loss)"
    assert explain_guard_reason("reverse: nope") == "reverse: nope"


def test_unknown_and_empty():
    assert explain_guard_reason("R:R rendah") == "R:R rendah"
    assert explain_guard_reason("") == ""


def test_all_codes_explained():
    for code, desc in GUARD_REASON_ID.items():
        assert explain_guard_reason(code) == f"{desc} ({code})"


def test_activity_carries_guard_text():
    a = activity("Risk Guard", "x", 5, guard_reason="sl_too_far")
    assert a["guard_reason"] == "sl_too_far"
    assert a["guard_text"] == explain_guard_reason("sl_too_far")
    assert "guard_text" not in activity("Risk Guard", "x", 5)
