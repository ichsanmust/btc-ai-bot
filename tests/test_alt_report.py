import csv
import json
from datetime import datetime, timezone

import pytest

from bot.backtest import alt_report as ar
from bot.backtest.alt_engine import AltResult, AltTrade
from bot.backtest.sim import SimTrade

CRITERIA = 5


def ts(y, m=1, d=1):
    return int(datetime(y, m, d, tzinfo=timezone.utc).timestamp())


def trade(symbol, r, closed, rank=1):
    """Trade LONG dengan `r` persis (risiko 1 USDT, tanpa biaya)."""
    t = SimTrade("ALT", "LONG", 100.0, 99.0, 99.0, 102.0, 1.0, 1.0, 50.0, closed - 3600, closed + 3600)
    t.closed_ts, t.exit_price, t.exit_reason = closed, 100.0 + r, "TP" if r > 0 else "SL"
    t.r = t.pnl = r
    return AltTrade(symbol, rank, t)


def spread(n_win, win, n_loss, loss, year=2024, coins=5):
    rs = [win] * n_win + [-loss] * n_loss
    return [trade(f"C{i % coins}USDT", r, ts(year, 1 + i % 12, 2)) for i, r in enumerate(rs)]


GOOD_IS = spread(60, 1.0, 40, 0.5, year=2021) + spread(60, 1.0, 40, 0.5, year=2022)
GOOD_OOS = spread(60, 1.0, 40, 0.5, year=2024) + spread(30, 1.0, 20, 0.5, year=2025)


def failed(is_, oos):
    ok, rows = ar.verdict(is_, oos)
    assert len(rows) == CRITERIA
    assert ok == all(p for _, p, _ in rows)
    return [i for i, (_, p, _) in enumerate(rows) if not p]


def test_verdict_all_pass():
    assert failed(GOOD_IS, GOOD_OOS) == []


def test_verdict_pf():
    # 119 menang @1, 100 kalah @1: PF 1,19 (rata-rata R juga kecil, jadi kriteria 3 ikut gagal)
    assert 0 in failed(GOOD_IS, spread(119, 1.0, 100, 1.0))
    # PF tepat 1,2 lolos
    assert 0 not in failed(GOOD_IS, spread(120, 1.0, 100, 1.0))


def test_verdict_min_trades():
    assert failed(GOOD_IS, spread(60, 1.0, 39, 0.5)) == [1]
    assert failed(GOOD_IS, spread(60, 1.0, 40, 0.5)) == []


def test_verdict_avg_r():
    # 100 trade, total 14,1R dan PF tinggi
    assert failed(GOOD_IS, spread(50, 0.782, 50, 0.5)) == [2]
    assert failed(GOOD_IS, spread(50, 0.784, 50, 0.5)) == []


def test_verdict_one_coin():
    base = [trade(f"C{i % 5}USDT", -0.1, ts(2024, 1 + i % 12, 2)) for i in range(100)]
    big = [trade("MOONUSDT", 5.0, ts(2024, 3, 3)) for _ in range(20)]
    assert failed(GOOD_IS, base + big) == [3]


def test_verdict_one_year():
    good_2024 = spread(60, 1.0, 40, 0.5)  # +40R
    bad_2021 = [trade(f"C{i % 5}USDT", -0.3, ts(2021, 1 + i % 12, 2)) for i in range(100)]
    assert failed(bad_2021, good_2024) == [4]
    assert failed([], good_2024) == [4]
    assert failed([trade("C0USDT", 1.0, ts(2022, 2))], good_2024) == []


def test_verdict_empty_fails():
    ok, rows = ar.verdict([], [])
    assert not ok and len(rows) == CRITERIA and not any(p for _, p, _ in rows)


def test_monthly_t_stat():
    trades = [trade("AUSDT", r, ts(2024, m, 5)) for m, r in ((1, 1.0), (2, 2.0), (3, 3.0))]
    assert ar.monthly_t_stat(trades) == pytest.approx(3.4641, abs=1e-3)


def test_monthly_t_stat_counts_empty_months():
    trades = [trade("AUSDT", 3.0, ts(2023, 12, 5)), trade("AUSDT", 3.0, ts(2024, 2, 5))]
    assert ar.monthly_t_stat(trades) == pytest.approx(2.0)  # bulan: 3, 0, 3


def test_monthly_t_stat_degenerate():
    assert ar.monthly_t_stat([]) == 0.0
    assert ar.monthly_t_stat([trade("AUSDT", 1.0, ts(2024))]) == 0.0
    assert ar.monthly_t_stat([trade("AUSDT", 1.0, ts(2024, m)) for m in (1, 2)]) == 0.0


def test_on_mexc_strips_multiplier():
    assert ar.on_mexc("1000PEPEUSDT", {"PEPE_USDT"})
    assert ar.on_mexc("1000PEPEUSDT", {"1000PEPE_USDT"})
    assert ar.on_mexc("1MBABYDOGEUSDT", {"BABYDOGE_USDT"})
    assert ar.on_mexc("1INCHUSDT", {"1INCH_USDT"})
    assert not ar.on_mexc("ABCUSDT", {"PEPE_USDT"})


def results(is_, oos):
    variants = ("ALT-SCAN", "ALT-SCAN slippage 2x", "ALT-ALL", "BTC T1-LONG")
    periods = {"IS": (ts(2020), ts(2024), is_), "OOS": (ts(2024), ts(2025, 12), oos),
               "Uji 2026": (ts(2025, 12), ts(2026, 12), [])}
    return {p: {v: AltResult(v, lo, hi, tr, {"slot_penuh": 3}, 1234.5) for v in variants}
            for p, (lo, hi, tr) in periods.items()}


def read_json(path):
    def bad(x):
        raise AssertionError(f"bukan JSON baku: {x}")
    return json.loads(path.read_text(), parse_constant=bad)


def test_write_creates_files(tmp_path):
    wins_only = [trade("1000PEPEUSDT", 1.0, ts(2021, 5), rank=3)]  # PF tak hingga
    ar.write(tmp_path, results(wins_only, GOOD_OOS), {"PEPE_USDT"})
    text = (tmp_path / "ringkasan.md").read_text()
    assert "Uji 2026" in text and "Lolos" in text
    for i in range(1, CRITERIA + 1):
        assert f"\n{i}. " in text
    s = read_json(tmp_path / "summary.json")
    assert s["periods"]["IS"]["ALT-SCAN"]["pf"] is None
    assert s["periods"]["IS"]["ALT-ALL"]["end_equity"] is None
    assert s["periods"]["IS"]["BTC T1-LONG"]["end_equity"] == 1234.5
    assert s["periods"]["IS"]["ALT-SCAN"]["exit_reasons"] == {"TP": 1}
    with open(tmp_path / "trades.csv") as f:
        rows = list(csv.DictReader(f))
    assert list(rows[0]) == ["variant", "period", "symbol", "rank", "side", "filled_ts", "closed_ts", "fill_price",
                             "sl_initial", "tp", "exit_price", "exit_reason", "risk_usdt", "fees", "funding", "r"]
    assert rows[0]["symbol"] == "1000PEPEUSDT" and rows[0]["rank"] == "3" and float(rows[0]["r"]) == 1.0
    assert len(rows) == 4 * (1 + len(GOOD_OOS))


def test_write_with_zero_trades(tmp_path):
    ar.write(tmp_path, results([], []), set())
    assert "Tidak lolos" in (tmp_path / "ringkasan.md").read_text()
    assert read_json(tmp_path / "summary.json")["verdict"]["lolos"] is False
    assert (tmp_path / "trades.csv").read_text().startswith("variant,period,symbol,rank,")


NEW_YEAR = ts(2024)


def test_close_at_new_year_midnight_counts_as_previous_year():
    at_midnight = [trade("C0USDT", 50.0, NEW_YEAR)]
    other = [trade(f"C{i % 5}USDT", -0.1, ts(2023, 1 + i % 12, 2)) for i in range(100)]
    # +50R milik 2023: tanpa tahun terbaik (2023) tinggal +1R dari 2024
    ok, rows = ar.verdict(at_midnight + other, [trade("C1USDT", 1.0, ts(2024, 3))])
    assert rows[4][1] is True and "tanpa 2023" in rows[4][2]


def test_monthly_t_stat_midnight_belongs_to_previous_month():
    trades = [trade("AUSDT", 1.0, ts(2023, 12, 5)), trade("AUSDT", 2.0, NEW_YEAR)]
    assert ar.monthly_t_stat(trades) == 0.0  # satu bulan saja


def test_write_year_table_uses_close_minus_one(tmp_path):
    ar.write(tmp_path, results([trade("AUSDT", 1.0, NEW_YEAR)], []), set())
    s = read_json(tmp_path / "summary.json")
    assert s["periods"]["IS"]["ALT-SCAN"]["by_year"] == {"2023": 1.0}
    assert "| Varian | 2023 |" in (tmp_path / "ringkasan.md").read_text()


@pytest.mark.parametrize("r,warned", [(-1.5, True), (0.5, False)])
def test_warning_when_2026_loses(tmp_path, r, warned):
    res = results(GOOD_IS, GOOD_OOS)
    res["Uji 2026"]["ALT-SCAN"].trades = [trade("AUSDT", r, ts(2026, 3))]
    ar.write(tmp_path, res, set())
    lines = [x for x in (tmp_path / "ringkasan.md").read_text().splitlines() if x]
    warning = "Peringatan: ALT-SCAN rugi di Uji 2026 (-1.5 R). Akun paper alt tidak langsung diusulkan."
    assert (warning in lines) is warned
    if warned:
        assert lines[lines.index(warning) - 1] in ("**Lolos**", "**Tidak lolos**")


def test_write_lists_missing_months(tmp_path):
    ar.write(tmp_path, results([], []), set(), [("AUSDT", "2020-05", "5m"), ("AUSDT", "2020-06", "5m")])
    assert "| AUSDT | 5m | 2020-05, 2020-06 |" in (tmp_path / "ringkasan.md").read_text()
