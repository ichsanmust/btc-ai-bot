# Replay historis — Implementation Plan

Status: Selesai (2026-12-17, `1be23d7..7a878a3`; uji NanoGPT asli 30 panggilan di turun-1 berhasil)
Tanggal: 2026-12-17

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** CLI `python -m bot.replay` yang menjalankan Entry Agent + Position Manager dengan mesin bot asli di data candle historis, lalu membuat laporan HTML (AI vs T1) dan laporan perbandingan dua percobaan.

**Architecture:** Paket baru `bot/replay/`. Data Binance dimuat dan disamarkan (`data.py`), lalu disajikan lewat `ReplayMarketView` (`market.py`). `driver.py` menjalankan `AIRunner`, `T1Baseline`, dan dua `PaperBroker` asli dengan jam buatan, di atas SQLite baru per jendela. `metrics.py` membaca database replay dan menghitung angka. `report.py` menulis HTML. Kode bot yang ada tidak diubah kecuali benar-benar perlu.

**Tech Stack:** Python 3.11+, asyncio, SQLAlchemy (SQLite untuk replay), pytest, LLM lewat `bot.ai.llm.LLMClient` (NanoGPT).

**Spec:** [`docs/superpowers/specs/2026-12-17-replay-historis-design.md`](../specs/2026-12-17-replay-historis-design.md)

## Global Constraints

- Replay tidak boleh menyentuh database MySQL live, Telegram, atau port web. `Notifier("", "")` (tanpa token, `send` langsung return) dan `EventHub()` tanpa subscriber dipakai di replay.
- Setiap jendela: SQLite baru di `data/replay/<run_id>/<window>.db`, saldo awal `paper_start_equity` (default 1000), `PaperPeriod.started_ts` = awal jendela.
- Panjang jendela 14 hari. Pemanasan sebelum jendela: 260 candle 4h (±44 hari). AI mulai ditanya di jam pertama jendela.
- Tick: setiap candle 5m jadi 30 tick (tiap 10 detik) di jalur buka → (high atau low yang lebih dekat ke open dulu) → yang lain → tutup.
- Penyamaran: semua timestamp digeser kelipatan 7 hari ke tahun 2031–2033. Harga OHLC dikalikan faktor acak per jendela `[0.85, 1.15]`. Volume dan rate funding tidak diubah. `--no-mask` mematikan keduanya. `--seed` membuat hasil bisa diulang. Faktor dan pergeseran disimpan di `meta.json`, dan laporan menampilkan nilai asli.
- Waktu berpikir AI dianggap nol: setiap keputusan ditunggu (`await ai.drain()`) sebelum tick berikutnya.
- Setting replay = default `BotSettings`, ditimpa `--settings file.json`, ditambah `llm_model` (default: setting live `llm_model` atau `env.llm_model`). Nilai akhirnya ditulis ke tabel `settings` database replay dan ke `meta.json`.
- Jendela tetap: `bot/replay/windows.json` di-commit. Jendela yang sudah ada tidak boleh diubah, hanya boleh ditambah.
- Metrik utama: rata-rata R per trade. Laporan memberi peringatan bila jumlah trade < 30.
- `run` mencetak perkiraan panggilan dan token, lalu meminta konfirmasi (`--yes` untuk melewati). `--max-calls N` menghentikan percobaan bila jumlah panggilan LLM melewati N, dan hasil sejauh itu tetap dilaporkan.
- `data/replay/` tidak masuk git (`data/` sudah di-ignore).

## Review Focus

1. **Data Binance tidak ada / jendela di luar rentang data** (2020-01-01 s.d. 2025-12-01): `run` harus berhenti dengan pesan jelas sebelum memanggil LLM, bukan traceback. Test ada di Task 1.
2. **Posisi masih terbuka saat jendela berakhir:** simulasi lanjut tanpa entry baru (`bot_enabled=false`), Position Manager tetap jalan, sampai posisi tutup atau batas waktu tahan. Trade itu ikut dihitung. Test ada di Task 4.
3. **`--max-calls` tercapai di tengah jendela:** percobaan berhenti dengan rapi, database dan laporan tetap dibuat dengan tanda "dihentikan: batas panggilan". Test ada di Task 4.
4. **AI gagal menjawab / LLM error berturut-turut:** replay tidak crash. Keputusan tercatat FAILED seperti live, lalu lanjut. Test ada di Task 4.
5. **Jendela tanpa trade sama sekali:** laporan dan `compare` tidak boleh membagi dengan nol. Metrik tampil "—". Test ada di Task 5.

---

### Task 1: Data historis, penyamaran, tick, dan jendela

Tingkat: sedang · Model: sonnet

**Files:**
- Create: `bot/replay/__init__.py` (kosong), `bot/replay/data.py`, `bot/replay/windows.py`, `bot/replay/windows.json`
- Test: `tests/test_replay_data.py`

**Interfaces:**
- Produces:
  - `class DataMissing(Exception)`
  - `@dataclass(frozen=True) class Mask: time_shift: int; price_factor: float` dengan `Mask.none()` = `Mask(0, 1.0)`, `Mask.random(seed: int, start_ts: int) -> Mask` (pergeseran kelipatan 604800 detik sehingga `start_ts + shift` jatuh di 2031–2033; faktor `[0.85, 1.15]`)
  - `@dataclass class Series: c5m: list[Candle]; c1h: list[Candle]; c4h: list[Candle]; c1d: list[Candle]; funding: list[tuple[int, float]]` (semua sudah disamarkan dan terurut)
  - `load_series(data_dir: Path, start: int, end: int, mask: Mask) -> Series`: memuat `BTC_USDT_Min5/Min60/Hour4/Day1.json.gz` dan `BTCUSDT_funding.json.gz` untuk `[start - 260*4*3600, end + 72*3600]`. Raise `DataMissing` bila file tidak ada atau rentang tidak tertutup data.
  - `tick_path(c: Candle, n: int = 30) -> list[tuple[int, float]]`: tick ke-i di `c.time + i*10`, i = 0..29.
  - `minute_candles(c: Candle) -> list[Candle]`: 5 candle 1m dari jalur `tick_path` yang sama (untuk `simulate_hold`).
  - `@dataclass(frozen=True) class Window: name: str; regime: str; start: int` dengan `end = start + 14*86400`
  - `load_windows(path: Path = WINDOWS_JSON) -> list[Window]`, `pick_windows(regime_series: list[dict], years: tuple[int, int]) -> list[Window]`

- [ ] **Step 1: Tulis test yang gagal**

```python
def test_mask_shifts_whole_weeks_and_scales_prices(): ...
    # Mask.random(seed=1, start_ts=ts(2024,3,4)): time_shift % 604800 == 0,
    # tahun (start+shift) in 2031..2033, 0.85 <= price_factor <= 1.15; seed sama -> Mask sama
def test_load_series_applies_mask_and_keeps_volume_and_funding_rate(tmp_path): ...
    # file gz kecil buatan; c1h[0].open == asli*factor, volume sama, funding rate sama, ts += shift
def test_load_series_raises_data_missing_for_absent_dir_or_range(tmp_path): ...
def test_tick_path_order_and_timing():
    # Candle(0, open=100, high=110, low=95, close=105): high lebih dekat ke open -> 100 ... 110 ... 95 ... 105
    # 30 tick, ts 0,10,...,290, tick pertama == open, terakhir == close, min == low, max == high
def test_minute_candles_cover_the_5m_candle(): ...
    # 5 candle, time 0,60,..,240; max(high)==110, min(low)==95, open pertama==100, close terakhir==105
def test_pick_windows_by_dominant_regime_without_overlap(): ...
    # regime series sintetis; 4 jendela naik/turun/sideways/volatil, start Senin 00:00 UTC, tidak tumpang tindih
def test_committed_windows_json_valid():
    # load_windows(): 4 jendela, nama unik, semua di 2024-01-01..2025-11-15
```

- [ ] **Step 2: Jalankan, pastikan gagal** — `.venv/bin/pytest tests/test_replay_data.py -v`, gagal `ModuleNotFoundError: bot.replay`.

- [ ] **Step 3: Implementasi `data.py` dan `windows.py`** sesuai Interfaces. Aturan `pick_windows`: kandidat mulai setiap Senin 00:00 UTC di rentang tahun. Skor per kandidat adalah porsi sampel `regime_series` di 14 hari itu: naik = `TREND_UP`, turun = `TREND_DOWN`, sideways = `RANGE`+`SEPI`, volatil = `SHOCK`+`SQUEEZE`. Pilih satu per label dengan skor tertinggi, urut naik → turun → sideways → volatil, dan lewati kandidat yang tumpang tindih dengan jendela yang sudah dipilih. Nama: `naik-1`, `turun-1`, `sideways-1`, `volatil-1`.

- [ ] **Step 4: Bekukan jendela** — jalankan `pick_windows` sekali pada `data/binance/BTC_USDT_regime_series.json.gz` dengan `years=(2024, 2025)` dan tulis hasilnya ke `bot/replay/windows.json` (`[{"name","regime","start"}]`, plus field `skor` untuk informasi).

- [ ] **Step 5: Jalankan test, pastikan lulus** — `.venv/bin/pytest tests/test_replay_data.py -v`.

- [ ] **Step 6: Commit** — `git add bot/replay tests/test_replay_data.py && git commit -m "feat(replay): data historis, penyamaran, tick, jendela"`

---

### Task 2: ReplayMarketView

Tingkat: sedang · Model: sonnet

**Files:**
- Create: `bot/replay/market.py`
- Test: `tests/test_replay_market.py`

**Interfaces:**
- Consumes: `Series` (Task 1), `build_market_context`, `atr_simple`, `Funding`.
- Produces: `class ReplayMarketView` (memenuhi `MarketView` di `bot/engine/ai_runner.py`):
  - `__init__(self, series: Series, mmr: float)`
  - `price: float` (diisi driver di setiap tick)
  - `async context(self, now: int) -> dict`: candle **tutup** per `now` (1h: 260 terakhir, 4h: 260, 1d: 30), `price=self.price`, `Funding(rate=rate settle terakhir <= now, next_settle_ts=settle pertama > now)`, `oi=[]`, lalu memperbarui cache ATR.
  - `refresh_atr(self, now: int) -> None` (sinkron), `atr1h(self) -> float` (NaN sebelum refresh pertama)
  - `closed(self, tf: str, now: int, n: int) -> list[Candle]` untuk `tf` dalam `"5m","1h","4h","1d"`

- [ ] **Step 1: Tulis test yang gagal**

```python
async def test_context_uses_only_closed_candles():
    # now = 10:00:05 -> candle 1h terakhir di konteks dibuka 09:00; candle 10:00 tidak ada
def test_closed_excludes_candle_that_ends_after_now(): ...
async def test_funding_is_last_settled_rate_and_next_settle(): ...
def test_atr_nan_until_refresh_then_matches_atr_simple(): ...
async def test_open_interest_fields_are_none(): ...  # ctx["open_interest"] == {"change_1h_pct": None, "change_4h_pct": None}
```

- [ ] **Step 2: Jalankan, pastikan gagal** — `.venv/bin/pytest tests/test_replay_market.py -v`.
- [ ] **Step 3: Implementasi** dengan `bisect` pada waktu candle. Candle dianggap tutup bila `c.time + step <= now`.
- [ ] **Step 4: Jalankan, pastikan lulus.**
- [ ] **Step 5: Commit** — `git commit -m "feat(replay): ReplayMarketView dari candle historis"`

---

### Task 3: Penghitung LLM dan batas panggilan

Tingkat: gampang · Model: haiku

**Files:**
- Create: `bot/replay/llm.py`
- Test: `tests/test_replay_llm.py`

**Interfaces:**
- Consumes: `LLMClient.chat(model, system, user) -> LLMResult`
- Produces:
  - `class CallLimitReached(Exception)`
  - `class CountingLLM`: `__init__(self, inner, max_calls: int | None)`, `async chat(model, system, user) -> LLMResult` (raise `CallLimitReached` **sebelum** panggilan ke-(max_calls+1)), atribut `calls: int`, `prompt_tokens: int`, `completion_tokens: int`
  - `estimate(hours: int) -> dict` → `{"calls": round(hours * 1.15), "tokens": calls * 8000}`

- [ ] **Step 1: Tulis test yang gagal**

```python
async def test_counts_calls_and_tokens(): ...      # FakeLLM LLMResult(text, 10, 5, 7) dua kali -> calls 2, prompt 20, completion 10
async def test_raises_before_exceeding_max_calls(): ...  # max_calls=1: panggilan pertama OK, kedua raise, inner dipanggil 1x
def test_estimate(): assert estimate(336) == {"calls": 386, "tokens": 3_088_000}
```

- [ ] **Step 2–4:** jalankan (gagal), implementasi, jalankan (lulus).
- [ ] **Step 5: Commit** — `git commit -m "feat(replay): penghitung panggilan LLM dan batasnya"`

Catatan: `CallLimitReached` bukan `LLMError`, jadi tidak ditangkap `_Agent._call` dan naik sampai driver. Driver menangkapnya (Task 4).

---

### Task 4: Driver satu jendela (mesin bot asli + jam buatan)

Tingkat: sulit · Model: opus (timing, konkurensi, uang)

**Files:**
- Create: `bot/replay/driver.py`
- Test: `tests/test_replay_driver.py`

**Interfaces:**
- Consumes: `Series`, `Window`, `Mask`, `tick_path`, `minute_candles` (Task 1), `ReplayMarketView` (Task 2), `CountingLLM`, `CallLimitReached` (Task 3); dari bot: `init_db`, `make_engine`, `make_session_factory`, `save_settings`, `PaperBroker`, `FeeConfig`, `EntryAgent`, `PositionManager`, `AIRunner`, `T1Baseline`, `Notifier`, `EventHub`, `resolve_counterfactuals`.
- Produces:
  - `@dataclass class WindowResult: name: str; db_path: Path; calls: int; prompt_tokens: int; completion_tokens: int; stopped: str | None; started_ts: int; ended_ts: int`
  - `async run_window(window: Window, series: Series, mask: Mask, llm, settings: dict, db_path: Path, env) -> WindowResult`

**Urutan per candle 5m** `c` dengan `start ≤ c.time < end` (meniru `BotRunner`):
1. Untuk setiap `(ts, p)` di `tick_path(c)`: `market.price = p`; `await ai.on_tick(p, ts)`; `await ai.drain()`; `await t1.on_tick(p, ts)`.
2. Di batas `b = c.time + 300`, dengan `now = b + 5` (jeda loop live) dan `price` = harga close `c`:
   - funding: bila `b ≥ next_settle_ts` dari `market` dan belum diterapkan → `apply_funding(rate, price, now)` di kedua broker (sekali per settle, simpan di `bot_state.funding_settled_ts` seperti `_funding_step`);
   - bila `b % 3600 == 0`: `market.refresh_atr(now)` lalu `await ai.on_hour_close(now, price)`;
   - bila `b % 14400 == 0`: `t1.on_4h_close(market.closed("4h", now, 260), now)`;
   - lalu `await ai.on_5m_close(market.closed("5m", now, 30), now, price)`;
   - `await ai.drain()`.
3. Setelah `end`: `save_settings(s, {"bot_enabled": False})`, lalu lanjut langkah 1–2 sampai tidak ada trade AI/T1 yang `OPEN`/`PENDING`, atau `end + max_hold_hours*3600 + 3600`.
4. `CallLimitReached` di mana pun → hentikan loop, `stopped="max_calls"`, lanjut ke langkah 5.
5. `resolve_counterfactuals(session, fetch_1m, fees, now_akhir)` dengan `fetch_1m(a, b)` = `minute_candles` dari candle 5m di `[a, b]`.
6. Kembalikan `WindowResult` dari angka `CountingLLM`.

Saat membuat database: `init_db(engine, now=window.start + mask.time_shift)` (Series sudah tersamar, jadi semua waktu di driver memakai ruang tersamar), lalu `save_settings(s, settings)`. Pakai `Notifier("", "")`, `EventHub()`, dan `env` dari `get_env()` untuk fee/`liq_buffer_pct`/`mmr_fallback`. `market.mmr = env.mmr_fallback`.

- [ ] **Step 1: Tulis test yang gagal** (pakai `ScriptedLLM` yang mengembalikan JSON berdasarkan isi prompt, dan `Series` sintetis ±3 hari di `tmp_path`):

```python
async def test_entry_then_tp_closes_trade_with_positive_r():
    # ScriptedLLM: Entry -> LONG di harga sekarang, SL -1 ATR, TP +2 ATR; harga sintetis naik
    # -> satu trade AI CLOSED exit_reason "TP", r_multiple > 0; ai_decisions role ENTRY ACCEPTED
async def test_manage_called_on_hour_close_and_near_sl():
    # harga turun ke dekat SL -> ada ai_decisions MANAGE dengan trigger HOUR_CLOSE dan EMERGENCY_NEAR_SL
async def test_daily_brake_blocks_entry_after_losing_streak():
    # tiga SL berturut-turut -> entry berikutnya tidak memanggil LLM (jumlah panggilan ENTRY berhenti)
async def test_ai_never_sees_unclosed_candle():
    # ScriptedLLM menyimpan prompt; untuk setiap prompt di jam H, candle 1h terakhir di konteks dibuka <= H-1
async def test_open_position_runs_past_window_end_without_new_entries():   # Review Focus 2
async def test_max_calls_stops_cleanly_and_marks_result():                 # Review Focus 3
    # max_calls=2 -> WindowResult.stopped == "max_calls", db ada, trade yang terbuka tetap tercatat
async def test_llm_errors_recorded_failed_and_replay_continues():          # Review Focus 4
    # LLM selalu raise LLMError -> ai_decisions status FAILED, run_window selesai tanpa exception
async def test_t1_runs_alongside_and_funding_applied_once_per_settle(): ...
async def test_live_mysql_untouched(monkeypatch):
    # get_env().database_url dipalsukan ke URL yang meledak bila dipakai; run_window tetap jalan (hanya SQLite)
```

- [ ] **Step 2: Jalankan, pastikan gagal** — `.venv/bin/pytest tests/test_replay_driver.py -v`.
- [ ] **Step 3: Implementasi `run_window`** sesuai urutan di atas.
- [ ] **Step 4: Jalankan, pastikan lulus**, lalu jalankan seluruh suite `.venv/bin/pytest -q` (kode bot tidak boleh berubah perilakunya).
- [ ] **Step 5: Commit** — `git commit -m "feat(replay): driver jendela dengan mesin bot asli dan jam buatan"`

---

### Task 5: Metrik dari database replay

Tingkat: sedang · Model: sonnet (review: opus, karena perhitungan R)

**Files:**
- Create: `bot/replay/metrics.py`
- Test: `tests/test_replay_metrics.py`

**Interfaces:**
- Consumes: database replay (`Trade`, `AIDecision`, `Counterfactual`), `Series`, `Mask` (Task 1).
- Produces: `window_metrics(db_path: Path, series: Series, mask: Mask) -> dict` dengan key:
  - `ai`, `t1`: masing-masing `{"trades", "win_rate", "avg_r", "total_r", "max_dd_r", "avg_mfe_r", "avg_mae_r", "exits": {reason: n}}`. Nilai `None` bila 0 trade.
  - `decisions`: `{"ENTRY": {action: n}, "MANAGE": {action: n}}`, `guard_rejects: {reason: n}`
  - `pm`: `{"actual_r", "hold_r", "by_action": {action: {"n", "actual_r", "hold_r"}}}` dari counterfactual yang `resolved`
  - `no_trade_audit`: daftar `{"ts", "up6h_atr", "dn6h_atr", "long", "short"}` (`long`/`short` ∈ `"TP"|"SL"|"NONE"`, simulasi SL 1 ATR dan TP 1.5R di candle 5m)
  - `trades`: daftar trade dengan harga dan waktu **asli** (`price / mask.price_factor`, `ts - mask.time_shift`), `r`, `mfe_r`, `mae_r`, `ai_reason`, keputusan PM untuk trade itu
  - `decision_list`: semua keputusan dengan waktu asli, role, trigger, action, status, guard_reason, reason
- `combine(per_window: list[dict]) -> dict`: total semua jendela (trade digabung, metrik dihitung ulang, bukan dirata-rata).

MFE/MAE dalam R dihitung dari candle 5m antara `filled_ts` dan `closed_ts`, relatif terhadap `fill_price` dan jarak `sl_initial`.

- [ ] **Step 1: Tulis test yang gagal** — database dibuat dengan `init_db` dan baris `Trade`/`AIDecision`/`Counterfactual` buatan:

```python
def test_trade_stats_avg_r_win_rate_drawdown():
    # R: +2, -1, -1, +1.5 -> trades 4, win_rate 0.5, avg_r 0.375, total_r 1.5, max_dd_r 2.0
def test_mfe_mae_in_r_from_5m_candles(): ...
def test_prices_and_times_unmasked_in_trade_list(): ...  # factor 1.1, shift 1 minggu -> harga/ts kembali ke asli
def test_pm_counterfactual_totals_by_action(): ...
def test_no_trade_audit_long_short_outcomes(): ...
def test_zero_trades_gives_none_not_error():           # Review Focus 5
def test_combine_recomputes_from_all_trades(): ...
```

- [ ] **Step 2–4:** jalankan (gagal), implementasi, jalankan (lulus).
- [ ] **Step 5: Commit** — `git commit -m "feat(replay): metrik AI vs T1, MFE/MAE, Position Manager, audit NO_TRADE"`

---

### Task 6: Laporan HTML (run dan compare)

Tingkat: sedang · Model: sonnet

**Files:**
- Create: `bot/replay/report.py`
- Test: `tests/test_replay_report.py`

**Interfaces:**
- Consumes: output `window_metrics` / `combine` (Task 5), `meta.json` (Task 7).
- Produces:
  - `render_run(meta: dict, per_window: dict[str, dict], total: dict) -> str` (HTML mandiri, tanpa file luar)
  - `render_compare(meta_a, total_a, per_a, meta_b, total_b, per_b) -> str`

Isi `render_run` sesuai spec §5.5:
- kepala: label, commit, tanda dirty, model, jendela, setting, panggilan/token, durasi, `stopped`, catatan keterbatasan (waktu berpikir nol, tick tiruan dari 5m, OI kosong, angka bulat tersamar bila mask aktif, counterfactual dari 5m);
- ringkasan per jendela dan total AI vs T1, dengan peringatan bila trade < 30;
- Position Manager, audit NO_TRADE, daftar trade, dan daftar keputusan (filter per aksi/status dengan JS kecil inline).

`render_compare`: selisih metrik per jendela dan total, plus daftar jam ketika aksi Entry berbeda (dicocokkan lewat waktu asli dan role) beserta hasil trade masing-masing. Gaya: latar hitam pekat dan warna dari token yang sama dengan web app (salin nilai variabel CSS dari `bot/web/static`, tanpa neon atau gradien). Semua teks dari AI di-escape (`html.escape`).

- [ ] **Step 1: Tulis test yang gagal**

```python
def test_run_report_contains_headline_numbers_and_limits(): ...  # avg_r, "AI", "T1", "waktu berpikir", label, model
def test_run_report_warns_under_30_trades(): ...
def test_ai_reason_is_html_escaped(): ...   # reason "<script>" muncul sebagai "&lt;script&gt;"
def test_zero_trade_window_renders_dash(): ...  # Review Focus 5
def test_compare_lists_hours_with_different_entry_actions(): ...
```

- [ ] **Step 2–4:** jalankan (gagal), implementasi, jalankan (lulus).
- [ ] **Step 5: Commit** — `git commit -m "feat(replay): laporan HTML run dan compare"`

---

### Task 7: CLI `python -m bot.replay`

Tingkat: sedang · Model: sonnet

**Files:**
- Create: `bot/replay/__main__.py`, `bot/replay/cli.py`
- Test: `tests/test_replay_cli.py`

**Interfaces:**
- Consumes: semua task sebelumnya.
- Produces: `main(argv: list[str] | None = None) -> int` dengan subcommand:
  - `windows`: cetak nama, label, tanggal asli, dan skor.
  - `run --windows a,b --label L [--model M] [--settings f.json] [--no-mask] [--seed N] [--max-calls N] [--yes] [--data-dir data/binance]`: validasi data untuk semua jendela dulu (`DataMissing` → pesan jelas, exit 2, belum ada panggilan LLM); cetak `estimate`; minta konfirmasi; untuk setiap jendela `Mask.random(seed + i, start)` atau `Mask.none()`; `run_window`; tulis `data/replay/<run_id>/meta.json` (`run_id = YYYYMMDD-HHMMSS-<label>`; isi: label, git commit dari `git rev-parse HEAD`, dirty dari `git status --porcelain`, model, settings, mask per jendela, hasil per jendela, durasi) dan `report.html`; cetak path laporan.
  - `compare <run_dir_a> <run_dir_b>`: tulis `data/replay/compare-<a>-vs-<b>.html`.
  - `report <run_dir>`: buat ulang `report.html` dari `meta.json` + database (tanpa LLM).

- [ ] **Step 1: Tulis test yang gagal**

```python
def test_windows_lists_committed_windows(capsys): ...
def test_run_stops_with_clear_message_when_data_missing(tmp_path, capsys):   # Review Focus 1
    # --data-dir kosong -> exit 2, pesan menyebut data/binance, CountingLLM tidak pernah dibuat
def test_run_asks_confirmation_and_aborts_on_no(monkeypatch, tmp_path): ...
def test_run_end_to_end_with_scripted_llm(monkeypatch, tmp_path):
    # data sintetis + ScriptedLLM, --yes -> meta.json dan report.html ada, meta berisi commit, mask, hasil
def test_compare_writes_html(tmp_path): ...
```

- [ ] **Step 2–4:** jalankan (gagal), implementasi, jalankan (lulus), lalu seluruh suite `.venv/bin/pytest -q`.
- [ ] **Step 5: Commit** — `git commit -m "feat(replay): CLI run, compare, report, windows"`

---

### Task 8: Uji coba nyata singkat dan dokumen

Tingkat: gampang · Model: haiku (dijalankan setelah pemilik setuju memakai kuota)

- [ ] **Step 1:** `.venv/bin/python -m bot.replay windows`. Pastikan 4 jendela tampil.
- [ ] **Step 2:** uji coba nyata 1 hari saja untuk cek alur end-to-end dengan LLM sungguhan: `.venv/bin/python -m bot.replay run --windows turun-1 --label smoke --max-calls 30`. Laporan terbentuk, dan ada keputusan ENTRY serta MANAGE di daftar keputusan.
- [ ] **Step 3:** README: bagian "Replay historis" (cara menjalankan, biaya, lokasi hasil). Changelog: satu baris di Fitur. Status spec dan plan di file dan tabel `docs/superpowers/README.md`.
- [ ] **Step 4:** `.venv/bin/pytest -q`, commit, push branch, lalu minta persetujuan merge.

Run patokan penuh (`prompt-v1`, 4 jendela, ±1.500 panggilan) **bukan** bagian plan ini. Run itu dijalankan setelah merge, atas keputusan pemilik soal kuota.

## Urutan dan paralel

Task 1 → 2 → 4 → 5 → 6 → 7 → 8. Task 3 tidak bergantung pada apa pun dan bisa dikerjakan bersamaan dengan Task 1 atau 2. Task 6 hanya butuh bentuk output Task 5, jadi bisa mulai setelah Interfaces Task 5 stabil.

## Hasil dan langkah berikutnya (dicatat 2026-12-17)

Uji NanoGPT 30 panggilan di `turun-1` (seed 1): 4,4 menit, 202.350 token prompt, 6 trade AI rata-rata −0,02R. Panggilan ±1,5 per jam simulasi (Position Manager sering dipanggil), jadi satu jendela 14 hari ±500 panggilan, bukan 386. Petunjuk awal (sampel terlalu kecil): 3 CLOSE_NOW = −2,66R, bila dibiarkan +4,90R.

1. ~~Merge `feat/replay-historis` ke `main`.~~ Selesai 2026-12-17.
2. Run patokan `prompt-v1`: 4 jendela dengan prompt dan setting sekarang (±2.000 panggilan, ±13 juta token). Butuh keputusan pemilik soal kuota. Ulangi minimal 2 kali (seed berbeda), karena jawaban LLM untuk prompt sama berbeda 16–21%.
3. Perbaiki satu hal yang paling mungkin, lalu replay dan `compare` dengan patokan. Kandidat: Position Manager terlalu cepat CLOSE_NOW; Entry Agent terlalu sering NO_TRADE saat tren turun.
4. Hanya perubahan yang menaikkan rata-rata R di replay (lebih dari selisih antar-run patokan) yang dipakai di bot live, lewat branch dan changelog seperti biasa.
