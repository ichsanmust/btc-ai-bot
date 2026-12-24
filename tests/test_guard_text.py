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


from bot.guard_text import guard_lines  # noqa: E402

RR = dict(rr=1.2, min_rr=1.5, order_type="MARKET", entry=100, risk=10, reward=12, atr1h=20,
          tp_needed=115, side="LONG")

DETAILS = {
    "rr_too_low": RR,
    "sl_too_close": dict(sl_dist=120, atr1h=500, atr_mult=0.24, limit_mult=0.5, limit_dist=250,
                         entry=100000, order_type="LIMIT"),
    "sl_too_far": dict(sl_dist=2000, atr1h=500, atr_mult=4, limit_mult=3, limit_dist=1500,
                       entry=100000, order_type="MARKET"),
    "sl_wrong_side": dict(side="LONG", entry=100000, level=100500, order_type="MARKET"),
    "tp_wrong_side": dict(side="SHORT", entry=100000, level=100500, order_type="MARKET"),
    "limit_wrong_side": dict(side="LONG", limit=100500, price=100000),
    "leverage_impossible": dict(max_leverage=10, sl_dist_pct=12.5),
    "not_tighter": dict(sl_current=99500, new_sl=99000, side="LONG"),
    "wrong_side": dict(new_sl=100500, price=100000, side="LONG"),
    "too_close_to_price": dict(dist=50, atr1h=500, atr_mult=0.1, limit_mult=0.3, limit_dist=150),
    "bep_zone": dict(lock_r=0.1, min_r=0.5),
    "r_too_low": dict(r_now=0.6, min_r=1.0),
    "trend_mismatch": dict(action="SHORT", allowed="LONG", trend_4h="UP", trend_1d="UP"),
    "sl_level_invalid": dict(problem="side", side="LONG", level="asia_low", level_price=46883.6, actual=46883.6,
                             stop_loss=47740, entry=48066.3),
    "not_enough_profit": dict(profit_r=1.1, need_r=1.5),
    "max_entries": dict(entries=5, max=5),
    "losing_streak": dict(streak=3, max=3),
    "daily_loss": dict(pnl_pct=-5.2, max_pct=-5),
    "sl_cooldown": dict(remaining_s=2520, cooldown_min=60),
}


def test_every_detail_code_is_covered_and_ends_with_code():
    for code, d in DETAILS.items():
        assert code in GUARD_REASON_ID
        text = explain_guard_reason(code, d)
        assert f"({code})" in text and text != explain_guard_reason(code)
        assert guard_lines(code, d)[0].endswith(f"({code})")
        # kunci kurang -> teks lama
        assert explain_guard_reason(code, {}) == explain_guard_reason(code)
        assert guard_lines(code, None) == [f"Alasan tolak: {explain_guard_reason(code)}"]


def test_rr_format():
    assert explain_guard_reason("rr_too_low", RR) == (
        "R:R 1.20 di bawah minimum 1.50 (rr_too_low) · "
        "risiko 10 (0.50× ATR 1h), target 12, di harga live 100 (MARKET) · supaya lolos: TP minimal 115")
    assert guard_lines("rr_too_low", dict(RR, order_type="LIMIT")) == [
        "Alasan tolak: R:R 1.20 di bawah minimum 1.50 (rr_too_low)",
        "Hitungan: risiko 10 (0.50× ATR 1h), target 12, di entry limit 100 (LIMIT)",
        "Supaya lolos: TP minimal 115"]


def test_other_formats():
    t = explain_guard_reason
    assert t("sl_too_close", DETAILS["sl_too_close"]).startswith(
        "jarak SL 120 = 0.24× ATR 1h, minimal 0.5× (≥ 250)")
    assert t("sl_too_far", DETAILS["sl_too_far"]).startswith(
        "jarak SL 2,000 = 4.00× ATR 1h, maksimal 3× (≤ 1,500)")
    assert t("bep_zone", DETAILS["bep_zone"]).startswith("SL baru mengunci +0.10R, minimal +0.50R pada cek rutin")
    assert t("r_too_low", DETAILS["r_too_low"]).startswith("Posisi baru +0.60R, minimal +1.00R pada cek rutin")
    assert t("not_enough_profit", DETAILS["not_enough_profit"]).startswith(
        "profit berjalan +1.10R, perlu ≥ +1.50R untuk melepas TP")
    assert t("max_entries", DETAILS["max_entries"]) == "entry hari ini 5/5 (max_entries)"
    assert t("losing_streak", DETAILS["losing_streak"]) == "rugi berturut 3/3 (losing_streak)"
    assert t("daily_loss", DETAILS["daily_loss"]) == "PnL hari ini −5.20%, batas −5% (daily_loss)"
    assert t("sl_cooldown", DETAILS["sl_cooldown"]) == "cooldown setelah SL, sisa 42m (total 60m) (sl_cooldown)"


def test_reverse_prefix_with_detail():
    assert explain_guard_reason("reverse: daily_loss", DETAILS["daily_loss"]) == \
        "Balik arah ditolak: PnL hari ini −5.20%, batas −5% (daily_loss)"
    assert guard_lines("reverse: nope", {"a": 1}) == ["Alasan tolak: reverse: nope"]
    assert explain_guard_reason("reverse: daily_loss", {}) == explain_guard_reason("reverse: daily_loss")


def test_wrong_side_directions():
    t = explain_guard_reason
    base = dict(entry=100000, level=99000, order_type="MARKET")
    assert "SL 99,000 seharusnya di bawah entry" in t("sl_wrong_side", dict(base, side="LONG"))
    assert "SL 99,000 seharusnya di atas entry" in t("sl_wrong_side", dict(base, side="SHORT"))
    assert "TP 99,000 seharusnya di atas entry" in t("tp_wrong_side", dict(base, side="LONG"))
    assert "TP 99,000 seharusnya di bawah entry" in t("tp_wrong_side", dict(base, side="SHORT"))


def test_daily_loss_positive_limit_and_zero_cases():
    t = explain_guard_reason
    assert t("daily_loss", dict(pnl_pct=-5.2, max_pct=5)) == "PnL hari ini \u22125.20%, batas \u22125% (daily_loss)"
    assert "PnL hari ini 0.00%," in t("daily_loss", dict(pnl_pct=-0.004, max_pct=5))
    assert "sisa 1m" in t("sl_cooldown", dict(remaining_s=0, cooldown_min=60))
    assert t("bep_zone", dict(lock_r=0.0, min_r=0.25)).startswith("SL baru mengunci 0.00R,")
    assert "leverage yang dibutuhkan melebihi maksimal 20x" in t(
        "leverage_impossible", dict(max_leverage=20, sl_dist_pct=0.2))


def test_none_detail_values_fall_back():
    for code, d in DETAILS.items():
        k = next(iter(d))
        assert explain_guard_reason(code, dict(d, **{k: None})) == explain_guard_reason(code)


def test_trend_mismatch_format():
    t = explain_guard_reason("trend_mismatch", DETAILS["trend_mismatch"])
    assert t.startswith("AI memilih SHORT, filter tren hanya mengizinkan LONG (tren 4h UP, 1d UP)")


def test_sl_level_formats():
    d = DETAILS["sl_level_invalid"]
    t = lambda **kw: explain_guard_reason("sl_level_invalid", dict(d, **kw))
    assert t().startswith("SL 47,740 tidak di luar asia_low 46,883.6")
    assert "SL < level < entry" in t() and "entry < level < SL" in t(side="SHORT")
    assert t(problem="price", level_price=47785.6).startswith("AI menulis asia_low 47,785.6, sebenarnya 46,883.6")
    assert t(problem="unknown", level="ny_low").startswith("level ny_low tidak dikenal")
    assert t(problem="missing", level=None).startswith("nama atau harga level dasar SL tidak disebut AI")
    assert t(level="today_high", actual=48274.2).startswith("today_high 48,274.2 tidak di bawah entry 48,066.3")
    assert t(side="SHORT", stop_loss=48300, actual=47785.6, level="london_low").startswith(
        "london_low 47,785.6 tidak di atas entry 48,066.3")
