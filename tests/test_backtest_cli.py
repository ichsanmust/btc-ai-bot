import json

import pytest

from bot.backtest import cli
from bot.backtest.data import DATA_DIR


@pytest.fixture(autouse=True)
def need_data():
    if not (DATA_DIR / "BTC_USDT_Min5.json.gz").exists():
        pytest.skip("Data Binance belum ada")


def test_run_writes_three_files(tmp_path):
    out = cli.main(["run", "--strategy", "R1", "--from", "2022-01-01", "--to", "2022-02-01", "--out", str(tmp_path)])
    assert {f.name for f in out.iterdir()} == {"trades.csv", "summary.json", "report.html"}
    s = json.loads((out / "summary.json").read_text())
    assert s["strategy"] == "R1" and "custom" in s["periods"]


def test_run_with_params_file(tmp_path):
    pf = tmp_path / "p.json"
    pf.write_text(json.dumps({"tp_r": 2.5, "ny_window": [9, 13]}))
    out = cli.main(["run", "--strategy", "R1-NY", "--params", str(pf), "--from", "2022-01-01", "--to", "2022-02-01",
                    "--out", str(tmp_path)])
    s = json.loads((out / "summary.json").read_text())
    assert s["params"]["tp_r"] == 2.5 and s["params"]["ny_window"] == [9, 13] and s["params"]["max_hold_hours"] == 5


def test_report_compares_folders(tmp_path):
    a = cli.main(["run", "--strategy", "R1", "--from", "2022-01-01", "--to", "2022-03-01", "--out", str(tmp_path)])
    b = cli.main(["run", "--strategy", "T1", "--from", "2022-01-01", "--to", "2022-03-01", "--out", str(tmp_path)])
    html = cli.main(["report", str(a), str(b), "--out", str(tmp_path)]).read_text()
    assert "R1" in html and "T1" in html and "<svg" in html


def test_from_after_to_exits_with_message(tmp_path, capsys):
    with pytest.raises(SystemExit):
        cli.main(["run", "--strategy", "R1", "--from", "2023-01-01", "--to", "2022-01-01", "--out", str(tmp_path)])
    assert "--from" in capsys.readouterr().err
