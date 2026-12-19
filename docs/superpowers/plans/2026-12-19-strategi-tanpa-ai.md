# Strategi tanpa AI (R1, R1-NY) dan backtest 2020–2025 — plan

Status: Selesai (2026-12-19)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Simulator backtest cepat tanpa AI untuk R1, R1-NY, dan T1 di data Binance 2020–2025, dengan pencarian parameter IS, uji OOS, laporan HTML, dan cek paritas R1 lewat replay driver.

**Architecture:** Paket baru `bot/backtest/`. Data dimuat sekali. Indikator dihitung sekali untuk seluruh rentang, dan setiap nilai di indeks k hanya memakai candle ≤ k. Loop berjalan per candle 5m dan menelusuri 30 tick `tick_path` hanya saat ada posisi atau arm T1. `SimBroker` meniru rumus `PaperBroker.on_tick` (slippage, fee taker/maker, funding) tanpa database. Aturan entry dan pengelolaan memakai ulang `risk_guard`, `position_sizer`, `daily_brake.brakes_block`, `trailing.trail_sl`, dan `t1_arm`.

**Tech Stack:** Python 3.11, pytest, `zoneinfo` (America/New_York), `multiprocessing` untuk sweep. Tidak ada dependency baru.

**Spec:** [`docs/superpowers/specs/2026-12-19-strategi-tanpa-ai-design.md`](../specs/2026-12-19-strategi-tanpa-ai-design.md)

## Global Constraints

- Tidak ada LLM, MySQL, Telegram, atau port web. Kode bot live (`bot/engine/`, `bot/broker.py`, `bot/risk_guard.py`, `bot/ai/`, `bot/replay/driver.py`) tidak diubah perilakunya.
- Biaya: `FeeConfig(taker_pct=0.02, maker_pct=0.0, slippage_pct=0.02)` dari default `bot/config.py`. Funding dari `BTCUSDT_funding.json.gz`. `mmr = 0.004`, `liq_buffer_pct = 0.2`.
- Setting: `BotSettings()` default (risk 1%, min_rr 1.5, 5 entry per hari, streak 3, rugi harian 5%, cooldown SL 120 menit, leverage maks 20). Ekuitas awal 1.000.
- IS = `2020-01-01T00:00Z` ≤ t < `2024-01-01T00:00Z`. OOS = `2024-01-01T00:00Z` sampai candle 5m terakhir. Sweep tidak pernah membaca OOS.
- Sinyal hanya dari candle yang sudah tutup.
- Tes yang butuh `data/binance/` memakai `pytest.skip(SKIP_HINT)` bila data tidak ada.
- Hasil disimpan di `data/backtest/` (tambahkan ke `.gitignore`).
- Teks laporan dan CLI dalam Bahasa Indonesia.

## Koreksi kecil ke spec (dibuat bersama plan ini)

- **`lock_r` dihapus dari grid.** Risk Guard (`check_tighten_sl`) menolak kunci ≤ 0.5R (`BEP_MIN_R`), jadi nilai 0.3 melanggar guardrail. Kunci untung memakai batas bawah `routine_tighten_sl_range`: fill ± 0.51R, dan minimal 0.31×ATR dari harga. Grid R1 menjadi 3×3×4×2 = 72 kombinasi. R1-NY memakai `release_tp` dari R1, jadi 3×3×4×3 = 108.
- **Cek paritas replay hanya untuk R1 dan T1.** AIRunner memanggil Entry Agent hanya saat candle 1h tutup, jadi pengecekan 15m R1-NY tidak bisa dipasang tanpa mengubah mesin replay. Itu dilarang oleh spec §10. R1-NY memakai aturan yang sama dengan R1, kecuali jadwal, sehingga paritas R1 juga memvalidasi aturannya.

## Review Focus

1. **Pergantian jam musim panas/dingin AS:** sesi NY 08:00–12:00 harus jatuh di 12:00–16:00 UTC saat musim panas dan di 13:00–17:00 UTC saat musim dingin, termasuk di minggu pergantiannya (contoh: 2024-03-08 vs 2024-03-11). Tes ada di Task 3.
2. **Lubang data:** candle 5m yang hilang tidak boleh membuat indikator bergeser atau mencari indeks yang salah. Lookup memakai `bisect` berdasarkan waktu, bukan posisi array. Tes ada di Task 1.
3. **SL dan TP di candle yang sama dengan entry:** entry di open candle berikutnya, lalu tick candle itu langsung dicek. Tes ada di Task 2.
4. **Bocor ke masa depan:** EMA/ATR di waktu t tidak boleh berubah bila data setelah t dihapus. Tes ada di Task 1.
5. **Sweep menyentuh OOS:** `sweep` harus menolak rentang yang melewati `IS_END`. Tes ada di Task 6.

---

### Task 1: Data dan indikator sekali hitung

**Tingkat: sedang · Model: sonnet**

**Files:**
- Create: `bot/backtest/__init__.py`, `bot/backtest/data.py`
- Modify: `.gitignore` (tambah `data/backtest/`)
- Test: `tests/test_backtest_data.py`

**Interfaces:**
- Consumes: `bot.replay.data._read_json`, `_CANDLE_FILES`, `_FUNDING_FILE`, `DataMissing`, `SKIP_HINT`; `bot.market.indicators.ema`, `atr_simple`.
- Produces:
  - `IS_START, IS_END, DATA_DIR` (konstanta waktu unix dan path)
  - `@dataclass Bars: time: list[int]; open/high/low/close/volume: list[float]; period: int` dengan method `candle(i) -> Candle` dan `last_closed(ts: int) -> int`. `last_closed` adalah indeks candle terakhir dengan `time + period <= ts`, atau -1.
  - `@dataclass Data: c5m, c15m, c1h, c4h, c1d: Bars; funding: list[tuple[int, float]]; ind: Indicators`
  - `@dataclass Indicators: ema20_1h, ema50_1h, atr14_1h, ema20_4h, ema50_4h: list[float | None]` (sejajar dengan bar masing-masing)
  - `load_data(data_dir: Path = DATA_DIR) -> Data` (semua data, 15m dari `BTC_USDT_Min15.json.gz`)

- [ ] **Step 1: Tulis tes yang gagal**

```python
def test_last_closed_uses_time_not_position():  # Review Focus 2
    b = Bars.from_rows([{"time": 0, ...}, {"time": 600, ...}], period=300)  # candle 300 hilang
    assert b.last_closed(599) == 0 and b.last_closed(900) == 1 and b.last_closed(299) == -1

def test_indicators_have_no_lookahead():  # Review Focus 4, data asli
    d = load_data(); k = d.c1h.last_closed(ts(2022, 6, 1))
    cut = ema(d.c1h.close[:k + 1], 20)[-1]
    assert d.ind.ema20_1h[k] == pytest.approx(cut)

def test_load_data_covers_2020_2025():
    d = load_data()
    assert d.c5m.time[0] <= IS_START and d.c5m.time[-1] >= ts(2025, 12, 1)
```

- [ ] **Step 2:** `.venv/bin/pytest tests/test_backtest_data.py -v` → FAIL (modul belum ada)
- [ ] **Step 3:** Implementasi. List paralel (bukan list `Candle`) supaya 622 ribu baris tetap ringan. `from_rows` mengurutkan berdasarkan waktu.
- [ ] **Step 4:** Tes → PASS
- [ ] **Step 5:** Commit `feat(backtest): muat data dan indikator sekali hitung`

---

### Task 2: SimBroker dan Daily Brake di memori

**Tingkat: sulit · Model: opus**

**Files:**
- Create: `bot/backtest/sim.py`
- Test: `tests/test_backtest_sim.py`

**Interfaces:**
- Consumes: `FeeConfig`, `SizedOrder`, `daily_brake.DayState`, `brakes_block`, `timeutil.wib_day_start`, `replay.data.tick_path`.
- Produces:
  - `@dataclass SimTrade`: `strategy, side, fill_price, sl_initial, sl_current, tp, qty, risk_usdt, liq_price, filled_ts, deadline_ts, trail_active=False, trail_best=None, lock_done=False, fees=0.0, funding=0.0, closed_ts=None, exit_price=None, exit_reason=None, r=None`
  - `class SimBroker(fees: FeeConfig, equity: float)`:
    - `open_market(order: SizedOrder, ref_price: float, now: int, max_hold_hours: int, strategy: str) -> SimTrade`
    - `on_tick(price: float, now: int) -> SimTrade | None` (mengembalikan trade yang baru ditutup)
    - `set_sl(new_sl: float)`, `release_tp(new_sl: float, price: float)`, `apply_funding(rate: float, price: float)`
    - `unrealized_r(price: float) -> float`
    - `active: SimTrade | None`, `closed: list[SimTrade]`, `equity: float`
  - `day_state(broker: SimBroker, now: int) -> DayState` (hitung dari `closed` dan entry hari WIB ini, sama seperti `load_day_state` tanpa reset manual)

Rumus harus sama persis dengan `PaperBroker`:
- fill market = ref × (1 ± slippage) dengan fee taker;
- urutan keluar: likuidasi, SL (keluar di `price` tick dengan slippage, fee taker, alasan `TRAIL` bila trailing aktif), TP (di harga `tp`, fee maker), TIME (`now >= deadline`, keluar di harga tick dengan slippage);
- R = (pnl kotor − fee − funding) / risk_usdt;
- funding = arah × rate × qty × harga.

- [ ] **Step 1: Tulis tes yang gagal.** Bandingkan langsung dengan `PaperBroker` asli di SQLite memori (pola fixture seperti `tests/test_broker.py`): urutan tick yang sama harus menghasilkan `r`, `fees`, dan `exit_reason` yang sama (`pytest.approx(rel=1e-9)`) untuk 4 skenario: SL, TP, TIME, dan release_tp lalu TRAIL. Tambahkan:

```python
def test_entry_candle_can_hit_sl_immediately():  # Review Focus 3
    # open_market di c.open, lalu tick_path(c) dengan low di bawah SL -> exit_reason == "SL", closed_ts == tick itu
def test_day_state_counts_wib_day():
    # 2 trade rugi tutup 16:59 UTC dan 17:01 UTC (batas hari WIB) -> losing_streak hari baru = 1
```

- [ ] **Step 2:** Tes → FAIL
- [ ] **Step 3:** Implementasi
- [ ] **Step 4:** `.venv/bin/pytest tests/test_backtest_sim.py tests/test_broker.py -v` → PASS
- [ ] **Step 5:** Commit `feat(backtest): SimBroker setara PaperBroker tanpa database`

---

### Task 3: Aturan R1 dan R1-NY

**Tingkat: sulit · Model: opus**

**Files:**
- Create: `bot/backtest/rules.py`
- Test: `tests/test_backtest_rules.py`

**Interfaces:**
- Consumes: `Data`, `Bars` (Task 1); `risk_guard.EntryProposal`, `check_entry`, `check_tighten_sl`, `check_release_tp`, `release_lock_sl`, `BEP_MIN_R`, `TIGHTEN_MIN_ATR`; `trailing.trail_sl`; `market.context.SESSIONS`.
- Produces:
  - `@dataclass(frozen=True) Params: n_days_1d=3, sl_buffer_atr=0.2, tp_r=2.0, release_tp=True, swing_k=3, ny_window=(8, 12), max_hold_hours=24, ny_only=False, check_step=3600`
  - `R1_DEFAULT = Params()`; `R1NY_DEFAULT = Params(max_hold_hours=5, ny_only=True, check_step=900)`
  - `trend_4h(d: Data, now: int, price: float) -> str | None` ("LONG"/"SHORT"/None)
  - `trend_1d(d: Data, now: int, n: int) -> str | None`
  - `find_level(d: Data, now: int, side: str, price: float, atr: float, swing_k: int) -> float | None`
  - `build_proposal(d, now, price, p: Params) -> EntryProposal | None` (SL dengan buffer dan aturan angka bulat 1.000, TP = tp_r × jarak, jarak harus 0.5–3×ATR)
  - `in_ny_window(now: int, window: tuple[int, int]) -> bool` (jam `America/New_York`)
  - `manage(t: SimTrade, price: float, atr: float, p: Params) -> tuple[str, float] | None`. Hasilnya `("LOCK", new_sl)`, `("RELEASE", new_sl)`, `("TRAIL", new_sl)`, atau None. Urutan cek: RELEASE (≥ +1.5R, `release_tp` on, belum trailing) → LOCK (≥ +1.0R, belum `lock_done`, kunci fill ± 0.51R lalu dijepit ≥ 0.31×ATR dari harga, harus lolos `check_tighten_sl(emergency=False)`) → TRAIL (trailing aktif). R diukur dari `price` = close candle pemeriksaan, dihitung dari `fill_price`.

Ketentuan `find_level` (LONG, SHORT dicerminkan): kandidat adalah
- low hari UTC sebelumnya;
- low sesi Asia/London hari ini, dari candle 1h yang sudah tutup, dengan jam `SESSIONS`;
- swing low 1h dari 48 candle 1h terakhir yang sudah tutup, yaitu low lebih rendah dari `swing_k` candle di kiri dan kanannya;
- `ema20_1h`, `ema50_1h`.

Ambil yang berada di bawah harga dengan jarak 0.5–3×ATR dan **paling dekat** dengan harga. `trend_1d`: dari `n` candle 1D tutup terakhir vs `n` sebelumnya, `max(high)` dan `min(low)` sama-sama lebih tinggi → LONG, sama-sama lebih rendah → SHORT.

- [ ] **Step 1: Tulis tes yang gagal**

```python
def test_ny_window_follows_dst():  # Review Focus 1
    assert in_ny_window(utc(2024, 3, 8, 13, 30), (8, 12)) and not in_ny_window(utc(2024, 3, 8, 12, 30), (8, 12))
    assert in_ny_window(utc(2024, 3, 11, 12, 30), (8, 12)) and not in_ny_window(utc(2024, 3, 11, 16, 30), (8, 12))
def test_trend_4h_long_short_none(): ...      # data buatan: close>ema20>ema50 -> LONG; campur -> None
def test_trend_1d_needs_both_high_and_low(): ...
def test_find_level_picks_nearest_in_band(): ...  # level 0.4 ATR diabaikan, 0.8 dan 1.5 ATR -> 0.8
def test_sl_moves_below_round_number(): ...  # level 43050, buffer 0.2*ATR(200)=40 -> SL di bawah 43000: 42960
def test_proposal_rejected_outside_atr_band(): ...
def test_manage_lock_then_release_then_trail(): ...  # +1.0R -> LOCK ≥ fill+0.51R; +1.5R -> RELEASE ≥ fill+1R; lalu TRAIL tidak pernah melebar
def test_manage_lock_respects_guard_min_distance(): ...  # harga terlalu dekat -> None
```

- [ ] **Step 2:** Tes → FAIL
- [ ] **Step 3:** Implementasi
- [ ] **Step 4:** Tes → PASS
- [ ] **Step 5:** Commit `feat(backtest): aturan R1 dan R1-NY sebagai kode`

---

### Task 4: Engine loop dan T1

**Tingkat: sulit · Model: opus**

**Files:**
- Create: `bot/backtest/engine.py`
- Test: `tests/test_backtest_engine.py`

**Interfaces:**
- Consumes: Task 1–3; `t1_baseline.t1_arm`, `T1_PARAMS`; `position_sizer.size_order`.
- Produces:
  - `@dataclass RunResult: strategy: str; params: dict; start: int; end: int; trades: list[SimTrade]; rejections: dict[str, int]; signals: int`
  - `run(d: Data, strategy: Literal["R1", "R1-NY", "T1"], p: Params | None, start: int, end: int) -> RunResult`

Urutan per candle 5m `c` (mulai `c.time`), meniru driver replay:
1. **Tick:** bila ada posisi (atau arm T1), telusuri `tick_path(c)`, panggil `broker.on_tick`, dan untuk T1 isi arm saat harga ≥ hi atau ≤ lo (fill market di harga tick, `size_order` dengan SL ∓ arm.risk dan TP 5R, maks 168 jam, tanpa Daily Brake).
2. **Batas `b = c.time + 300`:**
   - funding settle terakhir ≤ b dibayar sekali, hanya bila `filled_ts <= settle`;
   - bila `b % check_step == 0` dan ada posisi → `manage` di harga `c.close` dengan ATR 1h tutup terakhir;
   - bila flat, `b % check_step == 0`, `brakes_block` lolos, dan (R1-NY) `in_ny_window(b)` dan belum entry di sesi itu → `build_proposal` → `check_entry(price=c.close)` → bila ok `open_market(ref_price=open candle 5m berikutnya)`. Penolakan dihitung per `reason`;
   - T1: bila `b % 14400 == 0` dan flat → `t1_arm` dari candle 4h tutup.
3. Posisi yang masih terbuka di `end` ditutup di close terakhir dengan alasan `END`.

Lompati penelusuran tick saat flat tanpa arm (cek candle 5m utuh saja), supaya satu run 6 tahun < 60 detik.

- [ ] **Step 1: Tulis tes yang gagal**

```python
def test_t1_signals_match_legacy():  # data asli, keras
    # tanggal arm T1 di run() 2020-2025 == sinyal dari tests/reference/legacy_btc_breakout.run_breakout
def test_t1_result_near_expected():  # petunjuk, spec §5.4
    r = run(load_data(), "T1", None, IS_START, END); s = summarize(r.trades)  # summarize dari Task 5
    assert abs(s["trades_per_month"] - 4.6) / 4.6 <= 0.10 and abs(s["pf"] - 1.24) <= 0.15
def test_r1_entries_only_on_hour_and_ny_inside_window(): ...  # semua filled_ts R1 % 3600 == 300; R1-NY di jendela NY
def test_brake_blocks_after_three_losses(): ...  # data buatan
def test_run_under_60s(): ...  # tanda @pytest.mark.slow
```

`test_t1_result_near_expected` boleh ditandai `xfail(strict=False)` bila selisihnya sudah dijelaskan di laporan (spec §5.4: petunjuk, bukan penghenti).

- [ ] **Step 2:** Tes → FAIL
- [ ] **Step 3:** Implementasi
- [ ] **Step 4:** Tes → PASS
- [ ] **Step 5:** Commit `feat(backtest): engine loop R1, R1-NY, T1`

---

### Task 5: Metrik dan kriteria lolos

**Tingkat: sedang · Model: sonnet**

**Files:**
- Create: `bot/backtest/metrics.py`
- Test: `tests/test_backtest_metrics.py`

**Interfaces:**
- Consumes: `SimTrade`.
- Produces:
  - `summarize(trades: list[SimTrade]) -> dict` dengan key: `n, win_rate, pf, avg_r, total_r, max_dd_r, avg_hold_h, trades_per_week, trades_per_month, cost_r` (rata-rata (fee + funding)/risk), `by_year: {tahun: total_r}`
  - `passes(is_: dict, oos: dict, t1_oos: dict) -> tuple[bool, list[str]]` (daftar kriteria gagal, dalam Bahasa Indonesia)

Kriteria (spec §6):
- `pf > 1.2` di IS dan OOS;
- `oos.n >= 100`;
- `oos.max_dd_r <= 15`;
- `oos.avg_r > t1_oos.avg_r`;
- total R positif di ≥ 4 dari 6 tahun kalender (IS dan OOS digabung).

PF tanpa trade rugi = `inf`. max DD dihitung dari kurva R kumulatif berurutan `closed_ts`.

- [ ] **Step 1:** Tes dengan trade buatan: PF, DD (kurva +1, −2, +1, −3 → DD 4), by_year, setiap kriteria gagal satu per satu.
- [ ] **Step 2:** FAIL → **Step 3:** implementasi → **Step 4:** PASS
- [ ] **Step 5:** Commit `feat(backtest): metrik dan kriteria lolos`

---

### Task 6: Sweep IS dan pemilihan tetangga

**Tingkat: sedang · Model: sonnet**

**Files:**
- Create: `bot/backtest/sweep.py`
- Test: `tests/test_backtest_sweep.py`

**Interfaces:**
- Consumes: `run`, `Params`, `summarize`.
- Produces:
  - `GRID_R1 = {"n_days_1d": [2, 3, 5], "sl_buffer_atr": [0.1, 0.2, 0.3], "tp_r": [1.5, 2.0, 2.5, 3.0], "release_tp": [True, False]}`
  - `GRID_R1NY = {"n_days_1d": [2, 3, 5], "sl_buffer_atr": [0.1, 0.2, 0.3], "tp_r": [1.5, 2.0, 2.5, 3.0], "ny_window": [(8, 11), (8, 12), (9, 13)]}`. `release_tp` diambil dari pilihan R1.
  - `sweep(d, strategy, grid, base: Params, start=IS_START, end=IS_END, workers: int | None = None) -> list[dict]`. Setiap baris berisi params + `summarize`. Bila `end > IS_END`, raise `ValueError("sweep hanya boleh di data IS")` (Review Focus 5).
  - `pick(rows: list[dict], grid: dict, min_trades: int = 200) -> dict`. Skor = median PF dari kombinasi itu dan tetangganya (berbeda satu indeks di satu parameter). Kombinasi dengan `n < 200` tidak dipilih.

Proses paralel memakai `multiprocessing.Pool`. Data dimuat sekali per worker lewat `initializer`.

- [ ] **Step 1:** Tes:
  - `pick` di grid buatan memilih dataran, bukan puncak sempit (PF puncak 3.0 dikelilingi 0.8 vs dataran 1.4);
  - kombinasi dengan n < 200 tidak dipilih;
  - `sweep(end=IS_END + 1)` raise.
- [ ] **Step 2:** FAIL → **Step 3:** implementasi → **Step 4:** PASS
- [ ] **Step 5:** Commit `feat(backtest): sweep IS dan pemilihan parameter stabil`

---

### Task 7: CLI dan laporan HTML

**Tingkat: sedang · Model: sonnet**

**Files:**
- Create: `bot/backtest/__main__.py`, `bot/backtest/cli.py`, `bot/backtest/report.py`
- Test: `tests/test_backtest_cli.py`

**Interfaces:**
- Consumes: semua di atas. Gaya HTML boleh memakai ulang `bot/replay/report.py`.
- Produces, dengan perintah:
  - `python -m bot.backtest run --strategy R1|R1-NY|T1 [--params f.json] [--from YYYY-MM-DD --to YYYY-MM-DD]` → `data/backtest/<YYYYmmdd-HHMMSS>-<strategi>/` berisi `trades.csv`, `summary.json` (params, IS, OOS, rejections), `report.html`
  - `python -m bot.backtest sweep --strategy R1|R1-NY [--workers N]` → `sweep.csv` + `picked.json`
  - `python -m bot.backtest report <folder...>` → `compare-<waktu>.html`, berisi:
    - tabel IS/OOS per strategi (semua key `summarize`);
    - R per tahun;
    - kurva R kumulatif (SVG inline, tanpa library luar);
    - jam entry R1-NY dalam WIB;
    - penolakan per alasan;
    - status kriteria `passes` per strategi;
    - catatan selisih T1 vs `T1_EXPECTED`.

- [ ] **Step 1:** Tes:
  - `run` di rentang 2 minggu data asli menghasilkan 3 file;
  - `report` dari dua folder menghasilkan HTML yang memuat "R1" dan "T1";
  - `--from` setelah `--to` → keluar dengan pesan jelas.
- [ ] **Step 2:** FAIL → **Step 3:** implementasi → **Step 4:** PASS
- [ ] **Step 5:** Commit `feat(backtest): CLI dan laporan HTML`

---

### Task 8: Cek paritas R1 lewat replay driver

**Tingkat: sulit · Model: opus**

**Files:**
- Create: `bot/backtest/rule_llm.py`, `bot/backtest/parity.py`
- Modify: `bot/backtest/cli.py` (perintah `parity`)
- Test: `tests/test_backtest_parity.py`

**Interfaces:**
- Consumes:
  - replay driver tanpa perubahan: `bot.replay.driver` (cara memanggil satu jendela sama seperti `bot/replay/cli.py`) dengan `Mask.none()`;
  - `build_proposal`, `manage` (Task 3).
- Produces:
  - `class RuleLLM(p: Params)` dengan `async chat(model, system, user) -> (str, int, int)`, mengikuti bentuk yang diharapkan `EntryAgent._call` (cek `bot/replay/llm.py` / `bot/ai/llm.py`). Cara kerjanya membaca JSON `Konteks pasar` / `Posisi` / `Pemicu` dari `user`:
    - **Entry:** menerapkan aturan R1 dari isi konteks (EMA 4h, `candles_1d`, `levels`, swing dari `candles_1h`, `atr14_1h`) → JSON `{"action", "entry"(=price), "stop_loss", "take_profit", "reason"}`;
    - **Manage:** `HOUR_CLOSE` → `RELEASE_TP` / `TIGHTEN_SL` (dalam `routine_tighten_sl_range`) / `HOLD`. Pemicu darurat → `HOLD`.
  - `parity(windows: list[Window], p: Params) -> dict`: per jendela dan gabungan, berisi trade dan R dari replay vs `run()` di rentang yang sama. Lolos bila selisih trade ≤ 20% atau ≤ 2, dan selisih R total ≤ 1.0R.
  - CLI: `python -m bot.backtest parity --params picked.json`

Perbedaan yang diketahui dan boleh ada: EMA dari jendela candle terbatas di konteks live vs seluruh riwayat di simulator. Dicatat di keluaran.

- [ ] **Step 1:** Tes:
  - `RuleLLM` pada prompt buatan (`build_entry_prompt` dengan konteks buatan) menghasilkan LONG dengan SL/TP sama seperti `build_proposal` di data yang sama;
  - pemicu darurat → HOLD;
  - tes paritas 1 jendela pada data asli, ditandai `slow`.
- [ ] **Step 2:** FAIL → **Step 3:** implementasi → **Step 4:** PASS
- [ ] **Step 5:** Commit `feat(backtest): cek paritas R1 lewat replay driver`

---

### Task 9: Jalankan backtest dan tulis hasilnya

**Tingkat: sulit · Model: opus**

**Files:**
- Modify: `docs/superpowers/specs/2026-12-19-strategi-tanpa-ai-design.md` (bagian akhir "Hasil"), `docs/superpowers/README.md`, `docs/CHANGELOG.md`, status plan ini

- [ ] **Step 1:** `.venv/bin/python -m bot.backtest sweep --strategy R1` → `picked.json` R1
- [ ] **Step 2:** `.venv/bin/python -m bot.backtest sweep --strategy R1-NY` (`release_tp` dari R1)
- [ ] **Step 3:** `run` ketiga strategi (IS + OOS sekali) → `report` gabungan
- [ ] **Step 4:** Bila R1 lolos: `parity --params <picked R1>`
- [ ] **Step 5:** Tulis bagian "Hasil" di spec:
  - angka IS/OOS;
  - lolos/tidak per kriteria;
  - selisih T1 vs `T1_EXPECTED`;
  - paritas;
  - rekomendasi (pasang sebagai akun paper ketiga, atau tidak).

  Tidak ada yang lolos juga hasil sah.
- [ ] **Step 6:** `.venv/bin/pytest -q` → semua PASS
- [ ] **Step 7:** Changelog (Fitur, Deploy: belum, karena bot tidak berubah), status spec dan plan → Selesai dengan tanggal dan rentang commit, tabel README. Commit `docs: hasil backtest strategi tanpa AI`

## Urutan dan paralel

- Task 1 → 2 → 3 → 4 berurutan.
- Task 5 boleh jalan bersamaan dengan Task 2–3 (hanya butuh `SimTrade`, tidak menyentuh file yang sama).
- Task 6 dan 7 setelah 4 dan 5.
- Task 8 setelah 3 dan 7.
- Task 9 terakhir.
- Task `opus` dikerjakan langsung di sesi utama (Opus), dengan review terpisah `opus`. Task `sonnet` lewat subagent sonnet dengan review sonnet.
