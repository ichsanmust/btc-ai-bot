import hashlib
import io
import zipfile
from datetime import datetime, timezone

import httpx
import pytest

from bot.backtest import alt_archive as aa
from bot.backtest.data import Bars

HEADER = ("open_time,open,high,low,close,volume,close_time,quote_volume,count,"
          "taker_buy_volume,taker_buy_quote_volume,ignore")


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch):
    monkeypatch.setattr(aa, "RETRY_WAIT", 0)


def ts(y, m, d=1, h=0, mi=0):
    return int(datetime(y, m, d, h, mi, tzinfo=timezone.utc).timestamp())


def make_zip(lines):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.csv", "\n".join(lines) + "\n")
    return buf.getvalue()


def row(t, vol=10.0, quote=1000.0):
    return f"{t * 1000},1,2,0.5,1.5,{vol},{t * 1000 + 299999},{quote},5,1,1,0"


def key_5m(sym, month):
    return f"data/futures/um/monthly/klines/{sym}/5m/{sym}-5m-{month}.zip"


def put(root, key, data):
    path = root / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def client(files, seen=None, bad_checksum=False):
    def handler(req):
        key = req.url.path.split("/data.binance.vision/", 1)[1]
        if seen is not None:
            seen.append(key)
        base = key.removesuffix(".CHECKSUM")
        if base not in files:
            return httpx.Response(404)
        if key.endswith(".CHECKSUM"):
            digest = "0" * 64 if bad_checksum else hashlib.sha256(files[base]).hexdigest()
            return httpx.Response(200, text=f"{digest}  {base.rsplit('/', 1)[-1]}\n")
        return httpx.Response(200, content=files[base])
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_header_and_headerless_parse_the_same():
    rows = [row(ts(2020, 1, 1)), row(ts(2020, 1, 1, 0, 5))]
    a = aa.parse_klines(make_zip([HEADER, *rows]), 300)
    b = aa.parse_klines(make_zip(rows), 300)
    assert a == b
    assert a.time == [ts(2020, 1, 1), ts(2020, 1, 1, 0, 5)]
    assert a.period == 300 and a.volume == [10.0, 10.0]


def test_duplicates_removed_and_sorted():
    t0, t1 = ts(2020, 1, 1), ts(2020, 1, 1, 0, 5)
    b = aa.parse_klines(make_zip([row(t1), row(t0), row(t1)]), 300)
    assert b.time == [t0, t1]


def test_quote_volume_column():
    raw = make_zip([HEADER, row(ts(2020, 1, 1), vol=3, quote=777)])
    assert aa.parse_klines(raw, 86400, quote_volume=True).volume == [777.0]


def test_parse_funding_header_and_headerless():
    rows = ["1577836800004,8,0.0001", "1577865600000,8,-0.0002"]
    want = [(1577836800, 0.0001), (1577865600, -0.0002)]
    assert aa.parse_funding(make_zip(["calc_time,funding_interval_hours,last_funding_rate", *rows])) == want
    assert aa.parse_funding(make_zip(rows)) == want


def test_list_symbols_paginates_and_filters():
    ns = 'xmlns="http://s3.amazonaws.com/doc/2006-03-01/"'
    p = "data/futures/um/monthly/klines/"

    def page(syms, truncated):
        body = "".join(f"<CommonPrefixes><Prefix>{p}{s}/</Prefix></CommonPrefixes>" for s in syms)
        nxt = f"<NextMarker>{p}{syms[-1]}/</NextMarker>" if truncated else ""
        return f"<ListBucketResult {ns}><IsTruncated>{str(truncated).lower()}</IsTruncated>{nxt}{body}</ListBucketResult>"

    def handler(req):
        if req.url.params.get("marker"):
            return httpx.Response(200, text=page(["币安USDT", "XRPUSDT"], False))
        return httpx.Response(200, text=page(["BTCUSDT", "BTCUSDT_210326", "ETHBUSD"], True))

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert aa.list_symbols(http) == ["BTCUSDT", "XRPUSDT", "币安USDT"]


def test_list_files_skips_checksum_and_uses_last_key_marker():
    ns = 'xmlns="http://s3.amazonaws.com/doc/2006-03-01/"'
    k1, k2 = key_5m("AUSDT", "2020-01"), key_5m("AUSDT", "2020-02")

    def item(k, size):
        return f"<Contents><Key>{k}</Key><Size>{size}</Size></Contents>"

    def handler(req):
        assert req.url.params["prefix"] == "data/futures/um/monthly/klines/AUSDT/5m/"
        if req.url.params.get("marker"):
            assert req.url.params["marker"] == k1 + ".CHECKSUM"
            body, more = item(k2, 20), "false"
        else:
            body, more = item(k1, 10) + item(k1 + ".CHECKSUM", 1), "true"
        return httpx.Response(200, text=f"<ListBucketResult {ns}><IsTruncated>{more}</IsTruncated>{body}</ListBucketResult>")

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert aa.list_files(http, "klines", "AUSDT", "5m") == [(k1, 10), (k2, 20)]


def test_bad_checksum_is_not_kept(tmp_path):
    key = key_5m("AUSDT", "2020-01")
    with pytest.raises(ValueError):
        aa.download(client({key: b"zip"}, bad_checksum=True), [key], tmp_path)
    assert not (tmp_path / key).exists()
    assert list(tmp_path.rglob("*.part")) == []


def test_download_resumes(tmp_path):
    keys = [key_5m("AUSDT", f"2020-0{i}") for i in (1, 2, 3)]
    files = {k: k.encode() for k in keys}
    put(tmp_path, keys[0], files[keys[0]])
    seen = []
    assert aa.download(client(files, seen), keys, tmp_path) == 2
    assert not [k for k in seen if k.startswith(keys[0])]
    assert (tmp_path / keys[2]).read_bytes() == files[keys[2]]


def test_download_retries_transient_and_quotes_non_ascii(tmp_path):
    key = key_5m("币安USDT", "2020-01")
    calls = []

    def handler(req):
        calls.append(req.url.raw_path)
        if len(calls) < 3:
            return httpx.Response(503)
        if req.url.path.endswith(".CHECKSUM"):
            return httpx.Response(200, text=hashlib.sha256(b"z").hexdigest() + "  f.zip")
        return httpx.Response(200, content=b"z")

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert aa.download(http, [key], tmp_path) == 1
    assert b"%E5%B8%81" in calls[0]


def test_download_failure_raises(tmp_path):
    with pytest.raises(httpx.HTTPStatusError):
        aa.download(client({}), [key_5m("AUSDT", "2020-01")], tmp_path)


def test_bars_5m_crosses_month(tmp_path):
    jan = [ts(2020, 1, 29, 23, 55), ts(2020, 1, 30), ts(2020, 1, 31, 23, 55)]
    feb = [ts(2020, 2, 1), ts(2020, 2, 2)]
    put(tmp_path, key_5m("AUSDT", "2020-01"), make_zip([row(t) for t in jan]))
    put(tmp_path, key_5m("AUSDT", "2020-02"), make_zip([row(t) for t in feb]))
    store = aa.AltStore(tmp_path)
    got = store.bars_5m("AUSDT", ts(2020, 1, 30), ts(2020, 2, 2))
    assert got.time == [jan[1], jan[2], feb[0]]
    assert len(got.close) == 3 and got.period == 300


def test_missing_month_returns_empty(tmp_path):
    got = aa.AltStore(tmp_path).bars_5m("AUSDT", ts(2020, 5), ts(2020, 6))
    assert got == Bars([], [], [], [], [], [], 300)


def test_month_cache_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(aa, "MONTH_CACHE", 2)
    store = aa.AltStore(tmp_path)
    store.bars_5m("AUSDT", ts(2020, 1), ts(2020, 6))
    assert len(store._months) == 2


def test_store_bars_volume_and_funding(tmp_path):
    base = "data/futures/um/monthly"
    for iv, t in (("1d", ts(2020, 1, 1)), ("4h", ts(2020, 1, 1))):
        put(tmp_path, f"{base}/klines/AUSDT/{iv}/AUSDT-{iv}-2020-01.zip", make_zip([row(t, vol=3, quote=777)]))
    put(tmp_path, f"{base}/fundingRate/AUSDT/AUSDT-fundingRate-2020-01.zip", make_zip(["1577836800000,8,0.0001"]))
    store = aa.AltStore(tmp_path)
    assert store.bars("AUSDT", "1d").volume == [777.0]
    assert store.bars("AUSDT", "4h").volume == [3.0]
    assert store.bars("AUSDT", "4h").period == 14400
    assert store.bars("AUSDT", "1d") is store.bars("AUSDT", "1d")
    assert store.funding("AUSDT") == [(1577836800, 0.0001)]
    assert store.funding("AUSDT") is store.funding("AUSDT")
    assert store.funding("NOPEUSDT") == []


def test_zero_volume_rows_are_dropped():
    t0, t1, t2 = ts(2022, 11, 14), ts(2022, 11, 15), ts(2022, 11, 16)
    raw = make_zip([HEADER, row(t0), row(t1, vol=0, quote=0), row(t2, vol="0.00000000", quote=0)])
    for period, quote in ((300, False), (14400, False), (86400, True)):
        assert aa.parse_klines(raw, period, quote_volume=quote).time == [t0]


def test_part_file_is_fsynced(tmp_path, monkeypatch):
    synced = []
    monkeypatch.setattr(aa.os, "fsync", synced.append)
    key = key_5m("AUSDT", "2020-01")
    aa.download(client({key: b"zip"}), [key], tmp_path)
    assert len(synced) == 1


def test_empty_checksum_names_key(tmp_path):
    key = key_5m("AUSDT", "2020-01")
    http = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, text="  \n")))
    with pytest.raises(ValueError, match="AUSDT-5m-2020-01"):
        aa.download(http, [key], tmp_path)
    assert not (tmp_path / key).exists()


@pytest.mark.parametrize("read", [
    lambda s: s.bars("AUSDT", "4h"),
    lambda s: s.bars_5m("AUSDT", ts(2020, 1), ts(2020, 1, 2)),
    lambda s: s.funding("AUSDT"),
])
def test_unreadable_zip_names_file(tmp_path, read):
    base = "data/futures/um/monthly"
    paths = [f"{base}/klines/AUSDT/4h/AUSDT-4h-2020-01.zip", key_5m("AUSDT", "2020-01"),
             f"{base}/fundingRate/AUSDT/AUSDT-fundingRate-2020-01.zip"]
    for p in paths:
        put(tmp_path, p, b"rusak")
    with pytest.raises(ValueError, match="AUSDT-.*2020-01.zip.*hapus.*alt-data"):
        read(aa.AltStore(tmp_path))
    assert all((tmp_path / p).exists() for p in paths)


def test_month_cache_default():
    assert aa.MONTH_CACHE == 128
