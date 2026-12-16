# Spot Tracker Implementation Plan

Status: Draft

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Menu **Spot** di web bot untuk mencatat transaksi BTC spot Indodax: avg buy, floating/realized PnL, chart dengan penanda cincin beli/jual, simulasi averaging down, tampilan IDR/USD, import/export CSV.

**Architecture:** Paket baru `bot/spot/` berisi hitungan murni (`ledger.py`, `Decimal`), CSV (`csvio.py`), sumber harga (`prices.py`), dan akses DB dengan validasi (`service.py`). Router baru `bot/web/spot_api.py` (`/api/spot/...`) dan halaman statis `spot.html` + `spot.js`, yang memakai ulang `createCandleChart` (`setDots`, `setLines`, `setPriceLines`) dari `chart.js`. Satu tabel baru `spot_transactions` (migrasi `0003`). Bot trading tidak menyentuh apa pun di sini.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy 2 + Alembic (SQLite), httpx, `decimal.Decimal`, vanilla JS modules, Lightweight Charts v4 (vendor).

**Spec:** [`docs/superpowers/specs/2026-12-16-spot-tracker-design.md`](../specs/2026-12-16-spot-tracker-design.md)

## Global Constraints

- Semua angka uang dan qty disimpan sebagai **TEXT desimal** dan dihitung dengan `Decimal`. Tidak ada float di jalur hitung. Tidak ada pembulatan di tengah hitungan; pembulatan hanya saat tampil dan saat export.
- Presisi export: harga 4 desimal, qty 10 desimal, total/fee/net 2 desimal (sama dengan CSV pemilik). `usd_rate` 4 desimal.
- Waktu disimpan sebagai unix detik UTC di kolom BigInteger berakhiran `_ts` (aturan `tests/test_migrations.py`). Ditampilkan WIB. Kolom CSV `executed_at_wib` selalu WIB (UTC+7).
- `net_idr`: BUY = total + fee, SELL = total − fee.
- Avg memakai metode **rata-rata tertimbang** (spec 5.2). Harga balik modal = (Σ net beli − Σ net jual) / qty.
- Tarif fee default: beli `0.0021`, jual `0.0032` (konstanta di `bot/spot/ledger.py`).
- Semua endpoint `/api/spot/*` memakai `require_user`; yang mengubah data juga `check_origin` (pola `authed` / `mutating` di `bot/web/api.py`).
- Tanpa API key dan tanpa koneksi ke akun Indodax. Hanya data publik.
- Gaya X hitam pekat: warna hanya dari `PALETTE` (`shell.js`) dan token `app.css`. Nyaman di 393px, ±800px, 1280px.
- Teks UI dalam Bahasa Indonesia.
- Data CSV asli pemilik **tidak di-commit**. Test emas yang memakai file itu dilewati (`skip`) bila file tidak ada.

## Review Focus

1. **Edit atau hapus transaksi lama yang membuat jual sesudahnya melebihi hold.** Contoh: qty BUY pertama dikecilkan. Harus ditolak dengan pesan yang menyebut transaksi mana. → test di Task 4.
2. **Semua BTC dijual (qty 0) atau semua transaksi dihapus.** Tidak boleh ada pembagian nol: avg, BEP, dan floating bernilai `None`, dan UI menampilkan "—". → test di Task 2.
3. **CSV dengan BOM, CRLF, koma di catatan (dikutip), atau baris kosong di akhir.** CSV pemilik sendiri punya catatan berkoma, misalnya #13. Harus terbaca benar. → test di Task 3.
4. **Indodax atau MEXC tidak bisa dihubungi.** Tabel dan ringkasan IDR tetap tampil, chart menampilkan catatan galat, dan `usd_rate` kosong tanpa membatalkan simpan. → test di Task 5 dan 6.
5. **Angka berformat Indonesia (`818.334.000` atau `0,0027`) dikirim ke API.** API hanya menerima desimal biasa bertitik dan menolak dengan 422 yang jelas. Form mengirim angka biasa. → test di Task 6.

---

### Task 1: Tabel `spot_transactions` dan migrasi 0003

`Tingkat: gampang · Model: haiku`

**Files:**
- Modify: `bot/models.py`
- Create: `migrations/versions/0003_spot_transactions.py`
- Test: `tests/test_migrations.py`

**Interfaces:**
- Produces: model `SpotTransaction` dengan kolom `id` (Integer PK autoincrement), `executed_ts` (BigInteger, index), `symbol` (String(16), default `"BTCIDR"`), `base_asset` (String(16), default `"BTC"`), `side` (String(4): `BUY`/`SELL`), `price_idr`, `quantity`, `total_idr`, `fee_idr`, `net_idr` (Text, desimal), `usd_rate` (Text, nullable), `exchange` (String(16), default `"INDODAX"`), `notes` (Text, default `""`), `created_ts`, `updated_ts` (BigInteger).

- [ ] **Step 1: Tulis test yang gagal** di `tests/test_migrations.py`:

```python
def test_0003_spot_transactions(tmp_path):
    url = f"sqlite:///{tmp_path / 's.db'}"
    run_migrations(url, now=1)
    cols = {c["name"] for c in inspect(create_engine(url)).get_columns("spot_transactions")}
    assert {"executed_ts", "side", "price_idr", "quantity", "total_idr", "fee_idr", "net_idr", "usd_rate"} <= cols
    rev = _script().get_revision("0003")
    assert rev.down_revision == "0002"


def test_spot_rows_survive_rerun(tmp_path):
    url = f"sqlite:///{tmp_path / 'k.db'}"
    run_migrations(url, now=1)
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("INSERT INTO spot_transactions (executed_ts, symbol, base_asset, side, price_idr, quantity,"
                       " total_idr, fee_idr, net_idr, exchange, notes, created_ts, updated_ts) VALUES"
                       " (1,'BTCIDR','BTC','BUY','1','1','1','0','1','INDODAX','',1,1)"))
    run_migrations(url, now=2)
    with eng.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM spot_transactions")).scalar() == 1
```

Pindahkan pembuatan `ScriptDirectory` dari `test_0002_adds_guard_detail` ke helper `_script()` dan pakai di kedua test.

- [ ] **Step 2: Jalankan, pastikan gagal**

Run: `.venv/bin/pytest tests/test_migrations.py -v`
Expected: FAIL (`spot_transactions` tidak ada)

- [ ] **Step 3: Tambah model `SpotTransaction` di `bot/models.py` dan migrasi `0003`** (`revision = '0003'`, `down_revision = '0002'`, `op.create_table` + index `executed_ts`; `downgrade` = `op.drop_table`).

- [ ] **Step 4: Jalankan semua test migrasi**

Run: `.venv/bin/pytest tests/test_migrations.py -v`
Expected: PASS. `test_migration_matches_models` juga lulus.

- [ ] **Step 5: Commit**

```bash
git add bot/models.py migrations/versions/0003_spot_transactions.py tests/test_migrations.py
git commit -m "feat(spot): tabel spot_transactions (migrasi 0003)"
```

---

### Task 2: Hitungan ledger (avg, PnL, BEP, USD, simulasi)

`Tingkat: sulit · Model: opus`

**Files:**
- Create: `bot/spot/__init__.py`, `bot/spot/ledger.py`
- Test: `tests/test_spot_ledger.py`

**Interfaces:**
- Produces (semua di `bot/spot/ledger.py`):
  - `FEE_BUY = Decimal("0.0021")`, `FEE_SELL = Decimal("0.0032")`
  - `@dataclass(frozen=True) class Tx: id: int | None; executed_ts: int; side: str; price_idr: Decimal; quantity: Decimal; total_idr: Decimal; fee_idr: Decimal; net_idr: Decimal; usd_rate: Decimal | None; notes: str = ""`
  - `@dataclass class TxRow: tx: Tx; qty_after: Decimal; avg_after: Decimal | None; realized_pnl: Decimal | None; avg_after_usd: Decimal | None; realized_pnl_usd: Decimal | None`
  - `@dataclass class Ledger: rows: list[TxRow]; qty: Decimal; cost_idr: Decimal; avg_idr: Decimal | None; bep_idr: Decimal | None; realized_idr: Decimal; total_fee_idr: Decimal; cost_usd: Decimal | None; avg_usd: Decimal | None; realized_usd: Decimal | None; missing_rate: int`
  - `class LedgerError(ValueError)` dengan atribut `tx_id: int | None` dan `executed_ts: int`
  - `compute_ledger(txs: Iterable[Tx]) -> Ledger`: urut `(executed_ts, id or 0)`. Raise `LedgerError` bila SELL melebihi qty saat itu.
  - `floating(ledger: Ledger, price: Decimal, currency: str = "IDR") -> tuple[Decimal, Decimal] | None`: (PnL, persen terhadap modal); `None` bila qty 0 atau USD tidak tersedia.
  - `make_tx(side, executed_ts, price_idr, *, quantity=None, total_idr=None, fee_idr=None, usd_rate=None, notes="", id=None) -> Tx`: isi qty atau total (tepat satu). Qty = total / harga dikuantisasi 10 desimal (ROUND_DOWN); total = harga × qty dibulatkan ke rupiah bulat (ROUND_HALF_UP), sama seperti Indodax (semua total di CSV pemilik bulat). Fee default = total × tarif side, dibulatkan ke rupiah bulat. Net mengikuti Global Constraints. Raise `ValueError` bila harga/qty ≤ 0 atau fee < 0.
  - `simulate(ledger: Ledger, price_idr: Decimal, *, quantity=None, total_idr=None, fee_idr=None) -> dict`: BUY hipotetis lewat `make_tx`, kembalikan `{"quantity", "total_idr", "fee_idr", "net_idr", "qty_after", "cost_after", "avg_after", "avg_change_pct"}`. Tidak menyentuh DB.

USD (spec 5.3 + keputusan 6.2): nilai USD tiap transaksi = `net_idr / usd_rate`, lalu dihitung dengan metode rata-rata tertimbang yang sama. Bila **ada satu saja** transaksi tanpa `usd_rate`, maka `cost_usd`, `avg_usd`, `realized_usd`, dan kolom USD per baris = `None`, dan `missing_rate` = jumlah transaksi tanpa kurs.

- [ ] **Step 1: Tulis test yang gagal** di `tests/test_spot_ledger.py`. Fixture sintetis (di-commit, dihitung tangan):

```python
B1 = make_tx("BUY", 1_000, D("1000000000"), quantity=D("0.01"), fee_idr=D("21000"), usd_rate=D("16000"), id=1)
B2 = make_tx("BUY", 2_000, D("800000000"), quantity=D("0.01"), fee_idr=D("16800"), usd_rate=D("16500"), id=2)
S1 = make_tx("SELL", 3_000, D("900000000"), quantity=D("0.005"), fee_idr=D("14400"), usd_rate=D("16200"), id=3)

def test_weighted_average_and_realized():
    L = compute_ledger([S1, B2, B1])  # urutan input acak
    assert [r.tx.id for r in L.rows] == [1, 2, 3]
    assert L.qty == D("0.015") and L.cost_idr == D("13528350")
    assert L.avg_idr == D("901890000")
    assert L.rows[2].realized_pnl == D("-23850") and L.realized_idr == D("-23850")
    assert L.bep_idr == D("903480000")
    assert L.total_fee_idr == D("52200")

def test_floating():
    pnl, pct = floating(compute_ledger([B1, B2, S1]), D("950000000"))
    assert pnl == D("721650") and round(pct, 2) == D("5.33")

def test_usd_uses_rate_at_trade_time():
    L = compute_ledger([B1, B2, S1])
    assert L.avg_usd.quantize(D("0.01")) == D("55608.96")
    assert L.realized_usd.quantize(D("0.01")) == D("-1.16")
    assert L.missing_rate == 0

def test_usd_none_when_any_rate_missing():
    L = compute_ledger([B1, replace(B2, usd_rate=None)])
    assert L.avg_usd is None and L.realized_usd is None and L.missing_rate == 1
    assert L.avg_idr is not None

def test_sell_over_holding_raises():
    with pytest.raises(LedgerError) as e:
        compute_ledger([B1, make_tx("SELL", 5_000, D("1"), quantity=D("0.02"), id=9)])
    assert e.value.tx_id == 9

def test_all_sold_and_empty_have_no_division():
    L = compute_ledger([B1, make_tx("SELL", 5_000, D("1100000000"), quantity=D("0.01"), id=4)])
    assert L.qty == 0 and L.avg_idr is None and L.bep_idr is None and floating(L, D("1")) is None
    E = compute_ledger([])
    assert E.qty == 0 and E.avg_idr is None and E.realized_idr == 0

def test_make_tx_two_way():
    a = make_tx("BUY", 1, D("818334000"), total_idr=D("2273594"))
    assert a.quantity == D("0.0027783203") and a.fee_idr == D("4775") and a.net_idr == a.total_idr + a.fee_idr
    b = make_tx("SELL", 1, D("925191000"), quantity=D("0.0111109695"), fee_idr=D("33007"))
    assert b.total_idr == D("10279769") and b.net_idr == D("10246762.00")

def test_simulate_average_down():
    s = simulate(compute_ledger([B1, B2, S1]), D("850000000"), total_idr=D("8500000"))
    assert s["quantity"] == D("0.01") and s["fee_idr"] == D("17850")
    assert s["qty_after"] == D("0.025") and s["avg_after"] == D("881848000")

GOLDEN = Path("data/indodax-spot/spot_transactions_all_20261215_1427.csv")

@pytest.mark.skipif(not GOLDEN.exists(), reason="CSV asli pemilik hanya ada di lokal")
def test_golden_owner_csv():
    L = compute_ledger(parse_csv(GOLDEN.read_bytes()).txs)  # parse_csv dari Task 3
    assert L.qty == D("0.0265264384")
    assert round(L.avg_idr) == 973638552 and round(L.cost_idr) == 25827163
    assert round(L.realized_idr) == -1247340 and round(L.bep_idr) == 1020661070
    assert [round(r.realized_pnl) for r in L.rows if r.tx.side == "SELL"] == [-64927, -1182413]
```

`test_golden_owner_csv` bergantung pada Task 3. Tandai `xfail` sampai Task 3 selesai, lalu hapus tanda itu di Task 3.

- [ ] **Step 2: Jalankan, pastikan gagal**

Run: `.venv/bin/pytest tests/test_spot_ledger.py -v`
Expected: FAIL (`bot.spot.ledger` tidak ada)

- [ ] **Step 3: Implementasikan `bot/spot/ledger.py`** sesuai Interfaces. Loop rata-rata tertimbang (spec 5.2), dijalankan dua kali (IDR dan USD) oleh satu fungsi pembantu:

```
BUY:  qty += q; cost += net
SELL: if q > qty: raise LedgerError; avg = cost/qty; pnl = net - avg*q; realized += pnl; cost -= avg*q; qty -= q
```

Persen floating = PnL / cost × 100.

- [ ] **Step 4: Jalankan test**

Run: `.venv/bin/pytest tests/test_spot_ledger.py -v`
Expected: PASS (golden: xfail)

- [ ] **Step 5: Commit**

```bash
git add bot/spot/__init__.py bot/spot/ledger.py tests/test_spot_ledger.py
git commit -m "feat(spot): hitungan avg tertimbang, PnL, BEP, USD, simulasi"
```

---

### Task 3: Import dan export CSV

`Tingkat: sulit · Model: opus`

**Files:**
- Create: `bot/spot/csvio.py`
- Test: `tests/test_spot_csv.py`; hapus `xfail` golden di `tests/test_spot_ledger.py`

**Interfaces:**
- Consumes: `Tx`, `make_tx`, `compute_ledger`, `LedgerError` (Task 2)
- Produces:
  - `CSV_COLUMNS = ["id", "executed_at_wib", "symbol", "base_asset", "side", "price_idr", "quantity", "total_idr", "fee_idr", "net_idr", "exchange", "notes", "usd_rate"]`. Kolom `usd_rate` opsional saat import.
  - `@dataclass class ParsedImport: txs: list[Tx]; errors: list[tuple[int, str]]`. Nomor baris dihitung dari baris data 1 (header tidak dihitung).
  - `parse_csv(data: bytes) -> ParsedImport`: terima BOM, CRLF, catatan berkoma yang dikutip, dan baris kosong. `id` di file diabaikan (`Tx.id=None`). Baris yang `net_idr`-nya ≠ total ± fee masuk `errors`.
  - `@dataclass class ImportPlan: new: list[Tx]; skipped: int; errors: list[tuple[int, str]]`
  - `plan_import(existing: list[Tx], parsed: ParsedImport) -> ImportPlan`: anti-duplikat per jumlah dengan kunci `(executed_ts, side, price_idr, quantity)` (keputusan spec 6.6). Bila `compute_ledger(existing + new)` raise `LedgerError`, `new` dikosongkan dan alasannya masuk `errors` sebagai `(0, pesan)`.
  - `export_csv(txs: list[Tx]) -> bytes`: UTF-8 dengan BOM, urut waktu, presisi sesuai Global Constraints.
  - `export_filename(now_ts: int) -> str` → `spot_transactions_all_YYYYMMDD_HHMM.csv` (WIB)

- [ ] **Step 1: Tulis test yang gagal** di `tests/test_spot_csv.py`. Sampel dibuat di dalam test, dengan BOM, CRLF, dan catatan berkoma:

```python
SAMPLE = ('﻿id,executed_at_wib,symbol,base_asset,side,price_idr,quantity,total_idr,fee_idr,net_idr,exchange,notes\r\n'
          '2,2026-11-20 13:01:00,BTCIDR,BTC,BUY,1130680000.0000,0.0008587938,971021.00,1022.00,972043.00,INDODAX,DCA on DCL\r\n'
          '13,2026-12-10 05:39:00,BTCIDR,BTC,SELL,925191000.0000,0.0005000000,462595.50,1480.31,461115.19,INDODAX,"TP sebagian, nanti beli lagi"\r\n'
          '\r\n').encode()

def test_parse_handles_bom_crlf_quoted_commas():
    p = parse_csv(SAMPLE)
    assert p.errors == [] and len(p.txs) == 2
    assert p.txs[0].executed_ts == 1795154460  # 2026-11-20 13:01 WIB = 06:01 UTC
    assert p.txs[1].notes == "TP sebagian, nanti beli lagi" and p.txs[0].id is None

def test_parse_reports_bad_rows():
    bad = SAMPLE.replace(b"972043.00", b"999.00").replace(b",BUY,", b",BELI,")
    assert [n for n, _ in parse_csv(bad).errors] == [1]

def test_import_twice_adds_nothing():
    p = parse_csv(SAMPLE)
    plan = plan_import(p.txs, p)
    assert plan.new == [] and plan.skipped == 2

def test_identical_rows_counted_not_collapsed():
    p = parse_csv(SAMPLE)
    doubled = ParsedImport(txs=[p.txs[0], p.txs[0]], errors=[])
    assert len(plan_import([p.txs[0]], doubled).new) == 1

def test_import_that_oversells_is_rejected_whole():
    p = parse_csv(SAMPLE)
    plan = plan_import([], ParsedImport(txs=[p.txs[1]], errors=[]))
    assert plan.new == [] and plan.errors and plan.errors[0][0] == 0

def test_export_roundtrip():
    p = parse_csv(SAMPLE)
    out = export_csv(p.txs)
    assert out.startswith(b"\xef\xbb\xbf") and parse_csv(out).txs == p.txs
    assert b'"TP sebagian, nanti beli lagi"' in out

def test_export_filename_wib():
    assert export_filename(1797319620) == "spot_transactions_all_20261215_1427.csv"
```

- [ ] **Step 2: Jalankan, pastikan gagal**

Run: `.venv/bin/pytest tests/test_spot_csv.py -v`
Expected: FAIL

- [ ] **Step 3: Implementasikan `bot/spot/csvio.py`** (modul `csv` standar dengan `io.StringIO(data.decode("utf-8-sig"))`, `newline=""`).

- [ ] **Step 4: Hapus `xfail` di golden test, lalu jalankan keduanya**

Run: `.venv/bin/pytest tests/test_spot_csv.py tests/test_spot_ledger.py -v`
Expected: PASS. Golden PASS di mesin pemilik, SKIP di tempat lain.

- [ ] **Step 5: Commit**

```bash
git add bot/spot/csvio.py tests/test_spot_csv.py tests/test_spot_ledger.py
git commit -m "feat(spot): import/export CSV dengan anti-duplikat"
```

---

### Task 4: Service DB (tambah, ubah, hapus, import dengan validasi)

`Tingkat: sulit · Model: opus`

**Files:**
- Create: `bot/spot/service.py`
- Test: `tests/test_spot_service.py`

**Interfaces:**
- Consumes: `SpotTransaction` (Task 1), `Tx`, `compute_ledger`, `LedgerError` (Task 2), `ImportPlan` (Task 3)
- Produces:
  - `to_tx(row: SpotTransaction) -> Tx`, `load_txs(session) -> list[Tx]`
  - `add_tx(session, tx: Tx, now: int) -> int`
  - `update_tx(session, tx_id: int, tx: Tx, now: int) -> None`
  - `delete_tx(session, tx_id: int) -> None`
  - `apply_import(session, plan: ImportPlan, now: int) -> int` (jumlah baris disimpan, satu transaksi DB)
  - `class NotFound(LookupError)`
  - Setiap fungsi yang mengubah data menjalankan `compute_ledger` pada **daftar hasil akhir** sebelum commit. Bila gagal, rollback dan teruskan `LedgerError`.

- [ ] **Step 1: Tulis test yang gagal** di `tests/test_spot_service.py`, memakai session SQLite in-memory dengan `init_db` (pola fixture `sf` di `tests/test_web.py`):
  - `test_add_and_load_roundtrip_exact_decimals`: qty `0.0027783203` kembali persis sebagai `Decimal`.
  - `test_add_sell_over_holding_rejected_and_nothing_saved`
  - `test_edit_old_buy_that_breaks_later_sell_rejected`: B1 0.01, S 0.008; ubah B1 ke 0.005 → `LedgerError`, isi DB tidak berubah (Review Focus 1).
  - `test_delete_buy_that_breaks_later_sell_rejected`
  - `test_delete_and_update_missing_raise_not_found`
  - `test_apply_import_is_all_or_nothing`

- [ ] **Step 2: Jalankan, pastikan gagal**

Run: `.venv/bin/pytest tests/test_spot_service.py -v`
Expected: FAIL

- [ ] **Step 3: Implementasikan `bot/spot/service.py`**. Simpan desimal dengan `str(Decimal)` dan baca dengan `Decimal(text)`.

- [ ] **Step 4: Jalankan test**

Run: `.venv/bin/pytest tests/test_spot_service.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add bot/spot/service.py tests/test_spot_service.py
git commit -m "feat(spot): service DB dengan validasi ledger penuh"
```

---

### Task 5: Sumber harga (Indodax IDR, MEXC USDT, kurs per transaksi)

`Tingkat: sedang · Model: sonnet`

**Files:**
- Create: `bot/spot/prices.py`
- Test: `tests/test_spot_prices.py`

**Interfaces:**
- Consumes: `MarketFeed.klines(interval, start, end)` dan `TF`, `STEP` dari `bot/market/feed.py`; `Candle` dari `bot/market/types.py`
- Produces:
  - `class IndodaxClient: __init__(http: httpx.AsyncClient | None = None)`; `async candles(tf: str, start: int, end: int) -> list[Candle]` untuk `tf ∈ {"1h", "4h", "1d"}`; `async last_price() -> Decimal`
  - `aggregate(candles: list[Candle], step: int) -> list[Candle]` (membentuk 4h dari 1h bila Indodax tidak menyediakan 4h, keputusan spec 6.5)
  - `async usd_rate_at(feed, ts: int, price_idr: Decimal) -> Decimal | None`: coba candle MEXC `1m`, lalu `1h`, lalu `1d` yang memuat `ts`; kurs = `price_idr / Decimal(str(close))` dikuantisasi 4 desimal; semua gagal → `None` (keputusan spec 6.2)
  - `IndodaxError(Exception)`

- [ ] **Step 1: Cek endpoint publik Indodax sebelum menulis kode.** Kandidatnya `https://indodax.com/api/ticker/btcidr` (ticker) dan `https://indodax.com/tradingview/history_v2?symbol=BTCIDR&tf=<60|240|1D>&from=<ts>&to=<ts>` (OHLC):

```bash
curl -s "https://indodax.com/api/ticker/btcidr" | head -c 300
curl -s "https://indodax.com/tradingview/history_v2?symbol=BTCIDR&tf=1D&from=1794700000&to=1797400000" | head -c 400
```

Catat bentuk respons, timeframe yang tersedia, dan kedalaman riwayat di docstring modul. Bila endpoint berbeda, pakai yang benar; sisanya tidak berubah.

- [ ] **Step 2: Tulis test yang gagal** dengan `httpx.MockTransport` (tanpa jaringan):
  - `test_indodax_candles_parsed_and_sorted`
  - `test_indodax_last_price_decimal`
  - `test_aggregate_1h_to_4h`: open dari candle pertama, close dari terakhir, high max, low min, volume dijumlah, waktu dibulatkan ke kelipatan 14400.
  - `test_usd_rate_prefers_1m_then_falls_back`: feed palsu yang gagal di `Min1` dan berhasil di `Min60` → kurs dari close 1h.
  - `test_usd_rate_none_when_all_fail`
  - `test_indodax_http_error_raises_indodax_error`

- [ ] **Step 3: Jalankan, pastikan gagal**

Run: `.venv/bin/pytest tests/test_spot_prices.py -v`
Expected: FAIL

- [ ] **Step 4: Implementasikan `bot/spot/prices.py`** (httpx timeout 10s, retry 3× seperti `MarketFeed._get`).

- [ ] **Step 5: Jalankan test**

Run: `.venv/bin/pytest tests/test_spot_prices.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add bot/spot/prices.py tests/test_spot_prices.py
git commit -m "feat(spot): harga Indodax, agregasi 4h, kurs USD per transaksi"
```

---

### Task 6: API `/api/spot`

`Tingkat: sedang · Model: sonnet`

**Files:**
- Create: `bot/web/spot_api.py`
- Modify: `bot/web/app.py` (include router, `app.state.indodax = IndodaxClient()`, `app.state.spot_cache = {}`, halaman `/spot` di `PAGES`)
- Test: `tests/test_spot_api.py`

**Interfaces:**
- Consumes: Task 2–5
- Produces (semua angka desimal dikirim sebagai **string**; waktu unix detik UTC):
  - `GET /api/spot/summary?price=<opsional>` → `{"ledger": {...Ledger, rows dengan field TxRow + tx...}, "price_idr", "price_usd", "floating_idr": [pnl, pct] | null, "floating_usd": ... | null, "fee_buy": "0.0021", "fee_sell": "0.0032", "price_error": str | null}`. Harga sekarang di-cache 30 detik (`spot_cache`). Bila harga gagal diambil, `price_*` null, `price_error` berisi pesan, dan status tetap 200 (Review Focus 4).
  - `POST /api/spot/transactions` body `TxBody {side: "BUY"|"SELL", executed_ts: int, price_idr: str, quantity: str | None, total_idr: str | None, fee_idr: str | None, usd_rate: str | None, notes: str = ""}` → 201 `{"id"}`. Bila `usd_rate` kosong, isi lewat `usd_rate_at`. Bila gagal, tetap simpan dengan `null`.
  - `PUT /api/spot/transactions/{id}` (body sama), `DELETE /api/spot/transactions/{id}`. `LedgerError` → 409 `{"detail": "Jual melebihi BTC yang dipegang pada <waktu WIB> (transaksi #<id>)"}`; `NotFound` → 404.
  - `POST /api/spot/simulate` body `{price_idr: str, quantity: str | None, total_idr: str | None, fee_idr: str | None}` → hasil `simulate`, plus `avg_after_usd` bila kurs sekarang tersedia (`price_idr / price_usd`).
  - `GET /api/spot/candles?cur=IDR|USD&tf=1h|4h|1d&start&end` → `[{time, open, high, low, close, volume}]`. IDR dari `IndodaxClient`, USD dari `app.state.feed.klines`. Cache 30 detik seperti `get_candles`. Gagal → 502 `"Sumber harga gagal"`.
  - `POST /api/spot/import/preview` (multipart `file`) → `{"new": n, "skipped": n, "errors": [[baris, pesan]], "token": str}`. Plan disimpan di `spot_cache` dengan token selama 10 menit.
  - `POST /api/spot/import/confirm` body `{"token"}` → `{"saved": n}`. Token tidak dikenal → 410.
  - `GET /api/spot/export` → `text/csv` dengan `Content-Disposition: attachment; filename=<export_filename>`.
  - Validasi desimal di `TxBody`: hanya `^\d+(\.\d+)?$`. Selain itu 422 `"<field>: pakai angka biasa dengan titik desimal, mis. 818334000 atau 0.0027"` (Review Focus 5).
  - Mutasi: `dependencies=mutating`. Baca: `authed`.

- [ ] **Step 1: Tulis test yang gagal** di `tests/test_spot_api.py`. Pakai fixture `rig` dari `tests/test_web.py`, login seperti test lain di sana, dan `IndodaxClient` palsu di `app.state.indodax`:
  - `test_spot_requires_login` (GET summary tanpa cookie → 401; POST tanpa Origin → 403)
  - `test_create_buy_then_summary_has_avg`
  - `test_sell_over_holding_returns_409_with_message`
  - `test_indonesian_number_format_rejected_422` (`"818.334.000"`, `"0,0027"`)
  - `test_summary_ok_when_price_source_down` (Indodax palsu raise → 200, `price_idr` null, `price_error` terisi, ledger lengkap)
  - `test_usd_rate_filled_automatically_and_null_on_failure`
  - `test_import_preview_confirm_then_reimport_skips_all`
  - `test_export_csv_headers_and_filename`
  - `test_simulate_matches_ledger_simulate`
  - `test_spot_page_served_behind_login` (`/spot` → 200 setelah login)

- [ ] **Step 2: Jalankan, pastikan gagal**

Run: `.venv/bin/pytest tests/test_spot_api.py -v`
Expected: FAIL

- [ ] **Step 3: Implementasikan `bot/web/spot_api.py`** dan ubah `bot/web/app.py`. Buat file `bot/web/static/spot.html` minimal (kerangka), supaya test halaman lulus.

- [ ] **Step 4: Jalankan test spot dan test web yang sudah ada**

Run: `.venv/bin/pytest tests/test_spot_api.py tests/test_web.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add bot/web/spot_api.py bot/web/app.py bot/web/static/spot.html tests/test_spot_api.py
git commit -m "feat(spot): API /api/spot (transaksi, ringkasan, simulasi, candle, import/export)"
```

---

### Task 7: Halaman Spot (ringkasan, chart, simulasi, form, tabel)

`Tingkat: sedang · Model: sonnet`

**Files:**
- Modify: `bot/web/static/spot.html`, `bot/web/static/shell.js` (tab `["/spot", "Spot"]` di `TABS`, setelah Performa), `bot/web/static/app.css`
- Create: `bot/web/static/spot.js`
- Test: `tests/test_ui_style.py` (bila test di sana memeriksa warna hardcode atau daftar halaman, tambahkan `spot`)

**Interfaces:**
- Consumes: endpoint Task 6; `createCandleChart` (`setCandles`, `setDots`, `setPriceLines`, `setLines`, `resetView`) dari `chart.js`; `api`, `el`, `fmtNum`, `fmtWib`, `initShell`, `PALETTE` dari `shell.js`

Susunan mengikuti sketsa spec 5.4. Keputusan yang mengikat:
- **Penanda** memakai `setDots`. Field per dot: `time` (executed_ts), `price` (harga IDR, atau harga ÷ `usd_rate` di mode USD), `kind` (`"entry"` untuk BUY, `"exit"` untuk SELL; pakai kelas `dot-*` yang sudah ada, atau tambah `dot-buy`/`dot-sell` di `app.css` dengan warna `--up`/`--down`), `who` ("Beli"/"Jual"), `timeText` (WIB), `title` (harga · qty), `body` (total, fee, net, avg sesudah, PnL untuk jual, catatan), `tone` (`up`/`down` untuk PnL). Transaksi di candle yang sama digabung menjadi satu dot dengan isi `body` digabung. Lihat `setDots` di `chart.js` dan cara pakainya di `audit.js`.
- **Garis**: `setPriceLines` dipakai untuk avg sekarang (tegas). BEP (titik-titik) dan avg simulasi (putus-putus) dibuat lewat `createPriceLine` tambahan. Bila `chart.js` belum mendukung judul dan gaya bebas, tambahkan metode `setExtraLines([{price, color, style, title}])` di `chart.js` tanpa mengubah perilaku pemakai lain.
- **Toggle IDR/USD** mengganti candle (`cur`), dot, garis, ringkasan, dan simulasi. Mode USD dengan `missing_rate > 0` menampilkan "—" dan "N transaksi belum punya kurs" (keputusan 6.2).
- **Timeframe** default `1d`, pilihan `1h`/`4h`/`1d`. Harga sekarang di-poll setiap 60 detik lewat `/api/spot/summary`.
- **Form** (dialog atau panel) dipakai untuk tambah dan edit. Field nominal ⇄ qty saling menghitung (spec 5.5): simpan field mana yang terakhir diketik; perubahan harga menghitung ulang field lainnya. Qty ditampilkan 10 desimal, nominal rupiah bulat. Fee terisi otomatis dari `fee_buy`/`fee_sell` sampai pengguna mengubahnya. Waktu memakai `datetime-local` WIB, dikonversi ke unix UTC (−7 jam). Pratinjau net dan "avg sesudah" memakai `/api/spot/simulate` untuk BUY. Pesan 409/422 dari API ditampilkan di form.
- **Simulasi** memakai komponen nominal ⇄ qty yang sama, dengan debounce 300 ms ke `/api/spot/simulate`.
- **Tabel**: kolom spec 5.4, terbaru di atas, PnL jual berwarna, tombol edit dan hapus (hapus pakai `confirm`). Di 393px, tabel bisa digeser horizontal atau berubah menjadi kartu.
- **Import**: pilih file → tampilkan pratinjau (baru/dilewati/error) → tombol Konfirmasi. **Export**: link ke `/api/spot/export`.
- Floating ditulis "sebelum fee jual". Label sumber: "USD = BTC/USDT (MEXC)".

- [ ] **Step 1: Bangun halaman sesuai keputusan di atas.**

- [ ] **Step 2: Jalankan test UI dan seluruh test**

Run: `.venv/bin/pytest -q`
Expected: semua PASS

- [ ] **Step 3: Cek di browser** (preview bot lokal, login, buka `/spot`). Import CSV pemilik dari `data/indodax-spot/`, lalu pastikan:
  - ringkasan menunjukkan hold 0,0265264384 BTC, avg Rp 973.638.552, realized −Rp 1.247.340, BEP Rp 1.020.661.070
  - 16 penanda muncul di chart 1d; hover (desktop) dan ketuk (viewport 393px) memunculkan popup
  - toggle USD mengganti candle dan avg
  - isi nominal → qty terhitung dan sebaliknya; garis simulasi muncul
  - import ulang file yang sama → 0 baru, 16 dilewati
  - export terunduh dengan nama yang benar
  - tidak ada error di console

  Simpan screenshot desktop dan HP sebagai bukti.

- [ ] **Step 4: Commit**

```bash
git add bot/web/static/spot.html bot/web/static/spot.js bot/web/static/shell.js bot/web/static/app.css bot/web/static/chart.js tests/test_ui_style.py
git commit -m "feat(spot): halaman Spot dengan chart penanda, simulasi, form, import/export"
```

---

### Task 8: Dokumen dan status

`Tingkat: gampang · Model: haiku`

**Files:**
- Modify: `docs/CHANGELOG.md`, `docs/superpowers/README.md`, `docs/superpowers/specs/2026-12-16-spot-tracker-design.md`, plan ini

- [ ] **Step 1:** Tambahkan baris **Fitur** di changelog dengan rentang commit Task 1–7, perilaku dari sisi pemilik, migrasi `0003` yang jalan otomatis, rollback (`git revert <awal>^..<akhir>` lalu `alembic downgrade 0002`), dan `Deploy: belum`.
- [ ] **Step 2:** Ubah status spec dan plan menjadi `Selesai, dikerjakan <tanggal>, commit <awal>..<akhir>`, dan perbarui baris yang sama di tabel README (kolom Plan, Status, Commit).
- [ ] **Step 3:** Jalankan `.venv/bin/pytest -q`. Expected: PASS
- [ ] **Step 4: Commit**

```bash
git add docs/CHANGELOG.md docs/superpowers/README.md docs/superpowers/specs/2026-12-16-spot-tracker-design.md docs/superpowers/plans/2026-12-16-spot-tracker.md
git commit -m "docs: changelog dan status Spot Tracker"
```

---

## Urutan dan paralel

Task 1 → 2 → 3 → 4 berurutan (saling bergantung). Task 5 hanya bergantung pada `bot/market/feed.py`, jadi boleh berjalan bersamaan dengan Task 2–4 (file berbeda). Task 6 menunggu 1–5. Task 7 menunggu 6. Task 8 terakhir.
