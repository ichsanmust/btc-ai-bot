# Akun Lonjakan Implementation Plan

Status: Selesai 2027-01-02 (`119a125`..`b628ef2`), menunggu persetujuan merge

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Dikerjakan langsung di sesi utama (opus), review terpisah oleh opus di akhir.

**Goal:** Entry ikut lonjakan dan tembus volume kuat pindah ke akun paper sendiri (`SPK`, "Lonjakan"), supaya AI Perencana (`AIP`) tetap bisa membuat dan memasuki skenario.

**Architecture:** `FollowRunner(AIRunner)` di `bot/engine/follow.py` memakai tick, kabar, Daily Brake, dan tutup manual dari `AIRunner`, tanpa agen AI. `BotRunner._planner_step` memuat candle sekali, menjalankan `SPK` dulu, lalu `AIP`. Batas risiko gabungan dihitung dari database (trade terbuka akun pasangannya), jadi tidak ada keadaan di memori yang hilang saat restart.

**Tech Stack:** Python 3.13, SQLAlchemy, FastAPI, JS biasa, pytest.

**Spec:** `docs/superpowers/specs/2027-01-02-akun-lonjakan-design.md`

## Global Constraints

- Akun `SPK`, nama tampil "Lonjakan", kategori `SPIKE` dan `VOLUME`. Angka strategi tidak berubah: SL 2x ATR, trailing `SPIKE_TRAIL_R` 2.0, 72 jam, terlambat 180 detik, jeda 4 jam per arah. Kunci `planner_spikes` dan `planner_volumes` tetap dipakai.
- Setting baru: `spike_enabled` (mati), `spike_risk_pct` (1; 0,1–5), `spike_max_entries` (4; 1–20), `spike_max_losing_streak` (3; 1–10), `combined_risk_pct` (1,5; 0,1–10).
- Risiko tersisa di bawah 0,1% ditolak dengan kode `combined_risk`. Tidak ada `await` antara cek batas, tutup AIP, dan buka SPK.
- Prompt AI, akun AI, T1, dan T1-LONG tidak berubah. Struktur database tidak berubah.
- Semua aturan baru terdaftar di `bot/rules.py`.

## Review Focus

1. Restart tepat setelah `SPK` masuk tetapi sebelum `AIP` memeriksa candle yang sama: skenario searah tidak boleh ikut masuk (Task 3).
2. Lonjakan datang saat batas gabungan penuh justru karena posisi AIP yang akan ditutup: `SPK` harus boleh masuk, karena risikonya ikut hilang (Task 2).
3. Posisi `SPIKE` lama di AIP masih terbuka saat deploy: tetap digeser dan `SPK` tidak menggandakannya (Task 2).
4. Kegagalan satu akun (pemulihan, tick, langkah 15 menit) tidak menahan akun lain (Task 4).
5. Setting lama di database tanpa `combined_risk_pct`, dengan risiko AIP di atas 1,5%: bot tetap jalan, dan pemilik bisa menyimpan Setting lain (Task 1).

---

### Task 1: Setting, akun, versi, dan hitungan risiko gabungan

Tingkat: sulit · Model: opus

**Files:** `bot/settings_store.py`, `bot/db.py`, `bot/daily_brake.py`, `bot/planner_versions.py`, `bot/risk_guard.py`, `bot/guard_text.py`, `database/update/` · Test: `tests/test_settings_store.py`, `tests/test_planner_versions.py`, `tests/test_combined_risk.py`

**Interfaces:**
- `BotSettings` mendapat 5 field di atas. `save_settings` menolak `combined_risk_pct` di bawah `planner_risk_pct` atau `spike_risk_pct`, hanya bila salah satu dari ketiganya ikut diubah.
- `daily_brake.AI_ACCOUNTS = ("AI", "AIP", "SPK")`
- `planner_versions.starts/current/results/start_new_version(session, ..., account="AIP")`, `warn_key(account)`, `review_key(account)`.
- `risk_guard.open_risk_pct(t: Trade | None, balance: float) -> float`
- `risk_guard.entry_risk_pct(own: float, other: float, limit: float) -> float | None` (None = ditolak, `RISK_MIN_PCT = 0.1`)

- [x] Test: rentang dan bawaan; silang-cek Setting; `open_risk_pct` untuk LONG/SHORT, SL di harga masuk atau lebih baik = 0, sebagian ditutup, ditambah; `entry_risk_pct(1, 0, 1.5) == 1`, `(1, 1, 1.5) == 0.5`, `(1, 1.4, 1.5) == 0.1`, `(1, 1.41, 1.5) is None`; versi dua akun terpisah; akun `SPK` dibuat `seed_defaults`.
- [x] Jalankan (gagal), kerjakan, jalankan (lolos), commit.

### Task 2: `FollowRunner`

Tingkat: sulit · Model: opus

**Files:** `bot/engine/follow.py` (baru), `bot/engine/planner.py`, `bot/broker.py` · Test: `tests/test_spike_entry.py`, `tests/test_volume_entry.py` dipindah ke akun baru dengan angka yang sama

**Interfaces:**
- `FollowRunner(session_factory, broker, notifier, hub, market, env, trace=None, planner=None)`, `account="SPK"`, `async on_15m_close(now, price)`, `async on_5m_trail(now)`, `missed_15m(now) -> bool`.
- `follow.trail_follow(broker, now) -> bool` dipakai juga oleh `PlannerRunner.on_5m_trail` untuk posisi lama.
- `AIRunner._limited(s, settings) -> (BotSettings, dict | None)`: risiko setelah batas gabungan, atau detail penolakan.
- `PaperBroker.open(..., note: dict | None = None)`: disimpan di detail kejadian `FILLED`.

- [x] Test: semua perilaku lama; posisi AIP berlawanan ditutup hanya bila `SPK` boleh masuk; `VOLUME` tidak menutup AIP; AIP searah tidak menahan `SPK`; posisi lama AIP; ukuran dikurangi dan disebut; `combined_risk`; Setting terpisah.
- [x] Jalankan (gagal), kerjakan, jalankan (lolos), commit.

### Task 3: `PlannerRunner` tanpa entry lonjakan dan tanpa berhenti total

Tingkat: sulit · Model: opus

**Files:** `bot/engine/planner.py` · Test: `tests/test_planner.py`, `tests/test_two_accounts.py` (baru)

**Interfaces:** `WARN_TOTAL_R = -10.0`; kode penolakan skenario `spike_same_candle`. "SPK baru masuk di candle ini" dibaca dari database (`created_ts >= batas 15 menit`), bukan dari memori.

- [x] Test: rencana dan entry saat `SPK` terbuka; candle yang sama; entry tetap boleh di bawah −10R dengan satu peringatan per versi per akun; ukuran AIP 0,5% lalu kembali 1%.
- [x] Jalankan (gagal), kerjakan, jalankan (lolos), commit.

### Task 4: `BotRunner`: urutan, pemulihan, mulai bersama

Tingkat: sulit · Model: opus

**Files:** `bot/engine/runner.py`, `bot/__main__.py` · Test: `tests/test_planner_runner.py`, `tests/test_period*.py`

**Interfaces:** `BotRunner(..., follow=None, follow_broker=None)`; `ai_engines()` berisi `"SPK"`; `start_period()["versions"]: dict[str, int]` menggantikan `version`.

- [x] Test: AIP mati dan `SPK` nyala, dan sebaliknya; restart dengan dua posisi; pemulihan satu akun gagal; susulan 15 menit; mulai bersama lima akun.
- [x] Jalankan (gagal), kerjakan, jalankan (lolos), commit.

### Task 5: Hasil, rapor keputusan, aturan, dan notifikasi

Tingkat: sedang · Model: sonnet (dikerjakan di sesi utama karena berbagi file dengan Task 1–4)

**Files:** `bot/performance.py`, `bot/decision_report.py`, `bot/rules.py`, `bot/notifier.py`, `bot/process_log.py`

**Interfaces:** `performance_summary(...)["spike"]`: versi, total R, serta `SPIKE` dan `VOLUME` (jumlah, rata-rata R fee API).

- [x] Test: gerak yang ditangkap `SPK` = `CAUGHT`; kartu AIP hanya skenario; aturan terdaftar; nama "Lonjakan".
- [x] Jalankan (gagal), kerjakan, jalankan (lolos), commit.

### Task 6: Web

Tingkat: sedang · Model: sonnet (sesi utama)

**Files:** `bot/web/api.py`, `status.py`, `process.py`, `bot/web/static/*`

- [x] Test API dan JS: posisi, saldo, rem, tutup manual, reset, versi `SPK`, kartu Setting, filter Audit dan Proses.
- [x] Screenshot 1440, 1280, 393x852, 852x393, 800x1280, 1280x800 dengan data contoh.
- [x] Commit.

### Task 7: Dokumen, semua test, dan review opus

Tingkat: sedang · Model: opus untuk review

- [x] `docs/CHANGELOG.md`, `docs/ringkasan-bot.md`, status spec dan plan di `docs/superpowers/README.md`.
- [x] `.venv/bin/pytest` lolos semua; temuan review diperbaiki; minta persetujuan merge.
