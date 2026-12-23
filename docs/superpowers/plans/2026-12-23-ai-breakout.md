# Jalur Breakout Entry Agent Implementation Plan

Status: Selesai (2026-12-23, `952e8cd..e02d852`; replay seed 1 tidak lolos, seed 2 dan uji B tidak dijalankan; kode hanya di branch `feat/ai-breakout`, tidak di-merge)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Kode mendeteksi lonjakan besar setiap 15 menit dan memanggil Entry Agent dengan prompt breakout, default mati, diuji lewat replay sebelum dinyalakan.

**Architecture:** Fungsi murni `breakout_signal` di `bot/engine/breakout.py` menerima candle 15m dan 1h. `AIRunner.on_15m_close` memakainya, memanggil `EntryAgent.decide(mode="BREAKOUT")`, lalu lewat `_open` yang sama (Daily Brake, Risk Guard, broker). Live memanggilnya dari loop 15m; replay dari batas 15m dengan candle yang digabung dari 5m.

**Tech Stack:** Python 3.13, SQLAlchemy, pytest (async), JS polos.

**Spec:** `docs/superpowers/specs/2026-12-23-ai-breakout-design.md`

## Global Constraints

- Pemicu: gerak 4 candle 15m > `3.0`× ATR; menembus ekstrem 96 candle sebelumnya; ATR14 1h dari candle yang tutup ≤ now − 3600.
- Jeda `14400` detik setelah AI menjawab, kedua arah, disimpan di `bot_state` kunci `last_breakout_ts`.
- `breakout_enabled` default `False`; `trend_entry_enabled` default `True`. Dengan default ini perilaku dan prompt bot sama persis dengan sekarang.
- `ENTRY_SYSTEM`, `REENTRY_NOTE`, `MANAGE_SYSTEM` tidak berubah.
- Test tidak memanggil LLM asli. Replay tidak menyentuh MySQL live atau Telegram.
- Jalankan test berkas yang disentuh per task; suite penuh sebelum minta merge.

## Review Focus

- Candle 15m bolong atau basi (feed telat) → tidak ada sinyal, bukan sinyal palsu. (Task 1)
- Restart bot di tengah jeda 4 jam → tidak memanggil AI lagi untuk lonjakan yang sama. (Task 2)
- Jam tutup dan 15m tutup bersamaan: entry per jam membuka posisi saat breakout menunggu giliran → breakout batal tanpa panggilan LLM. (Task 2)
- Posisi atau order limit masih aktif → tidak ada panggilan dan jeda tidak terpakai. (Task 2)
- Klines 15m gagal diambil → dicatat di log, loop tetap hidup, posisi tetap dikelola. (Task 3)

---

### Task 1: Sinyal lonjakan

Tingkat: sulit · Model: opus

**Files:** Create `bot/engine/breakout.py`; Test `tests/test_breakout.py`

**Interfaces:**
- Produces: `BREAKOUT = "BREAKOUT"`, `MOVE_ATR = 3.0`, `MOVE_BARS = 4`, `RANGE_BARS = 96`, `N_15M = 100`, `COOLDOWN_S = 14400`; `@dataclass(frozen=True) Breakout(side: str, move_atr: float, level: float, close: float)`; `breakout_signal(c15: list[Candle], c1h: list[Candle], now: int) -> Breakout | None`. Kedua daftar berisi candle tertutup, urut naik.

- [x] **Step 1: Test gagal.** Pakai 100 candle 15m datar di 100.000 (high/low ±50) dan candle 1h ber-range 400 (ATR = 400), lalu ubah candle terakhir:
  - `test_long_spike`: close 101.300 → `side == "LONG"`, `level == 100_050`, `move_atr == pytest.approx((101_300 - 99_950) / 400)`.
  - `test_short_spike`: close 98.700 → `side == "SHORT"`, `level == 99_950`.
  - `test_move_too_small`: close 101.100 (2,875×) → `None`.
  - `test_needs_24h_break`: spike yang sama, tetapi satu candle lama ber-high 101.400 → `None`.
  - `test_atr_excludes_last_hour`: candle 1h terakhir ber-range 4.000 dan tutup tepat di `now` → sinyal tetap ada.
  - `test_stale_or_gap`: `now` 900 detik lebih lambat dari tutup candle terakhir, atau satu candle di tengah hilang → `None`.
  - `test_not_enough_data`: 99 candle 15m, atau 1h kurang untuk ATR14 → `None`.
- [x] **Step 2:** `.venv/bin/pytest tests/test_breakout.py -q` → FAIL (modul tidak ada).
- [x] **Step 3:** Implementasi dengan `atr_simple(c1h_terpotong, 14)`. Pakai tepat 100 candle terakhir; bolong = `c15[-1].time - c15[-100].time != 99 * 900`; basi = `now - (c15[-1].time + 900)` di luar `0..899`.
- [x] **Step 4:** Test yang sama → PASS.
- [x] **Step 5:** Commit `feat(breakout): sinyal lonjakan 15m`.

### Task 2: Setting, prompt, dan AIRunner

Tingkat: sulit · Model: opus

**Files:** Modify `bot/settings_store.py`, `bot/daily_brake.py`, `bot/ai/prompts.py`, `bot/ai/agents.py`, `bot/engine/ai_runner.py`, `bot/guard_text.py`, komentar kategori di `bot/models.py`; Test `tests/test_settings_store.py`, `tests/test_daily_brake.py`, `tests/test_prompts.py`, `tests/test_ai_runner.py`, `tests/test_guard_text.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: `BotSettings.breakout_enabled: bool = False`, `BotSettings.trend_entry_enabled: bool = True`; `build_breakout_prompt(context: dict, status: dict, breakout: dict) -> tuple[str, str]`; `EntryAgent.decide(..., breakout: dict | None = None)`; `AIRunner.on_15m_close(c15: list[Candle], c1h: list[Candle], now: int, price: float) -> None`.

- [x] **Step 1: Test gagal, setting dan brake.** Default kedua setting seperti di atas; nilai non-boolean → `ValueError`. `brakes_block(..., "BREAKOUT")` dalam 120 menit setelah SL → `"sl_cooldown"`; `"REENTRY"` tetap lolos.
- [x] **Step 2: Test gagal, prompt.** `test_breakout_prompt`: system diawali `"Kamu adalah Entry Agent"`, memuat `"Mode BREAKOUT"`, tidak memuat `"Tren 4h searah"`; user memuat `"Mode: BREAKOUT"`, baris `"Lonjakan: "` berisi JSON `breakout`, dan tidak memuat `trend_filter`. `test_entry_prompt_unchanged`: hash SHA-256 `ENTRY_SYSTEM`, `REENTRY_NOTE`, dan `MANAGE_SYSTEM` sama dengan nilai yang dihitung dari `main`.
- [x] **Step 3: Test gagal, runner** (`breakout_enabled` nyala kecuali disebut; `market.trend = FLAT`):
  - `test_breakout_opens_trade_despite_flat_trend`: jawaban LONG → trade `category == "BREAKOUT"`, panggilan `mode == trigger == "BREAKOUT"`, `breakout` berisi `side`, `move_atr`, `level`, dan `candles_15m` (16 baris).
  - `test_breakout_disabled_by_default`, `test_breakout_no_signal`: 0 panggilan.
  - `test_breakout_opposite_side_rejected`: SHORT saat lonjakan LONG → `("REJECTED", "breakout_mismatch")`, tidak ada trade.
  - `test_breakout_cooldown`: NO_TRADE, lalu sinyal di +900 → tetap 1 panggilan; di +14400 → 2. Runner baru dengan `session_factory` sama di +900 → 0 panggilan.
  - `test_breakout_failed_answer_retries`: jawaban `None`, lalu +900 → 2 panggilan.
  - `test_breakout_skipped_with_active_trade`: posisi OPEN → 0 panggilan dan `last_breakout_ts` kosong.
  - `test_breakout_waits_for_hourly_entry`: entry per jam ditahan `gate`, lalu membuka posisi → breakout tidak memanggil AI.
  - `test_breakout_respects_brake`: 3 rugi beruntun → 0 panggilan.
  - `test_trend_entry_disabled`: `trend_entry_enabled` mati → `on_hour_close` tanpa posisi dan REENTRY: 0 panggilan, tanpa baris `record_skip`; posisi OPEN tetap memanggil Position Manager.
- [x] **Step 4:** `.venv/bin/pytest tests/test_settings_store.py tests/test_daily_brake.py tests/test_prompts.py tests/test_ai_runner.py tests/test_guard_text.py -q` → yang baru FAIL.
- [x] **Step 5: Implementasi.**
  - Urutan `on_15m_close`: setting → sinyal → ambil `_busy` → posisi aktif → jeda → brake → konteks → AI. Posisi dan jeda dicek setelah kunci didapat. `_try_entry` dipecah seperlunya agar bagian setelah jawaban AI dipakai bersama; jangan menyalin `_open`.
  - `last_breakout_ts` ditulis hanya bila jawaban bukan `None`.
  - `_RULES` dan `_COMMON` dipakai ulang di prompt breakout. Isi tugasnya: lonjakan baru menembus rentang 24 jam; putuskan ikut atau tidak; tren 4h/1d yang belum searah bukan alasan menolak; jawab NO_TRADE bila gerak sudah terlalu jauh dari level yang ditembus, candle terakhir menunjukkan penolakan (sumbu panjang), atau SL wajar tidak muat; hanya searah lonjakan; SL sekitar 2× ATR di luar struktur; TP sekitar 3R; entry boleh di harga sekarang atau limit pullback. Format JSON sama dengan `ENTRY_SYSTEM`.
  - Teks guard: `"breakout_mismatch": "arah entry berlawanan dengan arah lonjakan"`.
- [x] **Step 6:** Test yang sama → PASS.
- [x] **Step 7:** Commit `feat(breakout): Entry Agent mode BREAKOUT`.

### Task 3: Loop live 15 menit

Tingkat: sulit · Model: opus

**Files:** Modify `bot/engine/runner.py`; Test `tests/test_runner.py`

**Interfaces:** Consumes `AIRunner.on_15m_close`, `N_15M`, `N_ATR`.

- [x] **Step 1: Test gagal.** `test_quarter_step_calls_ai`: `_quarter_step(now)` mengambil `Min15` dan `Min60`, meneruskan hanya candle tertutup. `test_quarter_step_disabled`: setting mati → tidak ada panggilan klines. `test_quarter_step_feed_error`: klines melempar error → `_every` mencatat log dan putaran berikutnya tetap jalan.
- [x] **Step 2:** `.venv/bin/pytest tests/test_runner.py -q` → FAIL.
- [x] **Step 3:** Tambah `("15m", 900, self._quarter_step, 8)` ke `specs`. Jeda 8 detik supaya entry per jam (5 detik) lebih dulu mengambil giliran. AI dipanggil lewat `_spawn`, seperti `_five_min_step`.
- [x] **Step 4:** Test yang sama → PASS.
- [x] **Step 5:** Commit `feat(breakout): loop 15 menit di bot live`.

### Task 4: Replay breakout dan pembanding tanpa AI

Tingkat: sulit · Model: opus

**Files:** Modify `bot/replay/market.py`, `bot/replay/driver.py`, `bot/replay/windows.py`, `bot/replay/cli.py`, `bot/replay/metrics.py`, `bot/replay/report.py`; Create `bot/replay/breakout_ref.py`; Test berkas `tests/test_replay_*.py` terkait dan `tests/test_breakout_ref.py`

**Interfaces:**
- Produces: `ReplayMarketView.closed("15m", now, n)`; `monthly_windows() -> list[Window]` bernama `b2024-01`..`b2025-10`, `regime == "BULANAN"`; `run --window-set standar|bulanan` (default `standar`); `ai_categories: dict[str, dict]` di `window_metrics` dan `combine` (isi sama dengan `_stats`); `reference(series: Series, start: int, end: int, cost_pct: float) -> list[dict]` berkunci `ts`, `side`, `r`; perintah `python -m bot.replay breakout-ref`.

- [x] **Step 1: Test gagal.**
  - 15m: gabungan tiga candle 5m (open pertama, high maks, low min, close terakhir, volume dijumlah); grup yang belum lengkap pada `now` tidak ikut.
  - Driver: series dengan lonjakan dan `breakout_enabled` → tepat 1 prompt `Mode: BREAKOUT`; dengan setting default → 0, dan urutan prompt sama dengan sebelum perubahan.
  - Jendela: 22 buah, semua mulai tanggal 1 00:00 UTC; `load_windows()` tetap 4.
  - CLI: `--resume` pada run bulanan menemukan jendelanya; `--window-set` bersama `--resume` ditolak seperti opsi lain di `RESUME_CONFLICTS`.
  - Metrik: trade FIRST dan BREAKOUT terpisah di `ai_categories`, dan laporan menampilkan keduanya.
  - Pembanding: TP kena → `3 - biaya`; SL kena → `-1 - biaya`; keduanya dalam satu candle → SL; 24 jam lewat → keluar di close.
- [x] **Step 2:** `.venv/bin/pytest tests/test_replay_market.py tests/test_replay_driver.py tests/test_replay_cli.py tests/test_replay_metrics.py tests/test_replay_report.py tests/test_breakout_ref.py -q` → yang baru FAIL.
- [x] **Step 3: Implementasi.** Di `_boundary`: setelah `on_hour_close`, bila `b % 900 == 0` panggil `on_15m_close`. `breakout_ref` memakai `breakout_signal` yang sama dengan bot: masuk di open candle 5m berikutnya, SL 2× ATR pemicu, TP 3R, maks 24 jam, jeda 4 jam, satu posisi, biaya bolak-balik `cost_pct`. Perintahnya mencetak hasil 22 jendela untuk biaya 0,08% dan 0,20%.
- [x] **Step 4:** Test yang sama → PASS. `python -m bot.replay breakout-ref` → ±105 trade dan ±+0,08R pada 0,08%. Selisih besar dari spec §7 dicari sebabnya dulu sebelum replay.
- [x] **Step 5:** Commit `feat(replay): jalur breakout, jendela bulanan, dan pembanding tanpa AI`.

### Task 5: Tampilan

Tingkat: gampang · Model: haiku

**Files:** Modify `bot/performance.py:166`, `bot/web/static/performance.js`, `bot/web/static/audit.html`, `bot/web/static/settings.js`; Test `tests/test_performance.py`, `tests/test_web.py`

- [x] **Step 1: Test gagal.** `stats` punya kunci `AI_BREAKOUT`; `POST /api/settings {"breakout_enabled": true}` tersimpan dan terbaca kembali.
- [x] **Step 2:** Implementasi. Performa: baris `BREAKOUT · masuk saat harga meledak`. Audit: opsi BREAKOUT di filter kategori dan peran. Setting: centang `Entry breakout · AI juga dipanggil saat harga melonjak > 3× ATR`, mengikuti pola `bot_enabled` (render dan `readSettings`).
- [x] **Step 3:** `.venv/bin/pytest tests/test_performance.py tests/test_web.py tests/test_ui_style.py -q` → PASS, lalu cek ketiga halaman di browser dengan data demo.
- [x] **Step 4:** Commit `feat(web): kategori BREAKOUT dan setting breakout_enabled`.

### Task 6: Replay dan keputusan

Tingkat: sulit · Model: opus (sesi utama)

- [x] **Step 1:** Suite penuh PASS, semua ter-commit, dan pohon kerja bersih (`--resume` butuh commit yang sama).
- [x] **Step 2:** Beri tahu pemilik perkiraan panggilan, token, dan waktu, lalu tunggu oke. Replay dan bot live memakai kuota NanoGPT yang sama.
- [x] **Step 3:** Uji A seed 1: `run --label breakout-a-s1 --window-set bulanan --settings <json>` dengan `{"breakout_enabled": true, "trend_entry_enabled": false}`. Terputus → `--resume`.
- [x] **Step 4:** Bandingkan dengan `breakout-ref` dan spec §8. Gagal → berhenti dan laporkan. Lolos → A seed 2, lalu B (4 jendela standar, 2 seed, `{"breakout_enabled": true}`).
- [x] **Step 5:** Tulis hasil di spec §10. Perbarui status, `docs/superpowers/README.md`, changelog, dan `docs/ringkasan-bot.md` (§2, §6, §7). Commit, push, minta persetujuan merge. Menyalakan `breakout_enabled` di live adalah keputusan pemilik.

## Urutan

1 → 2 → 3 dan 4 → 5 → 6. Task 1–4 berlabel opus dan saling bergantung, jadi dikerjakan di sesi utama; Task 5 oleh subagent haiku.
