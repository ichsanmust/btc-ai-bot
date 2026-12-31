import random

import pytest

from bot.broker import FeeConfig
from bot.engine.scenario import Scenario
from bot.models import Trade
from bot.risk_guard import (
    EntryProposal,
    check_add,
    check_entry,
    check_plan_entry,
    check_release_tp,
    check_scenario,
    check_tighten_sl,
    fit_tighten_sl,
    net_rr,
    release_lock_sl,
)
from bot.settings_store import BotSettings

S = BotSettings()


def code(result):
    """Reason code of a (code, detail) rejection, None when allowed."""
    return None if result is None else result[0]


def test_market_entry_sized_at_one_percent():
    r = check_entry(EntryProposal("LONG", 100_020, 99_500, 101_400), 100_000, 500, 1000, S, 0.004, 0.2)
    assert r.ok and r.order.order_type == "MARKET"
    assert r.order.entry == 100_000
    assert r.order.risk_usdt == pytest.approx(10.0) and r.order.qty == pytest.approx(10.0 / 500)


def test_limit_when_entry_far():
    r = check_entry(EntryProposal("LONG", 99_800, 99_300, 100_800), 100_000, 500, 1000, S, 0.004, 0.2)
    assert r.ok and r.order.order_type == "LIMIT" and r.order.entry == 99_800


def test_rejects_sl_wrong_side():
    assert check_entry(EntryProposal("LONG", 100_000, 100_400, 101_000), 100_000, 500, 1000, S, 0.004, 0.2).reason == "sl_wrong_side"


def test_rejects_tp_wrong_side():
    assert check_entry(EntryProposal("SHORT", 100_000, 100_500, 100_200), 100_000, 500, 1000, S, 0.004, 0.2).reason == "tp_wrong_side"


def test_rejects_limit_wrong_side():
    r = check_entry(EntryProposal("LONG", 100_800, 100_300, 102_000), 100_000, 500, 1000, S, 0.004, 0.2)
    assert r.reason == "limit_wrong_side"


@pytest.mark.parametrize("sl,reason", [(99_800, "sl_too_close"), (98_000, "sl_too_far")])
def test_sl_distance_bounds(sl, reason):
    assert check_entry(EntryProposal("LONG", 100_000, sl, 104_000), 100_000, 500, 1000, S, 0.004, 0.2).reason == reason


def test_rr_too_low():
    assert check_entry(EntryProposal("LONG", 100_000, 99_500, 100_600), 100_000, 500, 1000, S, 0.004, 0.2).reason == "rr_too_low"


@pytest.mark.parametrize("entry,sl,tp", [(46795.1, 47184.26, 46211.36), (46719.0, 47110.0, 46133.0)])
def test_rr_at_limit_passes_despite_rounding(entry, sl, tp):
    # real SHORT signals rejected on 15 Dec: R:R 1.4999999 and 1.4987 against min 1.5
    assert check_entry(EntryProposal("SHORT", entry, sl, tp), entry, 300, 1000, S, 0.004, 0.2).ok


def test_rr_clearly_below_limit_still_rejected():
    r = check_entry(EntryProposal("SHORT", 46719.0, 47110.0, 46150.0), 46719.0, 300, 1000, S, 0.004, 0.2)
    assert r.reason == "rr_too_low"


def test_leverage_impossible_reason():
    s = BotSettings(max_leverage=1)
    r = check_entry(EntryProposal("LONG", 100_000, 99_500, 101_400), 100_000, 500, 1000, s, 0.004, 0.2)
    assert r.reason == "leverage_impossible"


def test_tighten_rules():
    assert code(check_tighten_sl("LONG", 100_000, 99_000, 99_000, 98_500, 100_500, 500, False)) == "not_tighter"
    assert code(check_tighten_sl("LONG", 100_000, 99_000, 99_000, 100_100, 101_500, 500, False)) == "bep_zone"
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, 100_100, 101_500, 500, True) is None
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, 100_600, 101_500, 500, False) is None
    assert code(check_tighten_sl("LONG", 100_000, 99_000, 99_000, 101_400, 101_500, 500, True)) == "too_close_to_price"


def test_tighten_wrong_side_and_short():
    assert code(check_tighten_sl("LONG", 100_000, 99_000, 99_000, 101_600, 101_500, 500, True)) == "wrong_side"
    assert code(check_tighten_sl("SHORT", 100_000, 101_000, 101_000, 101_500, 99_000, 500, False)) == "not_tighter"
    assert check_tighten_sl("SHORT", 100_000, 101_000, 101_000, 99_400, 98_500, 500, False) is None


def test_release_tp_rules():
    assert code(check_release_tp("LONG", 100_000, 99_000, 101_400, False)) == "not_enough_profit"
    assert check_release_tp("LONG", 100_000, 99_000, 101_600, False) is None
    assert code(check_release_tp("LONG", 100_000, 99_000, 101_600, True)) == "already_released"
    assert release_lock_sl("LONG", 100_000, 99_000, 99_000) == 101_000
    assert release_lock_sl("SHORT", 100_000, 101_000, 99_500) == 99_000


NAN, INF = float("nan"), float("inf")


@pytest.mark.parametrize("entry,sl,tp", [
    (NAN, 99_500, 101_400), (100_000, NAN, 101_400), (100_000, 99_500, NAN),
    (INF, 99_500, 101_400), (100_000, -INF, 101_400), (100_000, 99_500, INF),
])
def test_entry_rejects_non_finite(entry, sl, tp):
    r = check_entry(EntryProposal("LONG", entry, sl, tp), 100_000, 500, 1000, S, 0.004, 0.2)
    assert not r.ok and r.reason == "invalid_number"


@pytest.mark.parametrize("price,atr", [(NAN, 500), (100_000, NAN), (INF, 500)])
def test_entry_rejects_non_finite_market(price, atr):
    r = check_entry(EntryProposal("LONG", 100_000, 99_500, 101_400), price, atr, 1000, S, 0.004, 0.2)
    assert not r.ok and r.reason == "invalid_number"


@pytest.mark.parametrize("new_sl", [NAN, INF, -INF])
def test_tighten_rejects_non_finite(new_sl):
    assert code(check_tighten_sl("LONG", 100_000, 99_000, 99_000, new_sl, 101_500, 500, True)) == "invalid_number"
    assert code(check_tighten_sl("SHORT", 100_000, 101_000, 101_000, new_sl, 98_500, 500, True)) == "invalid_number"


@pytest.mark.parametrize("price", [NAN, INF])
def test_release_tp_rejects_non_finite(price):
    assert code(check_release_tp("LONG", 100_000, 99_000, price, False)) == "invalid_number"


def test_market_drift_toward_tp_falls_back_to_limit_at_ai_entry():
    # Decision #46 (16 Des 22:00): AI SHORT 43439.6 / SL 43950.25 / TP 42571.5 = 1.70R, ATR 510.65.
    # Price fell ~50 USDT (inside the 0.1x ATR market band) while the AI answered: at the live price
    # R:R is ~1.48, so the MARKET order was rejected rr_too_low, while a drift > 51 USDT became a LIMIT.
    p = EntryProposal("SHORT", 43439.6, 43950.25, 42571.5)
    r = check_entry(p, 43390.0, 510.65, 1000, S, 0.004, 0.2)
    assert r.ok and r.order.order_type == "LIMIT" and r.order.entry == 43439.6
    long = check_entry(EntryProposal("LONG", 100_000, 99_500, 100_850), 100_045, 500, 1000, S, 0.004, 0.2)
    assert long.ok and long.order.order_type == "LIMIT" and long.order.entry == 100_000


def test_market_rr_ok_at_live_price_stays_market():
    p = EntryProposal("SHORT", 43439.6, 43950.25, 42571.5)
    r = check_entry(p, 43420.0, 510.65, 1000, S, 0.004, 0.2)
    assert r.ok and r.order.order_type == "MARKET" and r.order.entry == 43420.0


def test_market_drift_no_fallback_when_ai_rr_itself_too_low():
    # AI's own levels are under min R:R: no LIMIT fallback, still rr_too_low.
    r = check_entry(EntryProposal("SHORT", 43439.6, 43950.25, 42800.0), 43400.0, 510.65, 1000, S, 0.004, 0.2)
    assert r.reason == "rr_too_low"


# ---- detail: the numbers behind each rejection (same values the decision used) ----------------------
def _entry(side, entry, sl, tp, price, atr, s=S):
    return check_entry(EntryProposal(side, entry, sl, tp), price, atr, 1000, s, 0.004, 0.2)


def test_rr_too_low_detail_long_market():
    r = _entry("LONG", 100, 90, 112, 100, 10)
    assert r.reason == "rr_too_low"
    assert r.detail == {"rr": pytest.approx(1.2), "min_rr": 1.5, "order_type": "MARKET", "entry": 100,
                        "risk": 10, "reward": 12, "atr1h": 10, "tp_needed": pytest.approx(115), "side": "LONG"}


def test_rr_too_low_detail_short():
    r = _entry("SHORT", 100, 110, 88, 100, 10)
    assert r.reason == "rr_too_low"
    assert r.detail["tp_needed"] == pytest.approx(85) and r.detail["side"] == "SHORT"


def test_rr_too_low_detail_limit():
    r = _entry("LONG", 99_800, 99_300, 100_300, 100_000, 500)
    assert r.reason == "rr_too_low"
    d = r.detail
    assert (d["order_type"], d["entry"], d["risk"], d["reward"]) == ("LIMIT", 99_800, 500, 500)
    assert d["rr"] == pytest.approx(1.0) and d["tp_needed"] == pytest.approx(100_550)


def test_rr_too_low_detail_from_returned_market_result():
    # MARKET re-checked as LIMIT also fails: the returned MARKET result (live price) carries the detail.
    r = _entry("SHORT", 43439.6, 43950.25, 42800.0, 43400.0, 510.65)
    assert r.reason == "rr_too_low"
    d = r.detail
    assert d["order_type"] == "MARKET" and d["entry"] == 43400.0
    assert d["risk"] == pytest.approx(550.25) and d["reward"] == pytest.approx(600.0)
    assert d["rr"] == pytest.approx(600.0 / 550.25)
    assert d["tp_needed"] == pytest.approx(43400.0 - 1.5 * 550.25)


@pytest.mark.parametrize("sl,reason,mult,limit_mult,limit_dist,dist", [
    (99_800, "sl_too_close", 0.4, 0.5, 250, 200),
    (98_000, "sl_too_far", 4.0, 3, 1500, 2000),
])
def test_sl_distance_detail(sl, reason, mult, limit_mult, limit_dist, dist):
    r = _entry("LONG", 100_000, sl, 104_000, 100_000, 500)
    assert r.reason == reason
    assert r.detail == {"sl_dist": dist, "atr1h": 500, "atr_mult": pytest.approx(mult), "limit_mult": limit_mult,
                        "limit_dist": pytest.approx(limit_dist), "entry": 100_000, "order_type": "MARKET"}


def test_wrong_side_details():
    r = _entry("LONG", 100_000, 100_400, 101_000, 100_000, 500)
    assert r.reason == "sl_wrong_side"
    assert r.detail == {"side": "LONG", "entry": 100_000, "level": 100_400, "order_type": "MARKET"}
    r = _entry("SHORT", 100_000, 100_500, 100_200, 100_000, 500)
    assert r.reason == "tp_wrong_side"
    assert r.detail == {"side": "SHORT", "entry": 100_000, "level": 100_200, "order_type": "MARKET"}
    r = _entry("LONG", 100_800, 100_300, 102_000, 100_000, 500)
    assert r.reason == "limit_wrong_side"
    assert r.detail == {"side": "LONG", "limit": 100_800, "price": 100_000}


def test_leverage_impossible_detail():
    r = _entry("LONG", 100_000, 99_500, 101_400, 100_000, 500, BotSettings(max_leverage=1))
    assert r.reason == "leverage_impossible"
    assert r.detail == {"max_leverage": 1, "sl_dist_pct": pytest.approx(0.5)}


def test_invalid_number_and_accept_have_no_detail():
    assert _entry("LONG", NAN, 99_500, 101_400, 100_000, 500).detail is None
    assert _entry("LONG", 100_020, 99_500, 101_400, 100_000, 500).detail is None


def test_tighten_details():
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, 98_500, 100_500, 500, False) == (
        "not_tighter", {"sl_current": 99_000, "new_sl": 98_500, "side": "LONG"})
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, 101_600, 101_500, 500, True) == (
        "wrong_side", {"new_sl": 101_600, "price": 101_500, "side": "LONG"})
    code_, d = check_tighten_sl("LONG", 100_000, 99_000, 99_000, 101_400, 101_500, 500, True)
    assert code_ == "too_close_to_price"
    assert d == {"dist": 100, "atr1h": 500, "atr_mult": pytest.approx(0.2), "limit_mult": 0.3,
                 "limit_dist": pytest.approx(150)}
    code_, d = check_tighten_sl("LONG", 100_000, 99_000, 99_000, 100_100, 101_500, 500, False)
    assert code_ == "bep_zone" and d == {"lock_r": pytest.approx(0.1), "min_r": 0.5}
    code_, d = check_tighten_sl("SHORT", 100_000, 101_000, 101_000, 99_900, 98_500, 500, False)
    assert code_ == "bep_zone" and d["lock_r"] == pytest.approx(0.1)
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, NAN, 101_500, 500, True) == ("invalid_number", None)


def test_release_tp_details():
    code_, d = check_release_tp("LONG", 100_000, 99_000, 101_400, False)
    assert code_ == "not_enough_profit" and d == {"profit_r": pytest.approx(1.4), "need_r": 1.5}
    assert check_release_tp("LONG", 100_000, 99_000, 101_600, True) == ("already_released", None)
    assert check_release_tp("LONG", 100_000, 99_000, NAN, False) == ("invalid_number", None)


def test_zero_atr_detail_does_not_raise():
    # check_entry accepts atr 0 (finite): still sl_too_far as before, ratio unknown instead of a crash
    r = _entry("LONG", 100_000, 99_500, 101_400, 100_000, 0)
    assert r.reason == "sl_too_far" and r.detail["atr_mult"] is None


def test_routine_tighten_needs_r_now_1():
    code_, d = check_tighten_sl("LONG", 100_000, 99_000, 99_000, 100_300, 100_990, 500, False)
    assert code_ == "r_too_low" and d == {"r_now": pytest.approx(0.99), "min_r": 1.0}
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, 100_600, 101_000, 500, False) is None


def test_routine_tighten_short_r_now():
    assert code(check_tighten_sl("SHORT", 100_000, 101_000, 101_000, 99_700, 99_010, 500, False)) == "r_too_low"
    assert check_tighten_sl("SHORT", 100_000, 101_000, 101_000, 99_400, 99_000, 500, False) is None


def test_routine_lock_must_exceed_half_r():
    code_, d = check_tighten_sl("LONG", 100_000, 99_000, 99_000, 100_500, 101_500, 500, False)
    assert code_ == "bep_zone" and d["min_r"] == 0.5
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, 100_510, 101_500, 500, False) is None


def test_emergency_tighten_ignores_r_now():
    assert check_tighten_sl("LONG", 100_000, 99_000, 99_000, 99_500, 100_200, 500, True) is None


# ---- AI Perencana ------------------------------------------------------------------
FREE = FeeConfig(0.0, 0.0, 0.0)
MEXC = FeeConfig(0.08, 0.06, 0.02)


def scenario(side="LONG", **kw):
    lv = dict(zone_low=99.0, zone_high=100.0, confirm_price=101.0, stop_loss=97.0, take_profit=110.0, invalid_price=98.0)
    if side == "SHORT":
        lv = dict(zone_low=100.0, zone_high=101.0, confirm_price=99.0, stop_loss=103.0, take_profit=90.0,
                  invalid_price=102.0)
    return Scenario(side=side, ts=0, renewed_ts=0, **{**lv, **kw})


def test_net_rr():
    assert net_rr("LONG", 100, 99, 102, FREE) == pytest.approx(2)
    assert net_rr("SHORT", 100, 101, 98, FREE) == pytest.approx(2)
    assert net_rr("LONG", 100, 99, 102, MEXC) == pytest.approx((2 - 0.1 - 0.0612) / (1 + 0.1 + 0.099), abs=0.001)


@pytest.mark.parametrize("side,price", [("LONG", 101.5), ("SHORT", 98.5)])
def test_good_scenario_passes(side, price):
    assert check_scenario(scenario(side), price, 2.0, S, FREE) is None


@pytest.mark.parametrize("change,price,atr,reason", [
    ({"zone_low": float("nan")}, 101.5, 2.0, "invalid_number"),
    ({"zone_low": 100.0}, 101.5, 2.0, "zone_invalid"),
    ({}, 101.5, 0.9, "zone_too_wide"),
    ({"confirm_price": 98.5}, 101.5, 2.0, "confirm_wrong_side"),
    ({"confirm_price": 110.0}, 101.5, 2.0, "confirm_wrong_side"),
    ({"invalid_price": 99.5}, 101.5, 2.0, "invalid_level_wrong"),
    ({"stop_loss": 98.5}, 101.5, 2.0, "invalid_level_wrong"),
    ({}, 98.0, 2.0, "invalid_level_wrong"),  # harga sekarang sudah melewatinya
    ({}, 101.5, 1.2, "sl_too_far"),
    ({}, 101.5, 9.0, "sl_too_close"),
    ({"take_profit": 106.0}, 101.5, 2.0, "net_rr_too_low"),
])
def test_bad_scenario_reasons(change, price, atr, reason):
    assert code(check_scenario(scenario(**change), price, atr, S, FREE)) == reason


def test_scenario_rr_counts_costs():
    sc = scenario(take_profit=107.1)  # 6,1 / 4 = 1,525 sebelum biaya
    assert check_scenario(sc, 101.5, 2.0, S, FREE) is None
    assert code(check_scenario(sc, 101.5, 2.0, S, MEXC)) == "net_rr_too_low"


def test_plan_entry_is_market_at_the_live_price():
    r = check_plan_entry(scenario(), 101.4, 2.0, 1000, S, 0.004, 0.2, FREE)
    assert r.ok and (r.order.order_type, r.order.entry, r.order.risk_usdt) == ("MARKET", 101.4, 10.0)


def test_plan_entry_rejected_when_price_ran_away():
    assert check_plan_entry(scenario(), 103.0, 2.0, 1000, S, 0.004, 0.2, FREE).reason == "net_rr_too_low"  # 7 / 6
    assert check_plan_entry(scenario(), 96.0, 2.0, 1000, S, 0.004, 0.2, FREE).reason == "sl_wrong_side"


def position(side="LONG", **kw):
    m = 1 if side == "LONG" else -1
    f = dict(side=side, fill_price=100.0, sl_initial=100.0 - 10 * m, sl_current=100.0 - 10 * m, tp=None, qty=1.0,
             qty_open=1.0, leverage=1, partial_done=False)
    return Trade(**{**f, **kw})


def add(t, price, atr=10.0, s=S, fees=FREE, equity=1000):
    return check_add(t, price, atr, equity, s, 0.004, 0.2, fees)


@pytest.mark.parametrize("price,new_sl", [(110.0, 105.0), (120.0, 115.0)])
def test_add_locks_half_r_or_stays_half_r_behind(price, new_sl):
    rejected, order = add(position(), price)
    assert rejected is None and order.new_sl == pytest.approx(new_sl)
    rejected, order = add(position("SHORT"), 200 - price)
    assert rejected is None and order.new_sl == pytest.approx(200 - new_sl)


@pytest.mark.parametrize("price", [110.0, 113.0, 120.0, 135.0])
def test_add_never_ends_below_a_quarter_r_at_the_new_sl(price):
    _, o = add(position(), price)
    assert (o.new_sl - 100) + 0.5 * (o.new_sl - price) >= 2.5 - 1e-9  # 1R = 10


def test_add_keeps_a_tighter_sl():
    rejected, order = add(position(sl_current=107.0), 110.0, atr=9.0)
    assert rejected is None and order.new_sl == 107.0


@pytest.mark.parametrize("t,price,atr,reason", [
    (position(), 109.9, 10.0, "add_not_enough_profit"),
    (position(added_ts=1, base_price=90.0), 130.0, 10.0, "add_done"),
    (position(partial_done=True), 110.0, 10.0, "add_after_partial"),
    (position(), 110.0, 20.0, "too_close_to_price"),
    (position(tp=113.0), 110.0, 10.0, "net_rr_too_low"),
    (position(), 110.0, float("nan"), "invalid_number"),
])
def test_add_reasons(t, price, atr, reason):
    rejected, order = add(t, price, atr)
    assert code(rejected) == reason and order is None


def test_add_with_a_far_tp_passes():
    assert add(position(tp=118.0), 110.0)[0] is None


def test_add_respects_max_leverage_and_liquidation():
    s = BotSettings(max_leverage=2)
    assert add(position(), 110.0, s=s, equity=100)[1].leverage == 2  # 155 USDT dari saldo 100
    assert code(add(position(), 110.0, s=s, equity=60)[0]) == "leverage_impossible"


def test_tighten_sl_too_close_moves_to_the_minimum_distance():
    """Trade #31, 30 Des 22:00: 114.7 from the price while 0.3x ATR is 123.68; the price had moved while the AI answered."""
    args = ("LONG", 48_686.6, 48_380.0, 48_380.0)
    assert code(check_tighten_sl(*args, 48_974.4, 49_089.1, 412.27857, False)) == "too_close_to_price"
    assert fit_tighten_sl(*args, 48_974.4, 49_089.1, 412.27857, False) == (48_965.4, None)
    assert fit_tighten_sl("SHORT", 100_000, 101_000, 101_000, 98_550.0, 98_500, 501, False) == (98_650.3, None)


def test_fit_tighten_sl_keeps_an_allowed_sl():
    assert fit_tighten_sl("LONG", 100_000, 99_000, 99_000, 100_600.123, 101_500, 500, False) == (100_600.123, None)


@pytest.mark.parametrize("sl_current, new_sl, price, emergency, reason", [
    (101_380.0, 101_400.0, 101_500, True, "too_close_to_price"),   # digeser berarti melonggarkan SL
    (99_000.0, 100_550.0, 100_600, False, "too_close_to_price"),   # untung belum +1R
    (99_000.0, 101_600.0, 101_500, True, "wrong_side"),
    (99_000.0, 100_100.0, 101_500, False, "bep_zone"),
    (99_000.0, 98_500.0, 101_500, True, "not_tighter"),
])
def test_fit_tighten_sl_still_rejects_with_the_reason_of_the_asked_sl(sl_current, new_sl, price, emergency, reason):
    args = ("LONG", 100_000, 99_000, sl_current, new_sl, price, 500, emergency)
    sl, rejected = fit_tighten_sl(*args)
    assert sl == new_sl and rejected[0] == reason and rejected == check_tighten_sl(*args)


def test_fit_tighten_sl_after_moving_must_still_lock_profit():
    """+1.05R with a wide ATR: the minimum distance would lock only +0.45R, so a routine check still refuses."""
    assert fit_tighten_sl("LONG", 100_000, 99_000, 99_000, 100_700, 101_050, 2_000, False)[1][0] == "too_close_to_price"
    assert fit_tighten_sl("LONG", 100_000, 99_000, 99_000, 100_700, 101_050, 2_000, True) == (100_450.0, None)


def test_fit_tighten_sl_is_only_for_locking_profit():
    """An emergency check on a losing position: moving the SL would only make a small bounce close it at a loss."""
    assert fit_tighten_sl("LONG", 100_000, 99_000, 99_000, 99_190, 99_200, 500, True)[1][0] == "too_close_to_price"
    assert fit_tighten_sl("SHORT", 100_000, 101_000, 101_000, 100_810, 100_800, 500, True)[1][0] == "too_close_to_price"


def test_fit_tighten_sl_is_not_refused_by_float_rounding():
    """price + 0.3x ATR falls exactly on a 0.1 step, but its float distance is 1e-11 short."""
    sl, rejected = fit_tighten_sl("SHORT", 117_000, 117_500, 117_500, 115_900, 115_796.1, 826, False)
    assert rejected is None and sl == pytest.approx(116_044.0)


def test_fitted_sl_always_passes_the_guard():
    rnd, fitted = random.Random(1), 0
    for _ in range(3000):
        side, d = rnd.choice((("LONG", 1), ("SHORT", -1)))
        entry, risk, atr = 50_000 + rnd.random() * 999, 100 + rnd.random() * 900, 100 + rnd.random() * 900
        price = entry + d * risk * rnd.uniform(0.5, 4)
        args = (side, entry, entry - d * risk, entry - d * risk * rnd.uniform(-2, 1))
        asked, emergency = price - d * atr * rnd.uniform(0, 0.4), rnd.random() < 0.5
        sl, rejected = fit_tighten_sl(*args, asked, price, atr, emergency)
        if rejected is None:
            assert check_tighten_sl(*args, sl, price, atr, emergency) is None
            assert d * (asked - sl) >= 0  # tidak pernah lebih dekat ke harga daripada yang diminta AI
            fitted += sl != asked
        elif rejected[0] == "too_close_to_price":  # sedikit lebih jauh dari jarak minimal pun tidak boleh
            far = price - d * (0.3 * atr + 0.3)
            assert check_tighten_sl(*args, far, price, atr, emergency) is not None or d * (far - entry) <= 0.3
    assert fitted > 500
