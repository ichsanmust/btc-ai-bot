import random
from bisect import bisect_left
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from bot.backtest.alt_engine import ALT_ALL, ALT_SCAN, AltConfig, api_fees, arms, run_alt
from bot.backtest.data import IS_END, IS_START, Bars, load_data
from bot.backtest.engine import run
from bot.broker import FeeConfig
from bot.engine.t1_baseline import t1_arm
from bot.replay.data import DataMissing

H4 = 14400
M1 = int(datetime(2024, 3, 1, tzinfo=timezone.utc).timestamp())
M2 = int(datetime(2024, 4, 1, tzinfo=timezone.utc).timestamp())
T0 = M1 - 200 * H4  # 200 candle pemanasan


def cut(b, lo, hi):
    i, j = bisect_left(b.time, lo), bisect_left(b.time, hi)
    return Bars(b.time[i:j], b.open[i:j], b.high[i:j], b.low[i:j], b.close[i:j], b.volume[i:j], b.period)


class FakeStore:
    def __init__(self):
        self.d4, self.d5, self.f = {}, {}, {}

    def add(self, symbol, path, funding=()):
        """path: close per candle 4h mulai T0. Candle 5m bergerak lurus dari close sebelumnya ke close ini."""
        r4, r5, prev = [], [], path[0]
        for i, c in enumerate(path):
            t = T0 + i * H4
            hi, lo = max(prev, c) * 1.01, min(prev, c) * 0.99
            r4.append(dict(time=t, open=prev, high=hi, low=lo, close=c, volume=1))
            if t >= M1:
                p = prev
                for j in range(48):
                    q = prev + (c - prev) * (j + 1) / 48
                    r5.append(dict(time=t + j * 300, open=p, high=min(hi, max(p, q) * 1.0005),
                                   low=max(lo, min(p, q) * 0.9995), close=q, volume=1))
                    p = q
            prev = c
        self.d4[symbol], self.d5[symbol] = Bars.from_rows(r4, H4), Bars.from_rows(r5, 300)
        self.f[symbol] = list(funding)

    def bars(self, symbol, interval):
        return self.d4[symbol]

    def bars_5m(self, symbol, start, end):
        return cut(self.d5[symbol], start, end)

    def funding(self, symbol):
        return self.f[symbol]


def coin_path(drift, after, base=100.0):
    """200 candle naik pelan sebesar `drift` total, lalu 5 candle datar, lalu `after` (faktor terhadap base akhir)."""
    warm = [base * (1 + drift * i / 199) for i in range(200)]
    top = warm[-1]
    return warm + [top * 0.99] * 5 + [top * x for x in after]


FLAT_BTC = [50000.0 + i for i in range(400)]  # naik sangat pelan: tren bukan DOWN
JUMP = [1.05] * 4  # tembus di candle ke-6 setelah M1, lalu diam



def store_with(coins, btc=FLAT_BTC):
    s = FakeStore()
    s.add("BTCUSDT", btc)
    for k, p in coins.items():
        s.add(k, p)
    return s


def go(s, symbols, cfg=ALT_SCAN, end=M1 + 9 * H4):
    return run_alt(s, {M1: symbols, M2: symbols}, cfg, M1, end)


def test_arms_equal_t1_arm():
    rng, p, rows = random.Random(7), 100.0, []
    for i in range(200):
        c = p * (1 + rng.uniform(-0.03, 0.03))
        rows.append(dict(time=i * H4, open=p, high=max(p, c) * 1.01, low=min(p, c) * 0.99, close=c, volume=1))
        p = c
    b = Bars.from_rows(rows, H4)
    cs = [b.candle(i) for i in range(200)]
    assert arms(b) == [t1_arm(cs[:k + 1]) for k in range(200)]


def test_max_three_positions_strongest_first():
    # urutan volume sengaja kebalikan dari kekuatan
    s = store_with({f"C{i}USDT": coin_path(0.1 * i, JUMP) for i in range(1, 6)})
    r = go(s, [f"C{i}USDT" for i in range(1, 6)], end=M1 + 6 * H4)
    assert {t.symbol for t in r.trades} == {"C5USDT", "C4USDT", "C3USDT"}
    assert r.rejections["slot_penuh"] == 2


def test_btc_down_blocks_entry():
    s = store_with({"AUSDT": coin_path(0.2, JUMP)}, btc=[50000.0 * (1 - 0.002 * i) for i in range(210)])
    r = go(s, ["AUSDT"])
    assert r.trades == [] and r.rejections["btc_down"] >= 1
    assert len(go(s, ["AUSDT"], ALT_ALL).trades) == 1


def test_top_k_limits_arms():
    coins = {f"S{i}USDT": coin_path(0.5 + 0.01 * i, [0.98] * 4) for i in range(10)}
    s = store_with({**coins, "WUSDT": coin_path(0.05, JUMP)})
    assert go(s, [*coins, "WUSDT"]).trades == []
    assert [t.symbol for t in go(s, [*coins, "WUSDT"], ALT_ALL).trades] == ["WUSDT"]


def test_risk_and_fee_by_rank():
    s = store_with({"AUSDT": coin_path(0.2, JUMP)})
    t = go(s, ["AUSDT"]).trades[0].trade
    assert t.risk_usdt == pytest.approx(5.0)
    assert (api_fees(10).slippage_pct, api_fees(11).slippage_pct, api_fees(11, 2).slippage_pct) == (0.05, 0.10, 0.20)
    assert (api_fees(1).taker_pct, api_fees(1).maker_pct) == (0.08, 0.06)


def test_delisted_position_closed():
    s = store_with({"AUSDT": coin_path(0.2, JUMP)})
    r = go(s, ["AUSDT"], end=M1 + 20 * H4)
    (a,) = r.trades
    assert a.trade.exit_reason == "DELIST"
    assert a.trade.exit_price == pytest.approx(s.d5["AUSDT"].close[-1] * 0.99)
    assert a.trade.closed_ts == s.d5["AUSDT"].time[-1] + 300


def test_gap_in_5m_does_not_shift_other_coins():
    coins = {"AUSDT": coin_path(0.2, JUMP), "BUSDT": coin_path(0.3, JUMP)}
    want = [t.trade.r for t in go(store_with(coins), ["AUSDT", "BUSDT"]).trades if t.symbol == "BUSDT"]
    s = store_with(coins)
    a, lo, hi = s.d5["AUSDT"], M1 + 6 * H4, M1 + 6 * H4 + 3600
    left, right = cut(a, 0, lo), cut(a, hi, 2 ** 40)
    s.d5["AUSDT"] = Bars(*[getattr(left, f) + getattr(right, f)
                           for f in ("time", "open", "high", "low", "close", "volume")], 300)
    r = go(s, ["AUSDT", "BUSDT"])
    # risk per trade memakai ekuitas yang sama, jadi R koin B tidak berubah
    assert [t.trade.r for t in r.trades if t.symbol == "BUSDT"] == pytest.approx(want)
    assert len(r.trades) == 2


def test_position_survives_leaving_universe():
    n_to_m2 = (M2 - M1) // H4
    lead = n_to_m2 - 3  # tembus 3 candle sebelum April
    warm = [100 * (1 + 0.2 * i / 199) for i in range(200)]
    path = warm + [warm[-1] * 0.99] * lead + [warm[-1] * 1.05] * 8 + [warm[-1] * 0.8] * 3 + [warm[-1] * 1.3] * 5
    s = store_with({"AUSDT": path})
    r = run_alt(s, {M1: ["AUSDT"], M2: []}, ALT_SCAN, M1, M2 + 14 * H4)
    (a,) = r.trades
    assert a.trade.filled_ts < M2 < a.trade.closed_ts and a.trade.exit_reason == "SL"


def test_no_lookahead():
    coins = {f"C{i}USDT": coin_path(0.1 * i, [1.05, 1.06, 1.07, 1.02]) for i in range(1, 6)}
    t = M1 + 6 * H4
    a = go(store_with(coins), list(coins))
    s = store_with({k: p[:206] + [x * (0.7 if i % 2 else 1.4) for i, x in enumerate(p[206:])]
                    for k, p in coins.items()}, btc=FLAT_BTC[:206] + [30000.0] * 100)
    b = go(s, list(coins))

    def early(r):
        return [(x.symbol, x.trade.filled_ts, x.trade.fill_price) for x in r.trades if x.trade.filled_ts < t]
    assert early(a) and early(a) == early(b)


def test_funding_charged_to_long():
    s = store_with({"AUSDT": coin_path(0.2, JUMP)})
    free = go(s, ["AUSDT"]).trades[0].trade
    s.f["AUSDT"] = [(M1, 0.5), (M1 + 8 * H4, 0.001)]  # yang pertama sebelum entry: tidak dihitung
    t = go(s, ["AUSDT"]).trades[0].trade
    assert free.funding == 0 and t.funding == pytest.approx(0.001 * t.qty * coin_path(0.2, JUMP)[-1])


def test_margin_cannot_exceed_equity():
    cfg = replace(ALT_SCAN, risk_pct=2.5)  # notional per posisi > separuh ekuitas
    s = store_with({f"C{i}USDT": coin_path(0.1 * i, JUMP) for i in range(1, 4)})
    r = go(s, [f"C{i}USDT" for i in range(1, 4)], cfg, end=M1 + 6 * H4)
    assert len(r.trades) == 1 and r.rejections["margin_habis"] == 2


def test_start_must_align_4h():
    with pytest.raises(ValueError):
        run_alt(store_with({}), {}, ALT_SCAN, M1 + 60, M2)


# ---- paritas dengan mesin BTC lama --------------------------------------------------------------------
class DataStore:
    def __init__(self, d):
        self.d = d

    def bars(self, symbol, interval):
        return self.d.c4h

    def bars_5m(self, symbol, start, end):
        return cut(self.d.c5m, start, end)

    def funding(self, symbol):
        return self.d.funding


@pytest.fixture(scope="module")
def data():
    try:
        return load_data()
    except DataMissing as e:
        pytest.skip(str(e))


class _Everymonth(dict):
    def get(self, key, default=None):
        return ["BTCUSDT"]


@pytest.mark.slow
@pytest.mark.parametrize("period,count", [("IS", 115), ("OOS", 59)])
def test_parity_btc_t1_long(data, period, count):
    last = data.c5m.time[-1] + 300
    lo, hi = (IS_START, IS_END) if period == "IS" else (IS_END, last - last % H4)
    cfg = AltConfig("PARITAS", False, None, 1, 1.0, lambda rank: FeeConfig(0.02, 0.0, 0.02), 0.004)
    want = run(data, "T1-LONG", None, lo, hi).trades
    got = [a.trade for a in run_alt(DataStore(data), _Everymonth(), cfg, lo, hi).trades]
    assert len(want) == count
    assert [(t.filled_ts, t.closed_ts, t.exit_reason) for t in got] == \
           [(t.filled_ts, t.closed_ts, t.exit_reason) for t in want]
    assert [t.r for t in got] == pytest.approx([t.r for t in want], abs=0.01)
