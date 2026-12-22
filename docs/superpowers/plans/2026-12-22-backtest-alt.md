# Backtest alt coin tanpa AI (T1-LONG multi-koin) — plan

Status: Selesai (2026-12-22, `3d789af..006f6c3`; strategi tidak lolos)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Menguji T1-LONG di 30 alt teratas (2020–2026) dengan scanner, batas 3 posisi, dan fee API MEXC, lalu menilai lolos atau tidak menurut spec §6.

**Architecture:** Empat modul baru di `bot/backtest/`: arsip data, pemilihan koin, mesin portofolio, dan laporan. Mesin berjalan per jendela 4h, dan candle 5m hanya dibuka bila ada posisi atau harga bisa menyentuh level entry. Satu `SimBroker` per koin dipakai ulang tanpa diubah.

**Tech Stack:** Python 3.11, httpx, pytest. Tidak ada dependency baru.

**Spec:** [`docs/superpowers/specs/2026-12-22-backtest-alt-design.md`](../specs/2026-12-22-backtest-alt-design.md)

## Global Constraints

- Bot live dan mesin backtest lama (`engine.py`, `sim.py`, `t1_baseline.py`, `position_sizer.py`) tidak diubah.
- Fee API: `taker_pct=0.08`, `maker_pct=0.06`. Slippage: peringkat volume 1–10 `0.05`, 11–30 `0.10`, BTC `0.02`, delisting `1.0` (semua persen).
- ALT-SCAN: 10 terkuat dari 30, maks 3 posisi, risiko 0,5%. Ekuitas awal 1.000. `max_leverage` = default `BotSettings()`. `MMR = 0.01` untuk alt, `0.004` untuk BTC. `LIQ_BUFFER_PCT = 0.2`.
- IS `2020-01-01` – `2024-01-01`; OOS `2024-01-01` – `2025-12-01`; Uji 2026 `2025-12-01` – `2026-12-01` (UTC, akhir eksklusif). Setiap periode mulai dengan ekuitas baru.
- Keputusan di waktu T hanya memakai candle yang sudah tutup di T.
- Data di `data/alt/`, hasil di `data/backtest/` (keduanya sudah di luar git). Teks CLI dan laporan dalam Bahasa Indonesia.
- Parameter tidak diubah setelah hasil dilihat.

## Review Focus

1. **Koin delisting saat posisi terbuka:** ditutup di candle terakhir yang ada, bukan menggantung atau hilang dari hasil. Tes di Task 3.
2. **Candle hilang di tengah data:** mesin tidak berhenti dan tidak membaca candle koin lain di waktu yang salah. Tes di Task 3.
3. **Data masa depan bocor lewat daftar koin:** volume bulan berjalan tidak memengaruhi pilihan bulan itu. Tes di Task 2.
4. **Unduhan terputus atau file rusak:** file setengah jadi tidak dianggap lengkap, dan menjalankan ulang melanjutkan sisanya. Tes di Task 1.
5. **Header CSV berbeda:** arsip lama tanpa baris judul, arsip baru dengan judul; keduanya terbaca sama. Tes di Task 1.

## Peta file

| File | Tanggung jawab |
|---|---|
| `bot/backtest/alt_archive.py` | unduh, cek checksum, baca zip Binance |
| `bot/backtest/alt_universe.py` | 30 koin per bulan, daftar pengecualian |
| `bot/backtest/alt_engine.py` | simulasi multi-koin |
| `bot/backtest/alt_report.py` | statistik, kriteria, ringkasan |
| `bot/backtest/cli.py` | subperintah `alt-data` dan `alt-run` |

---

### Task 1: Arsip data Binance

**Tingkat: sedang · Model: sonnet**

**Files:** Create `bot/backtest/alt_archive.py`, `tests/test_alt_archive.py`

**Interfaces — Produces:**
```python
ALT_DIR: Path  # <repo>/data/alt
def parse_klines(raw_zip: bytes, period: int, quote_volume: bool = False) -> Bars
def parse_funding(raw_zip: bytes) -> list[tuple[int, float]]
def list_symbols(http: httpx.Client) -> list[str]           # berakhiran USDT, tanpa kontrak bertanggal
def list_files(http, kind: str, symbol: str, interval: str | None) -> list[tuple[str, int]]  # (key, ukuran byte)
def download(http, keys: list[str], root: Path, workers: int = 16) -> int   # jumlah file baru
class AltStore:
    def __init__(self, root: Path = ALT_DIR)
    def bars(self, symbol: str, interval: str) -> Bars      # "1d" (volume = volume USDT) atau "4h"
    def bars_5m(self, symbol: str, start: int, end: int) -> Bars  # start <= time < end, cache per bulan
    def funding(self, symbol: str) -> list[tuple[int, float]]
```
Daftar file: `https://s3-ap-northeast-1.amazonaws.com/data.binance.vision` dengan prefix `data/futures/um/monthly/{klines|fundingRate}/`, ikuti `IsTruncated`. Kolom kline: 0 = waktu buka (ms), 1–5 = OHLCV, 7 = volume USDT. Funding: `calc_time` (ms) dan `last_funding_rate`, waktu dibulatkan ke detik.

- [x] **Step 1: Tulis tes yang gagal** (zip dibuat di memori, HTTP lewat `httpx.MockTransport`)
  - `test_header_and_headerless_parse_the_same`: `parse_klines(dengan_judul, 300) == parse_klines(tanpa_judul, 300)`, dan `time[0]` dalam detik.
  - `test_quote_volume_column`: `parse_klines(raw, 86400, quote_volume=True).volume == [kolom 7]`.
  - `test_bad_checksum_is_not_kept`: checksum salah → `pytest.raises(ValueError)`, file tujuan tidak ada.
  - `test_download_resumes`: 3 key, 1 sudah ada → `download(...) == 2`, dan file yang ada tidak diminta lagi.
  - `test_bars_5m_crosses_month`: rentang 30 Jan – 2 Feb mengembalikan candle dari dua file, urut waktu.
  - `test_missing_month_returns_empty`: bulan tanpa file → `Bars` kosong, tanpa error.
- [x] **Step 2:** `.venv/bin/pytest tests/test_alt_archive.py -q` → gagal (modul belum ada).
- [x] **Step 3: Implementasi.** Unduh ke `<nama>.part`, cek SHA-256 terhadap `<key>.CHECKSUM`, lalu `rename`.
- [x] **Step 4:** perintah yang sama → semua lulus.
- [x] **Step 5:** `git commit -m "feat(backtest-alt): arsip data Binance"`

### Task 2: Pemilihan koin per bulan

**Tingkat: sedang · Model: sonnet**

**Files:** Create `bot/backtest/alt_universe.py`, `tests/test_alt_universe.py`

**Interfaces**
- Consumes: `Bars` harian dengan `volume` = volume USDT.
- Produces:
```python
EXCLUDE: frozenset[str]   # simbol lengkap, mis. "USDCUSDT"
def month_starts(start: int, end: int) -> list[int]
def monthly_universe(daily: dict[str, Bars], months: list[int], n: int = 30, min_days: int = 60) -> dict[int, list[str]]
```
Daftar per bulan urut volume terbesar dulu, seri dipecah menurut nama simbol. `EXCLUDE` awal: `BTCUSDT USDCUSDT BUSDUSDT TUSDUSDT FDUSDUSDT USDPUSDT BTCDOMUSDT DEFIUSDT FOOTBALLUSDT BLUEBIRDUSDT BTCSTUSDT XAUUSDT XAGUSDT XAUTUSDT PAXGUSDT XPTUSDT TSLAUSDT NVDAUSDT MSFTUSDT`; dilengkapi di Task 5 sebelum backtest dijalankan.

- [x] **Step 1: Tulis tes yang gagal**
  - `test_uses_only_previous_30_days`: volume koin A dinaikkan 1000× mulai tanggal 1 bulan M → daftar bulan M tidak berubah, daftar bulan M+1 berubah.
  - `test_min_history`: koin dengan 59 candle sebelum bulan M tidak masuk, 60 candle masuk.
  - `test_delisted_coin_leaves_next_month`: koin yang candle terakhirnya sebelum hari terakhir bulan lalu tidak masuk.
  - `test_excluded_never_selected`: `BTCUSDT` dan `USDCUSDT` bervolume terbesar tetap tidak masuk.
  - `test_rank_order_and_limit`: 40 koin → tepat 30, urut volume turun.
- [x] **Step 2:** `.venv/bin/pytest tests/test_alt_universe.py -q` → gagal.
- [x] **Step 3: Implementasi.**
- [x] **Step 4:** perintah yang sama → lulus.
- [x] **Step 5:** `git commit -m "feat(backtest-alt): 30 alt teratas per bulan"`

### Task 3: Mesin portofolio

**Tingkat: sulit · Model: opus**

**Files:** Create `bot/backtest/alt_engine.py`, `tests/test_alt_engine.py`

**Interfaces**
- Consumes: `AltStore` (atau objek lain dengan tiga metode yang sama), hasil `monthly_universe`, `SimBroker`, `size_order`, `Arm`, `T1_PARAMS`, `tick_path`, `ema`, `atr_simple`, `trend_4h`.
- Produces:
```python
@dataclass(frozen=True)
class AltConfig:
    name: str
    btc_filter: bool
    top_k: int | None          # None = semua koin
    max_positions: int | None  # None = tiap koin berdiri sendiri, ekuitas tetap 1.000
    risk_pct: float
    fees: Callable[[int], FeeConfig]  # peringkat volume mulai dari 1
    mmr: float = 0.01
ALT_SCAN: AltConfig   # True, 10, 3, 0.5
ALT_ALL: AltConfig    # False, None, None, 0.5
def api_fees(rank: int, slip_mult: float = 1.0) -> FeeConfig

@dataclass
class AltTrade:
    symbol: str
    rank: int
    trade: SimTrade

@dataclass
class AltResult:
    config: str
    start: int
    end: int
    trades: list[AltTrade]
    rejections: dict[str, int]   # btc_down, slot_penuh, margin_habis, leverage_impossible
    end_equity: float

def arms(c4h: Bars) -> list[Arm | None]   # per indeks candle, sama dengan t1_arm, dihitung sekali
def run_alt(store, universe: dict[int, list[str]], cfg: AltConfig, start: int, end: int,
            btc: str = "BTCUSDT") -> AltResult
```

**Urutan per jendela 4h `[b, b+4h)`** (meniru `engine.run`):
1. Di batas `b`: daftar koin bulan itu; kekuatan relatif = return 180 candle 4h koin − return BTC; koin tanpa data cukup dilewati. Arm dipasang untuk koin tanpa posisi yang lolos `top_k` dan filter BTC. Arm lama yang tidak dipasang ulang hangus.
2. Koin tanpa posisi yang high candle 4h-nya di jendela itu < `arm.hi` dilewati tanpa membuka 5m (jalan pintas, tidak dipakai untuk keputusan). Bila candle 4h itu tidak ada, 5m tetap dibuka.
3. Per candle 5m: koin yang punya posisi dulu, lalu koin ber-arm urut kekuatan relatif. Tiap koin menelusuri `tick_path` seperti `engine.run`: keluar, lalu entry bila harga ≥ `arm.hi`. Jumlah slot dibaca di awal candle.
4. Setelah tick: funding yang jatuh tempo ≤ akhir candle, di harga close, hanya untuk posisi yang terisi sebelum settle.
5. Ekuitas portofolio = 1.000 + PnL terealisasi. Sebelum entry, `broker.equity` diisi ekuitas itu, `size_order` dipanggil dengan `risk_pct`, dan entry ditolak `margin_habis` bila jumlah `notional / leverage` semua posisi melebihi ekuitas.
6. Candle 5m koin habis untuk selamanya saat posisi terbuka → tutup di close terakhir, alasan `DELIST`, slippage 1%. Posisi yang masih terbuka di `end` ditutup dengan alasan `END`.

- [x] **Step 1: Tulis tes yang gagal** (store palsu di memori berisi candle buatan)
  - `test_arms_equal_t1_arm`: untuk semua k di 200 candle acak ber-seed, `arms(b)[k] == t1_arm(candle 0..k)`.
  - `test_max_three_positions`: 5 koin tembus bersamaan → 3 posisi, yaitu 3 terkuat; `rejections["slot_penuh"] == 2`.
  - `test_btc_down_blocks_entry`: tren 4h BTC `DOWN` → 0 trade untuk ALT-SCAN, ada trade untuk ALT-ALL.
  - `test_top_k_limits_arms`: koin peringkat 11 tembus → tidak ada trade.
  - `test_risk_is_half_percent`: `trade.risk_usdt == pytest.approx(5.0)` untuk trade pertama.
  - `test_delisted_position_closed`: data koin berhenti → 1 trade, `exit_reason == "DELIST"`, harga keluar = close terakhir × 0,99.
  - `test_gap_in_5m_is_skipped`: 1 jam candle hilang di satu koin → hasil koin lain sama dengan tanpa lubang.
  - `test_position_survives_leaving_universe`: koin keluar dari daftar bulan depan → posisi tetap berjalan sampai SL/TP, tanpa entry baru.
  - `test_no_lookahead`: ubah semua candle setelah T → trade yang masuk sebelum T punya `filled_ts`, `fill_price`, dan simbol yang sama.
  - `test_parity_btc_t1_long` (`@pytest.mark.slow`): data `load_data()` dibungkus jadi store berisi satu koin; config tanpa filter, `max_positions=1`, `risk_pct=1.0`, `FeeConfig(0.02, 0.0, 0.02)`, `mmr=0.004`. Dibanding `engine.run(d, "T1-LONG", None, lo, hi)`: jumlah trade 115 (IS) dan 59 (OOS), `filled_ts` dan `exit_reason` identik, selisih `r` tiap trade < 0,01.
- [x] **Step 2:** `.venv/bin/pytest tests/test_alt_engine.py -q` → gagal.
- [x] **Step 3: Implementasi.**
- [x] **Step 4:** perintah yang sama → lulus, termasuk paritas.
- [x] **Step 5:** `git commit -m "feat(backtest-alt): mesin portofolio multi-koin"`

### Task 4: Laporan dan CLI

**Tingkat: sedang · Model: sonnet**

**Files:** Create `bot/backtest/alt_report.py`, `tests/test_alt_report.py`; Modify `bot/backtest/cli.py`, `tests/test_backtest_cli.py`

**Interfaces**
- Consumes: `AltResult`, `summarize`, `AltStore`, `download`, `monthly_universe`, `run_alt`.
- Produces:
```python
def monthly_t_stat(trades: list[AltTrade]) -> float     # rata-rata R per bulan / (stdev / akar n bulan)
def verdict(is_: list[AltTrade], oos: list[AltTrade]) -> tuple[bool, list[tuple[str, bool, str]]]
def on_mexc(symbol: str, mexc: set[str]) -> bool        # 1000PEPEUSDT cocok dengan PEPE_USDT atau 1000PEPE_USDT
def write(out: Path, results: dict[str, dict[str, AltResult]], mexc: set[str]) -> None
```
CLI:
- `alt-data --list`: unduh candle 1d, tampilkan daftar koin yang pernah terpilih, dan ukuran total 4h, 5m, dan funding **tanpa** mengunduhnya.
- `alt-data`: unduh semuanya, plus daftar kontrak MEXC dari `https://contract.mexc.fm/api/v1/contract/detail` ke `data/alt/mexc_symbols.json`.
- `alt-run`: ALT-SCAN, ALT-SCAN slippage 2×, ALT-ALL, dan BTC T1-LONG fee API, masing-masing untuk IS, OOS, dan Uji 2026. Kombinasi dijalankan paralel dengan `ProcessPoolExecutor(max_workers=min(4, os.cpu_count() - 2))`.

- [x] **Step 1: Tulis tes yang gagal**
  - `test_verdict_all_pass` dan satu tes gagal per kriteria: PF 1,19; 99 trade; rata-rata R 0,141; positif hanya karena satu koin; positif hanya karena satu tahun.
  - `test_monthly_t_stat`: R bulanan `[1, 2, 3]` → `pytest.approx(3.4641, abs=1e-3)`.
  - `test_on_mexc_strips_multiplier`: `1000PEPEUSDT` cocok dengan `{"PEPE_USDT"}`; `ABCUSDT` tidak.
  - `test_write_creates_files`: `summary.json`, `trades.csv`, `ringkasan.md` ada; ringkasan memuat "Uji 2026" dan kelima kriteria.
  - `test_write_with_zero_trades`: hasil kosong → file tetap dibuat, status "Tidak lolos".
  - `test_alt_data_list_does_not_download_5m`: hanya file 1d yang diunduh.
- [x] **Step 2:** `.venv/bin/pytest tests/test_alt_report.py tests/test_backtest_cli.py -q` → gagal.
- [x] **Step 3: Implementasi.**
- [x] **Step 4:** perintah yang sama → lulus.
- [x] **Step 5:** `git commit -m "feat(backtest-alt): laporan dan CLI"`

### Task 5: Unduh, jalankan, dan nilai

**Tingkat: sulit · Model: opus** (dikerjakan di sesi utama)

**Files:** Modify `bot/backtest/alt_universe.py` (`EXCLUDE`), spec (bagian Hasil dan status)

- [x] **Step 1:** `.venv/bin/python -m bot.backtest alt-data --list` → daftar koin dan ukuran. **Laporkan ukuran ke pemilik dan tunggu setuju** sebelum mengunduh sisanya.
- [x] **Step 2:** Periksa daftar koin. Tambahkan simbol non-kripto ke `EXCLUDE` dan ulangi Step 1 sampai bersih. Ini dilakukan sebelum hasil apa pun terlihat. Commit.
- [x] **Step 3:** `.venv/bin/python -m bot.backtest alt-data` → selesai tanpa error checksum.
- [x] **Step 4:** `.venv/bin/python -m bot.backtest alt-run` → tiga file keluaran.
- [x] **Step 5:** Cek manual 5 trade acak dari `trades.csv` terhadap candle 5m: harga entry ≥ level Donchian, SL = entry − 2× ATR, dan alasan keluar sesuai candle.
- [x] **Step 6:** Tulis hasil di spec: tabel semua varian, status tiap kriteria, Uji 2026, dan kesimpulan apa adanya. Commit.

### Task 6: Dokumen dan verifikasi akhir

**Tingkat: gampang · Model: haiku**

**Files:** Modify `docs/CHANGELOG.md`, `docs/ringkasan-bot.md` (§5, §6, §8, tanggal), `docs/superpowers/README.md`, status spec dan plan, `README.md` (perintah `alt-data` dan `alt-run`)

- [x] **Step 1:** Perbarui dokumen memakai angka dari Task 5.
- [x] **Step 2:** `.venv/bin/pytest -q` → semua lulus.
- [x] **Step 3:** Commit dan push `feat/backtest-alt`, lalu tunggu persetujuan merge.
