import io
import zipfile
from datetime import datetime, timezone

from bot.backtest.alt_archive import parse_klines
from bot.backtest.alt_universe import EXCLUDE, drop_delisted, month_starts, monthly_universe
from bot.backtest.data import Bars

DAY = 86400


def ts(y, m, d=1):
    return int(datetime(y, m, d, tzinfo=timezone.utc).timestamp())


M = ts(2020, 6)
NEXT = ts(2020, 7)


def daily(start, end, vol=100.0, boost_from=None, boost=1000.0):
    times = list(range(start, end, DAY))
    vols = [vol * boost if boost_from is not None and t >= boost_from else vol for t in times]
    ones = [1.0] * len(times)
    return Bars(times, ones, ones, ones, ones, vols, DAY)


def test_month_starts():
    assert month_starts(ts(2020, 11), ts(2021, 2)) == [ts(2020, 11), ts(2020, 12), ts(2021, 1)]
    assert month_starts(ts(2020, 11, 15), ts(2020, 12, 2)) == [ts(2020, 11), ts(2020, 12)]
    assert month_starts(M, M) == []


def test_uses_only_previous_30_days():
    base = {"AUSDT": daily(ts(2020, 1), ts(2020, 8), vol=10), "BUSDT": daily(ts(2020, 1), ts(2020, 8), vol=20)}
    boosted = {**base, "AUSDT": daily(ts(2020, 1), ts(2020, 8), vol=10, boost_from=M)}
    before = monthly_universe(base, [M, NEXT])
    after = monthly_universe(boosted, [M, NEXT])
    assert after[M] == before[M] == ["BUSDT", "AUSDT"]
    assert after[NEXT] == ["AUSDT", "BUSDT"]


def test_volume_window_is_30_days():
    old_spike = daily(ts(2020, 1), ts(2020, 7), vol=10)
    old_spike.volume[old_spike.time.index(M - 31 * DAY)] = 1e9
    got = monthly_universe({"AUSDT": old_spike, "BUSDT": daily(ts(2020, 1), ts(2020, 7), vol=11)}, [M])
    assert got[M] == ["BUSDT", "AUSDT"]


def test_min_history():
    data = {"YOUNGUSDT": daily(M - 59 * DAY, NEXT), "OLDUSDT": daily(M - 60 * DAY, NEXT)}
    assert monthly_universe(data, [M])[M] == ["OLDUSDT"]


def test_delisted_coin_leaves_next_month():
    data = {"DEADUSDT": daily(ts(2020, 1), M - DAY), "LIVEUSDT": daily(ts(2020, 1), M)}
    assert monthly_universe(data, [M])[M] == ["LIVEUSDT"]


def test_excluded_never_selected():
    data = {"BTCUSDT": daily(ts(2020, 1), NEXT, vol=1e12), "USDCUSDT": daily(ts(2020, 1), NEXT, vol=1e11),
            "AUSDT": daily(ts(2020, 1), NEXT)}
    assert {"BTCUSDT", "USDCUSDT", "PAXGUSDT", "TSLAUSDT"} <= EXCLUDE
    assert monthly_universe(data, [M])[M] == ["AUSDT"]


def test_rank_order_and_limit():
    data = {f"C{i:02d}USDT": daily(ts(2020, 1), NEXT, vol=i + 1) for i in range(40)}
    got = monthly_universe(data, [M])[M]
    assert got == [f"C{i:02d}USDT" for i in range(39, 9, -1)]


def test_tie_broken_by_name():
    data = {s: daily(ts(2020, 1), NEXT) for s in ("ZUSDT", "AUSDT", "MUSDT")}
    assert monthly_universe(data, [M], n=2)[M] == ["AUSDT", "MUSDT"]


def test_flat_candles_after_delisting_are_not_trading():
    """Binance tetap menerbitkan candle datar volume 0 setelah delisting."""
    stop = ts(2020, 5, 15)
    lines = [f"{t * 1000},1,1,1,1,{v},0,{v},0,0,0,0"
             for t in range(ts(2020, 1), NEXT, DAY) for v in [1e9 if t < stop else 0]]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.csv", "\n".join(lines))
    data = {"DEADUSDT": parse_klines(buf.getvalue(), DAY, quote_volume=True), "AUSDT": daily(ts(2020, 1), NEXT)}
    got = monthly_universe(data, [ts(2020, 5), M])
    assert got[ts(2020, 5)] == ["DEADUSDT", "AUSDT"]
    assert got[M] == ["AUSDT"]


def test_drop_delisted_keeps_only_coins_still_trading():
    d = {"AUSDT": daily(ts(2020, 1), ts(2020, 8)), "MATIUSDT": daily(ts(2020, 1), ts(2020, 7, 31), vol=900.0),
         "KOSONGUSDT": daily(M, M)}
    assert list(drop_delisted(d)) == ["AUSDT"]
    assert monthly_universe(drop_delisted(d), [M]) == {M: ["AUSDT"]}  # hilang juga dari bulan saat masih hidup
    assert drop_delisted({}) == {}
