# Menu Cycle (DCL, WCL, 4-year cycle) Implementation Plan

Status: Selesai (2026-12-19; 6 task + perbaikan review akhir) Dihapus dari kode 2026-12-22 (`d957b60`): fitur pindah ke aplikasi BTC Trade and Investment.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Halaman web `/cycle` yang berisi:
- chart spot Binance BTCUSDT sejak 2017 (W/D/4H/1H);
- tanda DCL, WCL, dan 4-year low;
- jendela perkiraan berikutnya;
- kartu posisi siklus.

**Architecture:**
- Paket baru `bot/cycle/` berisi empat bagian: klien Binance, penyimpanan candle di tabel `market_candles`, deteksi murni (tanpa I/O), dan `CycleService`. Service mengisi data di latar belakang dan menyimpan hasil deteksi sementara.
- Service dijalankan dari lifespan app, **terpisah dari BotRunner**. Kalau service gagal, trading tidak terdampak.
- Frontend: halaman baru memakai Lightweight Charts yang sudah ada, ditambah overlay DOM untuk area arsir dan garis vertikal.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy + Alembic, httpx, Lightweight Charts v4 (vendor), ES modules.

**Spec:** [`docs/superpowers/specs/2026-12-19-menu-cycle-design.md`](../specs/2026-12-19-menu-cycle-design.md)

## Global Constraints

- **Halaman info saja.** Engine, Risk Guard, Paper Broker, dan BotRunner tidak di-import oleh atau dari `bot/cycle/`.
- **Sumber data:** `https://data-api.binance.vision/api/v3/klines`, `symbol=BTCUSDT`, interval `1w 1d 4h 1h`, maksimal 1000 candle per permintaan. Isi data mulai `1502928000` (2017-08-17 UTC).
- Waktu disimpan dan dikirim API dalam **unix detik UTC**. Axis chart ditampilkan dalam WIB, seperti `chart.js`.
- Hanya candle yang sudah tutup yang disimpan, yaitu `open_time + step <= now`.
- **Konstanta deteksi:**
  - `DCL_MIN_DAYS = 40`, `SMA_LEN = 10`;
  - WCL dicari dalam 22–40 minggu dari WCL sebelumnya;
  - jendela DCL 55–75 hari, jendela WCL 28–32 minggu, jendela 4Y = 4 tahun ± 3 bulan.
- **`FOUR_YEAR_LOWS`:** `2015-01-14` (152.4, di luar data), `2018-12-15` (3156.26), `2022-11-21` (15476.0).
- Teks UI berbahasa Indonesia, warna hanya dari `PALETTE` di `shell.js`.
- Tidak ada data pengguna di permintaan ke Binance.

## Review Focus

1. **Lookahead.** Daftar DCL yang dihitung dari data sampai hari *k* harus sama persis dengan awal daftar dari data penuh. Kalau tidak, tanda bisa berpindah.
2. **Binance tidak bisa dihubungi atau membalas error.** Service tidak boleh crash, data lama tetap tersaji, dan `state.data.error` terisi.
3. **Data kosong atau terlalu sedikit** (DB baru, saat pengisian). `/api/cycle/state` mengembalikan `ready: false`, bukan error 500.
4. **Candle yang belum tutup** dari Binance tidak boleh masuk DB atau ikut deteksi.
5. **Jendela perkiraan yang sudah lewat** tanpa DCL baru harus memberi label `late_days > 0`, bukan jendela negatif atau hilang.

---

### Task 1: Tabel `market_candles` dan migrasi 0003

Tingkat: gampang · Model: haiku

**Files:**
- Modify: `bot/models.py` (class `MarketCandle`)
- Create: `migrations/versions/0003_market_candles.py`
- Test: `tests/test_cycle_store.py`

**Interfaces:**
- Produces: `MarketCandle(interval: str(4), time: BigInteger, open, high, low, close, volume: Double)`, dengan primary key gabungan `(interval, time)`.

- [ ] **Step 1: Tulis test yang gagal** `test_market_candle_roundtrip`: `init_db` sqlite memori, simpan dua baris `("1d", t)` dan `("1h", t)` dengan `t` yang sama, baca kembali → 2 baris. Baris kedua `("1d", t)` harus memicu `IntegrityError`.
- [ ] **Step 2:** `.venv/bin/pytest tests/test_cycle_store.py -v` → FAIL (import `MarketCandle`).
- [ ] **Step 3:** Tambahkan model, lalu migrasi `0003`, revises `0002`, `op.create_table` dengan kolom yang sama. Downgrade = `drop_table`.
- [ ] **Step 4:** Test lulus. Lalu cek `alembic upgrade head` di sqlite file sementara: `DATABASE_URL=sqlite:////tmp/x.db .venv/bin/python -c "from bot.db import run_migrations; run_migrations('sqlite:////tmp/x.db')"` → tanpa error.
- [ ] **Step 5:** Commit `feat(cycle): tabel market_candles`.

### Task 2: Klien Binance dan sinkronisasi candle

Tingkat: sedang · Model: sonnet

**Files:**
- Create: `bot/cycle/__init__.py`, `bot/cycle/source.py`, `bot/cycle/store.py`
- Test: `tests/test_cycle_store.py` (lanjutan)

**Interfaces:**
- Consumes: `MarketCandle` (Task 1), `bot.market.types.Candle(time, open, high, low, close, volume)`.
- Produces:
  - `STEP = {"1w": 604800, "1d": 86400, "4h": 14400, "1h": 3600}`, `START_TS = 1502928000`.
  - `parse_binance(rows: list[list]) -> list[Candle]`: kolom 0 = open time dalam ms → detik; kolom 1–5 = OHLCV sebagai float.
  - `class BinanceKlines(base="https://data-api.binance.vision", http=None)` dengan `async fetch(interval: str, start: int, limit: int = 1000) -> list[Candle]`. Parameter `startTime` dikirim dalam ms. Retry 3 kali dengan backoff 0.5 dan 1 detik, setelah itu raise `BinanceError`.
  - `upsert(s, interval, candles) -> int`, `last_time(s, interval) -> int | None`, `load(s, interval, before: int | None, limit: int) -> list[Candle]` (urut naik, `time < before`).
  - `async sync_interval(sf, client, interval, now) -> int`: mulai dari `last_time + step`, atau `START_TS` kalau kosong, lalu ambil per 1000 sampai habis. Hanya candle dengan `time + step <= now` yang disimpan. Mengembalikan jumlah baris baru.

- [ ] **Step 1: Tulis test yang gagal:**
  - `test_parse_binance_ms_to_s`
  - `test_sync_backfills_in_chunks`: fake client mengembalikan 2500 candle `1h` dalam potongan 1000/1000/500, lalu `[]` → 2500 baris, dan `fetch` dipanggil dengan start berurutan.
  - `test_sync_skips_open_candle`: candle terakhir `time + step > now` tidak disimpan.
  - `test_sync_incremental`: sync kedua hanya meminta mulai `last_time + step`.
  - `test_load_before_and_limit`
- [ ] **Step 2:** `.venv/bin/pytest tests/test_cycle_store.py -v` → FAIL.
- [ ] **Step 3:** Implementasi. `upsert` dibuat aman untuk sqlite dan MySQL: ambil `time` yang sudah ada di rentang itu, lalu insert sisanya saja.
- [ ] **Step 4:** Test lulus.
- [ ] **Step 5:** Commit `feat(cycle): klien Binance dan sinkronisasi candle`.

### Task 3: Deteksi DCL, WCL, 4-year, dan jendela perkiraan

Tingkat: sulit · Model: opus (dikerjakan di sesi utama)

**Files:**
- Create: `bot/cycle/detect.py`
- Test: `tests/test_cycle_detect.py`

**Interfaces:**
- Consumes: `list[Candle]` harian yang sudah tutup, urut naik.
- Produces:
  - `@dataclass DCL(low_ts, low, confirm_ts, gap_days: int | None, failed: bool, top_ts: int | None, translation: "kiri"|"kanan"|None)`.
    - `top_ts` dan `translation` hanya terisi untuk siklus yang sudah ditutup DCL berikutnya.
  - `@dataclass WCL(low_ts, low, gap_weeks: float | None, confirmed: bool)`.
  - `detect_dcl(daily) -> list[DCL]`, mengikuti spec §5 (kandidat sejak hari ke-40, konfirmasi cross SMA10, DCL pertama = low terendah di 75 hari pertama).
  - `detect_wcl(dcls, daily_last_ts) -> list[WCL]`, mengikuti spec §5 (22–40 minggu; terkonfirmasi saat DCL berikutnya lebih tinggi atau 40 minggu sudah lewat).
  - `FOUR_YEAR_LOWS: list[tuple[str, float]]`.
  - `cycle_state(daily, now) -> dict` dengan kunci:
    - `ready`;
    - `dcl`, `wcl`, `four_year` (list dict);
    - `windows`: `{"dcl": {start, end, late_days}, "wcl": {...}, "four_year": {...}}`;
    - `now`: `{dcl_day, wcl_week, four_year_month, failed, translation_so_far}`.

    `ready` bernilai false kalau data harian kurang dari 120 candle.

- [ ] **Step 1: Tulis test yang gagal.** Data sintetis: harga sinus dengan low setiap 60 hari dan tren naik ringan.
  - `test_dcl_found_every_60_days`: gap semua DCL setelah yang pertama = 60 ± 1.
  - `test_dcl_confirmed_only_after_sma_cross`: `confirm_ts` > `low_ts`, dan di hari konfirmasi close > SMA10 sementara close kemarin ≤ SMA10.
  - `test_no_lookahead`: untuk setiap k di beberapa titik, `detect_dcl(daily[:k])` sama dengan awal dari `detect_dcl(daily)`, dengan field yang sudah final dibandingkan.
  - `test_failed_when_low_broken`: suntik satu hari dengan low di bawah DCL terakhir → `failed` True.
  - `test_translation_left_right`: puncak di hari 20 → "kiri", di hari 40 → "kanan".
  - `test_wcl_lowest_dcl_in_22_40_weeks`
  - `test_windows_formula`: DCL terakhir di t → jendela `[t+55d, t+75d]`; WCL `[t+28w, t+32w]`; 4Y dari 2022-11-21 → `[2026-08-21, 2027-02-21]` (± 3 bulan kalender).
  - `test_window_late_days`: `now` lewat 10 hari dari ujung jendela DCL → `late_days == 10`.
  - `test_state_not_ready_with_little_data`
- [ ] **Step 2:** `.venv/bin/pytest tests/test_cycle_detect.py -v` → FAIL.
- [ ] **Step 3:** Implementasi, dengan aturan yang sama seperti skrip uji 19 Des (`detect` di `cycles2.py`, logika sudah dijelaskan di spec §5).
- [ ] **Step 4:** Test lulus. Lalu cek sanity di data lokal `data/binance/BTC_USDT_Day1.json.gz` (sampai Nov 2025): jumlah DCL harus sekitar 45 dengan median gap sekitar 44, sesuai uji 19 Des.
- [ ] **Step 5:** Commit `feat(cycle): deteksi DCL, WCL, 4-year dan jendela perkiraan`.

### Task 4: CycleService, API, dan pemasangan di app

Tingkat: sedang · Model: sonnet

**Files:**
- Create: `bot/cycle/service.py`
- Modify:
  - `bot/web/app.py`: parameter `cycle=None`; lifespan memanggil `await cycle.start()` setelah runner start dan `await cycle.stop()` sebelum runner stop; `PAGES["/cycle"] = "cycle"`.
  - `bot/web/api.py`: dua route.
  - `bot/__main__.py`: buat `CycleService(sf, BinanceKlines())`.
- Test: `tests/test_cycle_api.py`

**Interfaces:**
- Consumes: Task 2 (`sync_interval`, `load`, `STEP`), Task 3 (`cycle_state`).
- Produces:
  - `class CycleService(sf, client, every: int = 300)`:
    - `async start()`: membuat satu task saja, tidak await pengisian.
    - `async stop()`.
    - `async sync_once(now)`: urutan `1d`, `1w`, `4h`, `1h`. Error per interval dicatat di `self.error`, interval lain tetap jalan. State dihitung ulang kalau ada candle `1d` baru.
    - `state(now) -> dict`: hasil `cycle_state` ditambah `data: {filling: bool, last: {interval: ts}, error: str | None}`.
  - Route `GET /api/cycle/candles?tf=1w|1d|4h|1h&before=&limit=` (limit 1..1500, default 1000), dan `GET /api/cycle/state`. Keduanya butuh login (`authed`) dan mengembalikan 503 kalau `app.state.cycle` None.

- [ ] **Step 1: Tulis test yang gagal**, dengan fake client dan `Rig` dari `tests/test_web.py` ditambah `cycle`:
  - `test_cycle_candles_requires_login`
  - `test_cycle_candles_paged`: `before` dan `limit` dihormati, urut naik.
  - `test_cycle_state_not_ready_when_empty`: 200 dan `ready: false`.
  - `test_sync_error_kept_and_old_data_served`: fake client raise → `data.error` terisi, candle lama tetap keluar.
  - `test_cycle_page_route`: `/cycle` → 200 setelah login.
  - `test_service_start_does_not_block`: `start()` selesai < 0.1 detik walau fake client lambat.
- [ ] **Step 2:** `.venv/bin/pytest tests/test_cycle_api.py -v` → FAIL.
- [ ] **Step 3:** Implementasi. Panggilan DB dijalankan lewat `asyncio.to_thread`.
- [ ] **Step 4:** `.venv/bin/pytest tests/test_cycle_api.py tests/test_web.py -v` → lulus.
- [ ] **Step 5:** Commit `feat(cycle): CycleService dan API /api/cycle`.

### Task 5: Halaman `/cycle`

Tingkat: sedang · Model: sonnet

**Files:**
- Create: `bot/web/static/cycle.html`, `bot/web/static/cycle.js`
- Modify:
  - `bot/web/static/shell.js`: tab `["/cycle", "Cycle"]` setelah Performa.
  - `bot/web/static/app.css`: kelas `.cycle-band`, `.cycle-vline`, `.cycle-card`.
- Test: verifikasi di browser (tidak ada test JS di repo).

**Interfaces:**
- Consumes: `/api/cycle/candles`, `/api/cycle/state`, `createCandleChart` dari `chart.js` (dengan `setMarkers`), dan `el`, `api`, `PALETTE` dari `shell.js`.

- [ ] **Step 1: Kartu ringkasan** sesuai spec §7. Baris DCL, WCL, dan 4Y memakai `state.now` dan `state.windows`, plus baris pengingat. Saat `ready: false`, tampilkan "Data sedang dimuat (…)" lalu cek ulang setiap 10 detik.
- [ ] **Step 2: Chart dan tombol timeframe** W/D/4H/1H. Saat pertama dibuka, ambil 1000 candle. Saat `visibleLogicalRange.from < 50`, ambil 1000 candle sebelum candle pertama lalu gabungkan, satu permintaan dalam satu waktu. Tambahkan whitespace bar ke masa depan sampai ujung jendela 4Y + 1 langkah.
- [ ] **Step 3: Tanda.**
  - DCL dan WCL lewat `setMarkers`, dengan warna failed yang berbeda.
  - 4-year low sebagai garis vertikal overlay.
  - Area arsir jendela (DCL/WCL/4Y) sebagai overlay DOM, posisinya dari `timeScale().timeToCoordinate`. Posisi diperbarui saat range berubah dan saat ukuran chart berubah.
  - Di 4H/1H, tanda diletakkan di candle dengan low terendah pada hari DCL. Itu dicari dari candle yang sudah dimuat; kalau belum dimuat, pakai awal hari.
  - Tooltip tanda berisi tanggal, low, gap, dan tanggal konfirmasi.
- [ ] **Step 4: Verifikasi.**
  - Jalankan bot lokal (`scripts/local.sh` atau preview), buka `/cycle`, cek console tanpa error.
  - Cek keempat timeframe, geser ke 2018, dan pastikan tanda 4-year 2018 dan 2022 terlihat dan area arsir 4Y ada di Agu 2026 – Feb 2027.
  - Ambil screenshot.
- [ ] **Step 5:** Commit `feat(cycle): halaman Cycle`.

### Task 6: Dokumen dan status

Tingkat: gampang · Model: haiku (dikerjakan di sesi utama karena kecil)

- [ ] **Step 1:**
  - `docs/CHANGELOG.md` 2026-12-19 › Fitur: satu baris menu Cycle, dengan `Deploy: belum`.
  - Status spec dan plan → Selesai, dengan tanggal dan rentang commit; tabel README diperbarui juga.
- [ ] **Step 2:** `.venv/bin/pytest` → semua lulus.
- [ ] **Step 3:** Commit `docs: menu Cycle selesai`.
