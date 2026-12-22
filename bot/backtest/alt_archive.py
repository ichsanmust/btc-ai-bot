"""Arsip bulanan futures USDT-M dari data.binance.vision untuk backtest alt coin: daftar file, unduh
dengan cek SHA-256, dan baca zip. File disimpan di bawah `root` dengan path yang sama seperti key S3."""
from __future__ import annotations

import bisect
import csv
import hashlib
import io
import os
import time
import xml.etree.ElementTree as ET
import zipfile
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import httpx

from bot.backtest.data import Bars

ALT_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "alt"
BASE_URL = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
PREFIX = "data/futures/um/monthly"
S3_NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
PERIODS = {"5m": 300, "4h": 14400, "1d": 86400}
TRIES = 3
RETRY_WAIT = 1.0  # detik, dikali nomor percobaan
MONTH_CACHE = 128  # jumlah bulan 5m yang disimpan di memori


def _read_csv(raw_zip: bytes) -> list[list[str]]:
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as z:
        text = z.read(z.namelist()[0]).decode("utf-8-sig")
    return [r for r in csv.reader(io.StringIO(text)) if r]


def parse_klines(raw_zip: bytes, period: int, quote_volume: bool = False) -> Bars:
    """Kolom 0 = waktu buka (ms), 1-5 = OHLCV, 7 = volume USDT. Baris judul boleh ada atau tidak.
    Baris bervolume 0 dibuang: Binance tetap menerbitkan candle datar setelah koin delisting."""
    vol = 7 if quote_volume else 5
    rows = {}
    for r in _read_csv(raw_zip):
        if not r[0].isdigit() or float(r[5]) == 0:
            continue
        t = int(r[0]) // 1000
        rows[t] = (t, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[vol]))
    cols = zip(*(rows[t] for t in sorted(rows))) if rows else ([],) * 6
    return Bars(*(list(c) for c in cols), period)


def parse_funding(raw_zip: bytes) -> list[tuple[int, float]]:
    """(waktu dalam detik, `last_funding_rate`), urut waktu."""
    rows = _read_csv(raw_zip)
    t_col, r_col = 0, -1
    if rows and not rows[0][0].isdigit():
        head = rows.pop(0)
        t_col, r_col = head.index("calc_time"), head.index("last_funding_rate")
    return sorted({round(int(r[t_col]) / 1000): float(r[r_col]) for r in rows}.items())


def _get(http: httpx.Client, url: str, **kwargs) -> httpx.Response:
    """GET dengan ulang untuk gangguan sementara (jaringan, 429, 5xx)."""
    for attempt in range(1, TRIES + 1):
        try:
            resp = http.get(url, **kwargs)
            resp.raise_for_status()
            return resp
        except httpx.HTTPError as e:
            status = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else None
            if attempt == TRIES or (status is not None and status != 429 and status < 500):
                raise
            time.sleep(RETRY_WAIT * attempt)


def _list(http: httpx.Client, prefix: str) -> tuple[list[tuple[str, int]], list[str]]:
    """Isi satu 'folder' S3: (file, subfolder), semua halaman."""
    files: list[tuple[str, int]] = []
    folders: list[str] = []
    marker = ""
    while True:
        params = {"delimiter": "/", "prefix": prefix}
        if marker:
            params["marker"] = marker
        root = ET.fromstring(_get(http, BASE_URL, params=params).content)
        page_files = [(c.findtext(f"{S3_NS}Key"), int(c.findtext(f"{S3_NS}Size")))
                      for c in root.findall(f"{S3_NS}Contents")]
        page_folders = [c.findtext(f"{S3_NS}Prefix") for c in root.findall(f"{S3_NS}CommonPrefixes")]
        files += page_files
        folders += page_folders
        if root.findtext(f"{S3_NS}IsTruncated") != "true":
            return files, folders
        last = page_files[-1][0] if page_files else (page_folders[-1] if page_folders else "")
        following = root.findtext(f"{S3_NS}NextMarker") or last
        if not following or following == marker:
            raise ValueError(f"daftar S3 terpotong tanpa penanda lanjutan: {prefix}")
        marker = following


def list_symbols(http: httpx.Client) -> list[str]:
    """Semua simbol berakhiran USDT (termasuk yang sudah delisting), tanpa kontrak bertanggal."""
    _, folders = _list(http, f"{PREFIX}/klines/")
    names = (f.rstrip("/").rsplit("/", 1)[-1] for f in folders)
    return sorted(s for s in names if s.endswith("USDT") and "_" not in s)


def list_files(http: httpx.Client, kind: str, symbol: str, interval: str | None) -> list[tuple[str, int]]:
    """(key, ukuran byte) semua zip; `kind` = "klines" atau "fundingRate" (interval None)."""
    prefix = f"{PREFIX}/{kind}/{symbol}/" + (f"{interval}/" if interval else "")
    files, _ = _list(http, prefix)
    return [(k, size) for k, size in files if k.endswith(".zip")]


def _fetch(http: httpx.Client, key: str, dest: Path) -> None:
    url = f"{BASE_URL}/{quote(key)}"
    part = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(1, TRIES + 1):
        checksum = _get(http, url + ".CHECKSUM").text.split()
        if not checksum:
            raise ValueError(f"file CHECKSUM kosong: {key}")
        want = checksum[0].lower()
        with open(part, "wb") as f:
            f.write(_get(http, url).content)
            f.flush()
            os.fsync(f.fileno())
        if hashlib.sha256(part.read_bytes()).hexdigest() == want:
            part.replace(dest)
            return
        part.unlink()
        time.sleep(RETRY_WAIT * attempt)
    raise ValueError(f"checksum tidak cocok: {key}")


def download(http: httpx.Client, keys: list[str], root: Path, workers: int = 16) -> int:
    """Unduh key yang belum ada di `root`; mengembalikan jumlah file baru. Gagal satu = batal semua."""
    todo = [k for k in dict.fromkeys(keys) if not (root / k).exists()]
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        for done in as_completed([pool.submit(_fetch, http, k, root / k) for k in todo]):
            done.result()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    return len(todo)


def _load(path: Path, parse: Callable, *args, **kwargs):
    """Baca satu zip tersimpan; file rusak disebut namanya (tidak dihapus otomatis)."""
    try:
        return parse(path.read_bytes(), *args, **kwargs)
    except Exception as e:
        raise ValueError(f"file tidak terbaca: {path} ({e}); hapus file itu lalu jalankan ulang alt-data") from e


def _concat(parts: list[Bars], period: int) -> Bars:
    out = Bars([], [], [], [], [], [], period)
    for p in parts:
        out.time += p.time
        out.open += p.open
        out.high += p.high
        out.low += p.low
        out.close += p.close
        out.volume += p.volume
    return out


def _slice(b: Bars, start: int, end: int) -> Bars:
    i, j = bisect.bisect_left(b.time, start), bisect.bisect_left(b.time, end)
    return Bars(b.time[i:j], b.open[i:j], b.high[i:j], b.low[i:j], b.close[i:j], b.volume[i:j], b.period)


class AltStore:
    """Baca arsip yang sudah diunduh. `bars` dan `funding` diingat; 5m disimpan per bulan (LRU)."""

    def __init__(self, root: Path = ALT_DIR):
        self.root = root
        self._bars: dict[tuple[str, str], Bars] = {}
        self._funding: dict[str, list[tuple[int, float]]] = {}
        self._months: OrderedDict[tuple[str, int, int], Bars] = OrderedDict()

    def _zips(self, kind: str, symbol: str, interval: str | None = None) -> list[Path]:
        folder = self.root / PREFIX / kind / symbol
        return sorted((folder / interval if interval else folder).glob("*.zip"))

    def bars(self, symbol: str, interval: str) -> Bars:
        """Seluruh candle "1d" (volume = volume USDT) atau "4h" (volume koin)."""
        key = (symbol, interval)
        if key not in self._bars:
            period = PERIODS[interval]
            merged = _concat([_load(p, parse_klines, period, quote_volume=interval == "1d")
                              for p in self._zips("klines", symbol, interval)], period)
            last = {t: i for i, t in enumerate(merged.time)}
            keep = [last[t] for t in sorted(last)]
            self._bars[key] = Bars(*([col[i] for i in keep] for col in (
                merged.time, merged.open, merged.high, merged.low, merged.close, merged.volume)), period)
        return self._bars[key]

    def _month(self, symbol: str, year: int, month: int) -> Bars:
        key = (symbol, year, month)
        got = self._months.get(key)
        if got is None:
            path = (self.root / PREFIX / "klines" / symbol / "5m" / f"{symbol}-5m-{year}-{month:02d}.zip")
            got = (_load(path, parse_klines, 300) if path.exists()
                   else Bars([], [], [], [], [], [], 300))
            self._months[key] = got
            if len(self._months) > MONTH_CACHE:
                self._months.popitem(last=False)
        else:
            self._months.move_to_end(key)
        return got

    def bars_5m(self, symbol: str, start: int, end: int) -> Bars:
        """Candle 5m dengan start <= time < end; bulan tanpa file dianggap kosong."""
        if end <= start:
            return Bars([], [], [], [], [], [], 300)
        a = datetime.fromtimestamp(start, tz=timezone.utc)
        z = datetime.fromtimestamp(end - 1, tz=timezone.utc)
        parts = [_slice(self._month(symbol, m // 12, m % 12 + 1), start, end)
                 for m in range(a.year * 12 + a.month - 1, z.year * 12 + z.month)]
        return parts[0] if len(parts) == 1 else _concat(parts, 300)

    def funding(self, symbol: str) -> list[tuple[int, float]]:
        if symbol not in self._funding:
            rows: dict[int, float] = {}
            for p in self._zips("fundingRate", symbol):
                rows.update(_load(p, parse_funding))
            self._funding[symbol] = sorted(rows.items())
        return self._funding[symbol]
