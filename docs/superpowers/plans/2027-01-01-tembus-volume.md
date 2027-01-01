# Tembus volume, ringkasan flow, dan mulai bersama: rencana pengerjaan

Status: Sedang dikerjakan (mulai 2027-01-01; semua task dan review selesai, menunggu izin merge)

> **Untuk pelaksana:** dikerjakan langsung di sesi utama (superpowers:executing-plans), karena semua task sulit berlabel opus dan sesi utama memakai Opus. Review terpisah (opus) di akhir.

**Goal:** AIP masuk sendiri saat rentang 24 jam ditembus dengan volume kuat, menolak tembus bervolume lemah, menerima ringkasan volume, CVD, dan DSS, dan keempat akun bisa mulai periode baru dalam satu tombol.

**Architecture:** Satu fungsi murni `breakout()` dipakai bot live dan backtest. Trade `VOLUME` memakai jalur masuk dan trailing `SPIKE`. Mulai bersama menutup semua posisi dalam satu transaksi, tanpa `await` di tengah.

**Spec:** [2027-01-01-tembus-volume-design.md](../specs/2027-01-01-tembus-volume-design.md)

## Global Constraints

- Ambang volume live 2,5x (MEXC), backtest 3x (Binance); rentang 96 candle 15 menit; volume 4 candle dibanding 672 candle.
- Akun AI tidak menerima `flow`. T1 dan T1-LONG tidak berubah. Tidak ada perubahan struktur database.
- Semua angka jadi konstanta bernama dan terdaftar di `bot/rules.py`.
- Batas tunggu Binance 3 detik; gagal berarti `null`.

## Review Focus

- Candle 15 menit berlubang atau basi: tidak ada sinyal dan tidak ada penolakan skenario (Task 1, 2).
- Lonjakan setelah sinyal volume yang dilewati: balik arah tetap jalan (Task 2).
- Tombol periode ditekan dua kali atau dari halaman lama: hanya satu periode baru (Task 4).
- Penyimpanan gagal di tengah mulai bersama: semua posisi tetap terbuka (Task 4).
- AI sedang menjawab saat periode baru dimulai: jawabannya dibuang (Task 4).

### Task 1: Sinyal dan uji resmi
Tingkat: sulit · Model: opus

**Files:** Create `bot/engine/breakout.py`, `bot/backtest/volume.py`, `tests/test_breakout.py`, `tests/test_backtest_volume.py`. Modify `bot/market/context.py`, `bot/backtest/cli.py`.

**Produces:**
- `context.rel_volume(c15: list[Candle], n: int) -> float | None` (n candle terakhir dibanding 672; `None` bila kurang, berlubang, atau nol)
- `breakout.Breakout(followed_side: str, ts: int, level: float, volume: float, atr: float)`, properti `strong`
- `breakout.breakout(c15, c1h, now) -> Breakout | None`, `breakout.VOLUME_MIN = 2.5`
- CLI `python -m bot.backtest volume`

- [x] Test: tutup di atas high 96 candle sebelumnya memberi LONG dengan volume yang benar; SHORT kebalikannya; di dalam rentang, berlubang, atau basi memberi `None`; ATR tidak memuat jam terakhir.
- [x] Test backtest: satu sinyal buatan membuka satu trade searah, dan trailing menutupnya.
- [x] Implementasi, jalankan uji resmi. **Berhenti bila R per trade IS atau OOS ≤ 0 dengan biaya simulasi.**
- [x] Commit.

### Task 2: Entry `VOLUME` dan penolakan skenario
Tingkat: sulit · Model: opus

**Files:** Modify `bot/engine/runner.py` (`load_spike`, `breakout(now)`), `bot/engine/planner.py`, `bot/guard_text.py`. Test `tests/test_planner.py`, `tests/test_planner_runner.py`.

**Produces:** `planner.VOLUME_CATEGORY = "VOLUME"`, `planner.FOLLOW_CATEGORIES`, kode penolakan `breakout_weak_volume` dengan detail `{"volume", "min_volume"}`.

- [x] Test: volume kuat membuka `VOLUME` tanpa AI; lonjakan di candle yang sama tercatat `SPIKE`; posisi terbuka membuat sinyal dilewati; lonjakan berikutnya tetap membalik posisi; arah yang melawan lonjakan ditolak; jeda 4 jam; skenario tembus bervolume lemah ditolak dan rencana baru diminta; pullback dan data kosong tetap masuk; AI tidak mengelola `VOLUME`.
- [x] Implementasi, test lolos, commit.

### Task 3: Ringkasan `flow` dan prompt
Tingkat: sulit · Model: opus

**Files:** Create `bot/market/flow.py`, `tests/test_flow.py`. Modify `bot/market/indicators.py`, `bot/market/context.py`, `bot/engine/runner.py`, `bot/ai/prompts.py`. Test `tests/test_indicators.py`, `tests/test_context.py`, `tests/test_prompts.py`.

**Produces:** `indicators.dss(candles, period=13, smooth=8) -> list[float]`, `flow.BinanceFlow(http).delta_pct(now) -> dict | None`, `context.flow_summary(c15, c1h, c4h, delta) -> dict`.

- [x] Test: nilai DSS sama dengan skrip pengukuran; delta dari candle tertutup saja, `None` saat gagal, basi, atau berlubang; `flow` hanya ada di konteks AIP; prompt akun AI tidak menyebut `flow`; aturan akurasi ada di keempat prompt.
- [x] Implementasi, test lolos, commit.

### Task 4: Mulai bersama
Tingkat: sulit · Model: opus

**Files:** Modify `bot/settings_store.py`, `bot/daily_brake.py`, `bot/planner_versions.py`, `bot/broker.py`, `bot/exits.py`, `bot/engine/ai_runner.py`, `bot/engine/planner.py`, `bot/engine/runner.py`, `bot/web/api.py`, `bot/web/static/settings.js`, `settings.html`, `labels.js`. Test `tests/test_start_period.py` (baru), `tests/test_web.py`.

**Produces:** `BotRunner.start_period(now) -> dict`, `PaperBroker.finish(session, price, now) -> BrokerEvent | None`, alasan keluar `PERIOD_END`, `POST /api/periods` dengan `{"number": <periode yang tampil>}`.

- [x] Test: keempat akun tertutup di periode lama, saldo awal kembali, versi AIP baru hanya bila ada trade, order PENDING batal, skenario dan re-entry tertunda hilang, gagal di tengah tidak mengubah apa pun, jawaban AI lama dibuang, halaman lama ditolak.
- [x] Implementasi, test lolos, commit.

### Task 5: Tampilan, aturan, dan dokumen
Tingkat: sedang · Model: sonnet (dikerjakan di sesi utama karena kecil)

**Files:** Modify `bot/rules.py`, `bot/performance.py`, `bot/web/status.py`, `bot/web/static/labels.js`, `performance.js`, `audit.html`, `docs/CHANGELOG.md`, `docs/ringkasan-bot.md`, `docs/superpowers/README.md`.

- [x] Baris hasil `VOLUME` terpisah di Performa, label kategori dan alasan keluar, aturan di menu Proses.
- [x] Tampilan Setting dan Performa dicek di 1440, 1280, 800, dan 393 px dengan data contoh.
- [x] Dokumen, semua test, review terpisah (opus), perbaikan, commit, push.
