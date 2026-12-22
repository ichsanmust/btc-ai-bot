import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone

import httpx
import pytest

from bot.backtest import cli
from bot.backtest.data import DATA_DIR


@pytest.fixture(autouse=True)
def need_data(request):
    if "alt_" not in request.node.name and not (DATA_DIR / "BTC_USDT_Min5.json.gz").exists():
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


DAY = 86400
BASE = "data/futures/um/monthly"


def _zip(times):
    lines = [f"{t * 1000},1,1,1,1,10,0,1000,0,0,0,0" for t in times]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.csv", "\n".join(lines))
    return buf.getvalue()


def _month(y, m):
    return int(datetime(y, m, 1, tzinfo=timezone.utc).timestamp())


def _archive():
    """Arsip tiruan: AUSDT dan BTCUSDT, 1d/4h Jan-Apr 2020."""
    files = {}
    for sym in ("AUSDT", "BTCUSDT"):
        for m in range(1, 5):
            span = (_month(2020, m), _month(2020, m + 1))
            for iv, step in (("1d", DAY), ("4h", 14400), ("5m", 14400)):
                files[f"{BASE}/klines/{sym}/{iv}/{sym}-{iv}-2020-0{m}.zip"] = _zip(range(*span, step))
            funding = io.BytesIO()
            with zipfile.ZipFile(funding, "w") as z:
                z.writestr("f.csv", f"{span[0] * 1000},8,0.0001")
            files[f"{BASE}/fundingRate/{sym}/{sym}-fundingRate-2020-0{m}.zip"] = funding.getvalue()
    return files


def _fake_http(files, got):
    """S3 dan MEXC tiruan; `got` mencatat file yang diunduh."""
    ns = "http://s3.amazonaws.com/doc/2006-03-01/"

    def handler(req):
        if req.url.host == "contract.mexc.fm":
            return httpx.Response(200, json={"data": [{"symbol": "A_USDT", "state": 0},
                                                      {"symbol": "OFF_USDT", "state": 4},
                                                      {"symbol": "A_USDC", "state": 0}]})
        prefix = req.url.params.get("prefix")
        if prefix is not None:
            if prefix == f"{BASE}/klines/":
                body = "".join(f"<CommonPrefixes><Prefix>{prefix}{s}/</Prefix></CommonPrefixes>"
                               for s in ("AUSDT", "BTCUSDT"))
            else:
                body = "".join(f"<Contents><Key>{k}</Key><Size>1000000</Size></Contents>"
                               for k in sorted(files) if k.startswith(prefix))
            return httpx.Response(200, text=f'<ListBucketResult xmlns="{ns}">{body}</ListBucketResult>')
        key = req.url.path.split("/data.binance.vision/", 1)[1]
        if key.endswith(".CHECKSUM"):
            return httpx.Response(200, text=hashlib.sha256(files[key.removesuffix(".CHECKSUM")]).hexdigest())
        got.append(key)
        return httpx.Response(200, content=files[key])

    return lambda: httpx.Client(transport=httpx.MockTransport(handler))


def test_alt_data_list_does_not_download_5m(tmp_path, monkeypatch, capsys):
    got = []
    monkeypatch.setattr(cli, "_http", _fake_http(_archive(), got))
    cli.main(["alt-data", "--list", "--data", str(tmp_path)])
    assert got and all("/1d/" in k for k in got)
    out = capsys.readouterr().out
    assert "AUSDT" in out
    assert "4h: 8 file, 8.0 MB" in out and "funding: 8 file, 8.0 MB" in out
    assert "5m: 6 file, 6.0 MB" in out  # AUSDT terpilih Mar-Mei 2020 (+ bulan berikutnya), BTC seluruhnya
    assert not (tmp_path / "mexc_symbols.json").exists()


def test_alt_data_then_run(tmp_path, monkeypatch, capsys):
    got = []
    data = tmp_path / "alt"
    monkeypatch.setattr(cli, "_http", _fake_http(_archive(), got))
    cli.main(["alt-data", "--data", str(data)])
    assert len(got) == len(_archive()) - 2 and len(set(got)) == len(got)  # tanpa 5m Jan-Feb AUSDT
    assert json.loads((data / "mexc_symbols.json").read_text()) == ["A_USDT"]
    out = cli.main(["alt-run", "--data", str(data), "--out", str(tmp_path / "hasil")])
    assert {f.name for f in out.iterdir()} == {"trades.csv", "summary.json", "ringkasan.md"}
    s = json.loads((out / "summary.json").read_text())
    assert list(s["periods"]) == ["IS", "OOS", "Uji 2026"]
    assert list(s["periods"]["IS"]) == ["ALT-SCAN", "ALT-SCAN slippage 2x", "ALT-ALL", "BTC T1-LONG"]


def test_alt_run_without_data_says_so(tmp_path, capsys):
    with pytest.raises(SystemExit):
        cli.main(["alt-run", "--data", str(tmp_path / "kosong"), "--out", str(tmp_path)])
    assert "alt-data" in capsys.readouterr().err


def _alt_downloaded(tmp_path, monkeypatch):
    data = tmp_path / "alt"
    monkeypatch.setattr(cli, "_http", _fake_http(_archive(), []))
    cli.main(["alt-data", "--data", str(data)])
    return data


def _alt_run_error(data, tmp_path, capsys):
    capsys.readouterr()
    with pytest.raises(SystemExit):
        cli.main(["alt-run", "--data", str(data), "--out", str(tmp_path / "hasil")])
    err = capsys.readouterr().err
    assert "python -m bot.backtest alt-data" in err
    return err


def test_alt_data_writes_manifest_and_reports_holes(tmp_path, monkeypatch, capsys):
    data = _alt_downloaded(tmp_path, monkeypatch)
    out = capsys.readouterr().out
    assert "AUSDT 5m: 2020-05" in out and "AUSDT 4h: 2020-05" in out
    m = json.loads((data / "manifest.json").read_text())
    assert m["universe"][str(_month(2020, 3))] == ["AUSDT"]
    assert ["AUSDT", "2020-05", "5m"] in m["missing"]
    for part in ("/1d/", "/4h/", "/5m/", "/fundingRate/"):
        assert any(part in k for k in m["keys"])
    run = cli.main(["alt-run", "--data", str(data), "--out", str(tmp_path / "hasil")])
    assert "| AUSDT | 5m | 2020-05 |" in (run / "ringkasan.md").read_text()


def test_alt_run_rejects_changed_universe(tmp_path, monkeypatch, capsys):
    data = _alt_downloaded(tmp_path, monkeypatch)
    monkeypatch.setattr("bot.backtest.alt_universe.EXCLUDE", frozenset({"BTCUSDT", "AUSDT"}))
    assert "daftar koin" in _alt_run_error(data, tmp_path, capsys)


def test_alt_data_list_invalidates_manifest(tmp_path, monkeypatch, capsys):
    data = _alt_downloaded(tmp_path, monkeypatch)
    cli.main(["alt-data", "--list", "--data", str(data)])
    assert not (data / "manifest.json").exists()
    assert "manifest.json" in _alt_run_error(data, tmp_path, capsys)


def test_alt_run_rejects_deleted_zip(tmp_path, monkeypatch, capsys):
    data = _alt_downloaded(tmp_path, monkeypatch)
    keys = [f"{BASE}/klines/AUSDT/4h/AUSDT-4h-2020-0{m}.zip" for m in range(1, 5)]
    for k in keys:
        (data / k).unlink()
    err = _alt_run_error(data, tmp_path, capsys)
    assert "4 file" in err and all(k in err for k in keys[:3]) and keys[3] not in err


def test_alt_run_requires_mexc_list(tmp_path, monkeypatch, capsys):
    data = _alt_downloaded(tmp_path, monkeypatch)
    (data / "mexc_symbols.json").unlink()
    assert "mexc_symbols.json" in _alt_run_error(data, tmp_path, capsys)
