import pytest

from bot.engine.scenario import (
    ARMED, DROPPED, EXPIRED, INVALID, SCENARIO_TTL_S, WAITING, Scenario, confirmed, on_missed_minute, on_price,
)
from bot.market.types import Candle

T = 1_797_000_000 // 900 * 900


def flip(p):
    return 200 - p


def make(side="LONG", **kw):
    """LONG: zona 99-100, konfirmasi 101, batal 98. SHORT cermin di sekitar 100."""
    lv = dict(zone_low=99.0, zone_high=100.0, confirm_price=101.0, stop_loss=97.0, take_profit=110.0, invalid_price=98.0)
    if side == "SHORT":
        lv = dict(zone_low=100.0, zone_high=101.0, confirm_price=99.0, stop_loss=103.0, take_profit=90.0,
                  invalid_price=102.0)
    return Scenario(side=side, ts=T, renewed_ts=T, **{**lv, **kw})


def candle(o, h, l, c, t=T, side="LONG"):
    if side == "SHORT":
        o, h, l, c = flip(o), flip(l), flip(h), flip(c)
    return Candle(t, o, h, l, c, 1.0)


def px(side, p):
    return p if side == "LONG" else flip(p)


both = pytest.mark.parametrize("side", ["LONG", "SHORT"])


@both
def test_touch_then_close_beyond_confirm(side):
    sc = make(side)
    assert on_price(sc, px(side, 102.0), T + 10) is None and sc.state == WAITING
    assert on_price(sc, px(side, 100.0), T + 20) == ARMED and sc.touched_ts == T + 20
    assert on_price(sc, px(side, 99.5), T + 30) is None  # hanya berubah sekali
    assert not confirmed(sc, candle(100, 101.5, 99.5, 100.9, side=side))
    assert confirmed(sc, candle(100.9, 102, 100.5, 101.2, T + 900, side))


@both
def test_jump_through_zone_and_invalid_is_invalid(side):
    sc = make(side)
    on_price(sc, px(side, 102.0), T + 10)
    assert on_price(sc, px(side, 97.0), T + 20) == INVALID
    assert not confirmed(sc, candle(100, 103, 99, 102, T + 900, side))


@both
def test_jump_through_zone_only_counts_as_touch(side):
    sc = make(side)
    on_price(sc, px(side, 100.5), T + 10)
    assert on_price(sc, px(side, 98.5), T + 20) == ARMED


@both
def test_breakout_zone_reached_from_the_other_side(side):
    sc = make(side)
    assert on_price(sc, px(side, 98.5), T + 10) is None  # di bawah resistance, belum menyentuh
    assert on_price(sc, px(side, 99.2), T + 20) == ARMED


@both
def test_one_candle_can_touch_and_confirm(side):
    assert confirmed(make(side), candle(100.5, 102, 99.5, 101.2, side=side))


@both
def test_close_beyond_confirm_without_touch_is_nothing(side):
    assert not confirmed(make(side), candle(100.8, 102, 100.4, 101.2, side=side))


@both
def test_candle_through_invalid_ends_the_scenario(side):
    sc = make(side)
    assert not confirmed(sc, candle(100.5, 102, 97.9, 101.2, side=side)) and sc.state == INVALID


@both
def test_high_and_low_from_before_the_plan_do_not_count(side):
    sc = make(side)
    sc.ts = T + 300  # ditulis di tengah candle: sentuhan dan tembusan bisa lebih tua dari rencananya
    assert not confirmed(sc, candle(100.5, 102, 97.9, 101.2, side=side)) and sc.state == WAITING
    on_price(sc, px(side, 99.5), T + 400)
    assert confirmed(sc, candle(100.5, 102, 97.9, 101.2, side=side))


@both
def test_candle_closed_before_the_touch_does_not_confirm(side):
    sc = make(side)
    on_price(sc, px(side, 99.5), T + 903)  # candle T sudah tutup, pemeriksaannya baru jalan beberapa detik kemudian
    assert not confirmed(sc, candle(100.8, 102, 100.4, 101.2, side=side))
    assert confirmed(sc, candle(100.8, 102, 100.4, 101.2, T + 900, side))


@both
def test_expires_two_hours_after_last_renewal(side):
    sc = make(side)
    assert on_price(sc, px(side, 102.0), T + SCENARIO_TTL_S - 1) is None
    sc.renewed_ts = T + 3600
    assert on_price(sc, px(side, 102.0), T + SCENARIO_TTL_S) is None
    assert on_price(sc, px(side, 99.5), T + 3600 + SCENARIO_TTL_S) == EXPIRED
    assert on_price(sc, px(side, 97.0), T + 3600 + SCENARIO_TTL_S + 1) is None  # yang sudah selesai tidak berubah


LATER = T + 10 * 900  # tutup 15 menit terbaru, jauh sesudah candle yang diuji


@both
def test_missed_minutes_follow_the_live_rules(side):
    sc = make(side)
    assert on_missed_minute(sc, candle(102, 102.5, 100.5, 102, T + 60, side), LATER) is None and sc.state == WAITING
    assert on_missed_minute(sc, candle(102, 102, 99.5, 100, T + 120, side), LATER) == ARMED
    assert sc.touched_ts == T + 179  # paling lambat di menit itu
    assert on_missed_minute(sc, candle(100, 100, 97.9, 99, T + 180, side), LATER) == INVALID


@both
def test_missed_minute_through_zone_and_invalid_is_invalid(side):
    sc = make(side)
    assert on_missed_minute(sc, candle(102, 102, 97.5, 101, T + 60, side), LATER) == INVALID


@both
def test_missed_jump_between_two_minutes_counts_as_touch(side):
    sc = make(side)
    on_missed_minute(sc, candle(102, 102, 102, 102, T + 60, side), LATER)
    assert on_missed_minute(sc, candle(98.5, 98.6, 98.4, 98.5, T + 120, side), LATER) == ARMED


@both
def test_minute_before_the_plan_is_ignored(side):
    sc = make(side)
    sc.ts = sc.renewed_ts = T + 62
    assert on_missed_minute(sc, candle(99, 102, 97, 97.5, T, side), LATER) is None and sc.state == WAITING


@both
def test_minute_the_plan_was_written_counts_its_close_only(side):
    sc = make(side)
    sc.ts = sc.renewed_ts = T + 20
    assert on_missed_minute(sc, candle(102, 102, 97, 101.5, T, side), LATER) is None and sc.state == WAITING


@both
@pytest.mark.parametrize("last_close,expected", [(T + 900, None), (T + 1800, DROPPED)])
def test_missed_confirmation_is_dropped_unless_it_is_the_newest_close(side, last_close, expected):
    sc = make(side)
    on_price(sc, px(side, 100.0), T + 20)
    assert on_missed_minute(sc, candle(101, 101.5, 100.9, 101.2, T + 840, side), last_close) == expected
    assert sc.state == (expected or ARMED)


@both
def test_missed_minutes_expire_the_scenario(side):
    sc = make(side)
    last = T + SCENARIO_TTL_S
    assert on_missed_minute(sc, candle(102, 102, 102, 102, last - 60, side), last) is None
    assert on_missed_minute(sc, candle(102, 102, 99.5, 102, last, side), last) == EXPIRED
