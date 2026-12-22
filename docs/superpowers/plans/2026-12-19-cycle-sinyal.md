# Sinyal Swing Long/Short Cycle Implementation Plan

Status: Selesai (2026-12-19, `0777637..204fc0c`) Dihapus dari kode 2026-12-22 (`d957b60`): fitur pindah ke aplikasi BTC Trade and Investment.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Menampilkan sinyal swing long/short dari DCL (kotak posisi), zona waspada, dan alert Telegram yang bisa dimatikan, di halaman Cycle.

**Architecture:**
- Modul baru `bot/cycle/signals.py` mengulang deteksi DCL hari demi hari tanpa melihat masa depan, lalu menghasilkan sinyal, zona waspada, dan ringkasan. `_dcl_points` di `detect.py` memakai replay yang sama, supaya aturan ada di satu tempat.
- `cycle_state` menambahkan hasilnya ke `/api/cycle/state`.
- `bot/cycle/alerts.py` mengubah kejadian baru menjadi pesan Telegram. `CycleService` mengirimnya setelah sinkron candle harian, memakai saklar `cycle_alert_telegram`.
- `cycle.js` menggambar kotak dan zona di overlay.

**Tech Stack:** Python 3 (dataclass, pytest asyncio_mode=auto), FastAPI, SQLAlchemy (`BotState` lewat `get_state`/`set_state`), httpx `Notifier`, Lightweight Charts v4 + overlay DOM.

**Spec:** [docs/superpowers/specs/2026-12-19-cycle-sinyal-design.md](../specs/2026-12-19-cycle-sinyal-design.md)

## Global Constraints

- Hanya info: tidak ada perubahan di runner, broker, Risk Guard, atau prompt AI. Sinyal tidak pernah membuka posisi.
- Hanya candle harian yang sudah tutup yang dipakai untuk sinyal dan alert. Candle live tidak pernah dipakai.
- Long: entry = close hari konfirmasi DCL; stop = low DCL (kena jika low harian ≤ stop); keluar = close hari ke-40 sejak low DCL (`DCL_MIN_DAYS`) atau stop.
- Short: entry = close pertama < low DCL aktif dengan `hari >= 40`; stop = low DCL × 1.05 (kena jika high ≥ stop); keluar = close hari konfirmasi DCL berikutnya atau stop.
- Jika stop dan keluar terjadi di candle yang sama, stop yang dihitung (konservatif).
- R dihitung tanpa fee di data, fee 0.1% hanya di ringkasan (`FEE_PCT = 0.1`), sama dengan uji di spec.
- Zona waspada: dari hari ke-40 sejak low DCL aktif sampai DCL berikutnya terkonfirmasi; plus mulai tanggal awal jendela WCL.
- Setting `cycle_alert_telegram: bool = False`.
- Kunci alert disimpan dengan `set_state(s, "cycle_alerts_sent", [...])`. Saat pertama kali atau saat saklar mati, kejadian ditandai terkirim tanpa dikirim.
- CSS tanpa `gradient`, `box-shadow`, `11px` (`tests/test_ui_style.py`). Warna JS hanya lewat `PALETTE`/token, bukan hex atau rgba di JS.
- Teks UI dan Telegram dalam Bahasa Indonesia.

## Review Focus

1. **DCL pindah di tengah posisi long:** close < low DCL sebelum hari ke-40 berarti low harian sudah ≤ stop, jadi long tercatat kena stop di hari itu (atau lebih awal), bukan hilang. Test: `test_long_stopped_when_dcl_moves`.
2. **Sinyal yang masih berjalan:** `open: True`, `exit_ts` None, R dihitung dari close terakhir. Alert "keluar" tidak boleh terkirim untuk sinyal yang masih berjalan. Test: `test_open_long_signal` dan `test_alert_exit_only_when_closed`.
3. **Restart bot dan saklar baru dinyalakan:** kejadian lama tidak dikirim ulang. Test: `test_alerts_first_run_marks_without_sending` dan `test_alerts_off_marks_without_sending`.
4. **Paritas dengan uji spec:** data nyata harus memberi 102 long (PF ±2.10) dan 17 short (PF ±2.10). Ini dicek di langkah verifikasi Task 1, bukan unit test.
5. **Field setting baru tidak merusak status AI atau API:** `test_web.py`, `test_status.py`, dan `test_settings_store.py` harus tetap hijau. Field bool baru juga butuh validasi boolean. Test: `test_cycle_alert_setting_bool`.

---

### Task 1: Replay DCL dan sinyal swing

Tingkat: sulit · Model: opus

**Files:**
- Create: `bot/cycle/signals.py`
- Modify: `bot/cycle/detect.py` (`_dcl_points` memakai `replay_dcl`; `cycle_state` menambah `signals`, `zones`, `signal_stats`)
- Test: `tests/test_cycle_signals.py`

**Interfaces:**
- Produces:
  - `replay_dcl(daily: list[Candle]) -> Replay`, dengan `@dataclass Replay`:
    - `pts: list[tuple[int, int | None]]`: hasil akhir, sama dengan `_dcl_points` lama;
    - `confirms: list[tuple[int, int]]`: setiap konfirmasi (low idx, confirm idx), termasuk yang kemudian pindah;
    - `active: list[tuple[int, int] | None]`: DCL terkonfirmasi yang aktif di hari i, diketahui di hari i.
  - `swing_signals(daily, rep: Replay) -> list[dict]`. Setiap dict berisi `side` ("long"|"short"), `dcl_ts`, `entry_ts`, `entry`, `sl`, `exit_ts` (None jika berjalan), `exit`, `best` (harga terbaik selama posisi), `r`, `reason` ("hari ke-40"|"stop"|"DCL berikutnya"|"berjalan"), dan `open` (bool).
  - `warning_zones(daily, rep: Replay, wcl_window: dict | None) -> list[dict]`, berisi `{start, end, kind}` dengan kind "hari ke-40" atau "jendela WCL"; `end` None jika masih berlangsung.
  - `signal_stats(signals) -> dict`, berisi `{"long": {"n","win_pct","avg_r","pf"}, "short": {...}}`, hanya sinyal tutup, fee `FEE_PCT` dikurangkan dalam R.
  - Kunci baru `cycle_state`: `signals`, `zones`, `signal_stats`.

- [ ] **Step 1: Tulis test yang gagal** di `tests/test_cycle_signals.py`, memakai helper `series`, `EVEN`, `TROUGHS`, `day`, `_poke` dari `tests/test_cycle_detect.py`:
  - `test_replay_matches_dcl_points`: `replay_dcl(d).pts` sama dengan hasil `detect_dcl` (low dan konfirmasi), untuk `series(EVEN, TROUGHS)` dan 10 `_random_walk(seed)`.
  - `test_long_entry_stop_exit_day_40`: di `series(EVEN, TROUGHS)`, long pertama setelah DCL hari 60 punya `entry == close[confirm]`, `sl == 94.8`, `reason == "hari ke-40"`, `day(exit_ts) == 100`, `r == (close[100]-entry)/(entry-sl)`.
  - `test_long_stopped_when_dcl_moves`: `_poke(..., 75, low=93.0, close=93.5)` menghasilkan long dari DCL hari 60 dengan `reason == "stop"`, `r == -1`, dan `day(exit_ts) <= 75`. Ada juga long baru dari DCL hari 75.
  - `test_short_on_failure_exits_at_next_confirm`: `_poke(..., 105, low=93.0, close=93.5)` menghasilkan short dengan `day(entry_ts) == 105`, `sl == round(94.8*1.05, 8)`, `reason` "DCL berikutnya" atau "stop", dan exit di hari konfirmasi DCL berikutnya jika tidak kena stop.
  - `test_open_long_signal`: `series(EVEN, TROUGHS, tail=10)` dipotong 5 hari setelah konfirmasi DCL terakhir menghasilkan long terakhir dengan `open is True`, `exit_ts is None`, dan `r` dari close terakhir.
  - `test_zone_from_day_40_until_next_confirm`: zona "hari ke-40" pertama punya `day(start) == 40` dan `end == confirm_ts` DCL hari 60.
  - `test_stats_pf_and_win`: data buatan 3 sinyal tutup (+2R, −1R, −1R) menghasilkan `n == 3`, `win_pct == 33`, dan `pf` sesuai rumus setelah fee.
- [ ] **Step 2:** `.venv/bin/pytest tests/test_cycle_signals.py -q`. Expected: FAIL (`ModuleNotFoundError: bot.cycle.signals`).
- [ ] **Step 3: Implementasi.**
  - Pindahkan loop `_dcl_points` ke `replay_dcl`. Catat `confirms` saat `pts.append`, dan `active[i] = pts[-1]` jika sudah terkonfirmasi di ≤ i.
  - `_dcl_points` menjadi `return replay_dcl(daily).pts`.
  - Long dibuat dari `confirms`, short dari kejadian pertama `active[i]` dengan `i - m >= 40` dan `close[i] < low[m]` (sekali per DCL). Keluar short di konfirmasi pertama dalam `confirms` dengan confirm idx > i.
  - Simulasi per candle mulai i+1. Stop dicek lebih dulu.
- [ ] **Step 4:** `.venv/bin/pytest tests/test_cycle_signals.py tests/test_cycle_detect.py tests/test_cycle_api.py -q`. Expected: semua PASS.
- [ ] **Step 5: Verifikasi paritas di data nyata** (DB uji `cycle-check.db` di scratchpad): skrip singkat yang memanggil `swing_signals` dan `signal_stats`. Expected: long n=101 tutup + ≤1 berjalan (102 total), PF 2.0–2.2; short n=17, PF 2.0–2.2. Jika beda, cari penyebabnya sebelum lanjut.
- [ ] **Step 6: Commit** `feat(cycle): replay DCL tanpa lookahead, sinyal swing long/short dan zona waspada`.

### Task 2: Saklar setting `cycle_alert_telegram`

Tingkat: gampang · Model: haiku

**Files:**
- Modify: `bot/settings_store.py`, `bot/web/static/settings.js`
- Test: `tests/test_settings_store.py`

**Interfaces:**
- Produces: `BotSettings.cycle_alert_telegram: bool = False`, divalidasi seperti `bot_enabled` (bukan bool menghasilkan `ValueError("cycle_alert_telegram: harus boolean")`).

- [ ] **Step 1:** test `test_cycle_alert_setting_bool`: default False; simpan True terbaca True; `"yes"` menghasilkan `ValueError` cocok `cycle_alert_telegram`.
- [ ] **Step 2:** pytest file itu. Expected: FAIL.
- [ ] **Step 3:**
  - Tambah field, dan di `_validate` cek boolean untuk `bot_enabled` dan `cycle_alert_telegram` (satu set `_BOOL_FIELDS`).
  - Di `settings.js` tambah checkbox `s-cycle_alert_telegram` di bawah "Bot aktif", dengan label "Alert Telegram halaman Cycle · sinyal long/short, keluar posisi, zona waspada". Ikut `readSettings`.
- [ ] **Step 4:** `.venv/bin/pytest tests/test_settings_store.py tests/test_web.py tests/test_status.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(settings): saklar alert Telegram Cycle`.

### Task 3: Alert Telegram dari CycleService

Tingkat: sedang · Model: sonnet

**Files:**
- Create: `bot/cycle/alerts.py`
- Modify: `bot/cycle/service.py`, `bot/__main__.py`
- Test: `tests/test_cycle_alerts.py`

**Interfaces:**
- Consumes: `cycle_state(...)["signals"|"zones"]` dari Task 1, `BotSettings.cycle_alert_telegram` dari Task 2, `Notifier.send`.
- Produces:
  - `alert_events(state: dict) -> list[tuple[str, str]]` mengembalikan (kunci, teks):
    - `long:<entry_ts>` dan `short:<entry_ts>` untuk sinyal baru;
    - `exit:<side>:<entry_ts>` hanya untuk sinyal tutup;
    - `zone:<kind>:<start>` untuk zona yang start-nya ≤ candle harian terakhir.
  - `CycleService(sf, client, every=300, notifier=None)` dan `async def check_alerts(self, now: int) -> int` (jumlah terkirim).

- [ ] **Step 1: Tulis test yang gagal:**
  - `test_alert_texts`: teks long memuat entry, stop, jarak stop %, dan "info, bukan saran investasi".
  - `test_alert_exit_only_when_closed`: sinyal `open` tidak menghasilkan kunci `exit:`.
  - `test_alerts_first_run_marks_without_sending`: state tersimpan kosong, maka 0 terkirim dan semua kunci tersimpan.
  - `test_alerts_off_marks_without_sending`: saklar False membuat kunci baru tersimpan, 0 terkirim.
  - `test_alerts_send_new_once`: saklar True dan satu kunci baru menghasilkan 1 kirim; panggilan kedua 0.
  - Memakai `FakeNotifier` (mencatat `send`) dan sqlite `session_factory` seperti di `tests/test_cycle_store.py`.
- [ ] **Step 2:** pytest file itu. Expected: FAIL.
- [ ] **Step 3: Implementasi.**
  - `check_alerts`: ambil `state(now)`; muat `get_state(s, "cycle_alerts_sent")`.
    - Jika None (pertama kali), simpan semua kunci dan return 0.
    - Jika saklar mati, simpan kunci baru tanpa kirim.
    - Jika saklar nyala, kirim kunci baru berurutan, lalu simpan.
  - Kunci yang disimpan dibatasi 500 terakhir.
  - Panggil `check_alerts` di `_loop` setelah `sync_once` hanya bila candle 1d terakhir berubah. Error ditangkap dan di-log, tidak pernah menghentikan loop.
  - `__main__.py` meneruskan `notifier`.
- [ ] **Step 4:** `.venv/bin/pytest tests/test_cycle_alerts.py tests/test_cycle_api.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(cycle): alert Telegram sinyal dan zona waspada`.

### Task 4: Kotak sinyal, zona waspada, dan kartu di halaman Cycle

Tingkat: sedang · Model: sonnet

**Files:**
- Modify: `bot/web/static/cycle.js`, `bot/web/static/cycle.html`, `bot/web/static/app.css`

**Interfaces:**
- Consumes: `state.signals`, `state.zones`, `state.signal_stats` dari Task 1.

- [ ] **Step 1: Layer baru** di `LAYER_DEFAULT`: `sig: true`, `zone: true`. Tombol "Sinyal long/short" dan "Zona waspada" di `#layers`.
- [ ] **Step 2: `drawSignals(host, st, w)` di `drawOverlay`.** Untuk tiap sinyal yang terlihat:
  - kotak dari `xOf(entry_ts)` sampai `xOf(exit_ts ?? last+step)`;
  - bagian merah antara `entry` dan `sl`, bagian hijau antara `entry` dan `best` (y lewat `series.priceToCoordinate`);
  - garis entry; label `LONG +2.4R` / `SHORT −1R` / `LONG berjalan +0.8R`.
  - Hover atau fokus menampilkan tooltip: entry, stop, jarak stop %, keluar (tanggal + alasan), hasil R dan %, dan likuidasi 2x/3x/5x (`entry × (1 ∓ 1/L)`) dengan tanda "lebih dekat dari stop" bila berlaku, plus catatan "maintenance margin diabaikan".
  - Posisi y bergantung pada skala harga, yang ikut berubah saat range digeser (autoscale). Jadi pemicu `scheduleOverlay` yang sudah ada (render, perubahan range, resize) sudah cukup. Tidak perlu pemicu baru.
- [ ] **Step 3: `drawZones`:** arsir kuning tipis penuh tinggi dengan label "zona waspada · <kind>"; zona berlangsung sampai candle terakhir.
- [ ] **Step 4: Kartu:** baris "Sinyal" berisi sinyal berjalan (sisi, entry, stop, R sekarang) atau "tidak ada sinyal berjalan", plus ringkasan `long: n, win %, PF · short: n, win %, PF (fee 0.1%, info saja)`.
- [ ] **Step 5: Cek di browser** (`preview_start btc-ai-bot-cycle-check`):
  - Tampilan D dan W: kotak, zona, dan tooltip terlihat.
  - Tombol on/off berjalan.
  - Console tanpa error.
  - `.venv/bin/pytest tests/test_ui_style.py -q` PASS.
- [ ] **Step 6: Commit** `feat(cycle): kotak sinyal long/short, zona waspada, ringkasan`.

### Task 5: Dokumen dan status

Tingkat: gampang · Model: haiku (dikerjakan di sesi utama karena kecil)

- [ ] Satu baris Fitur di `docs/CHANGELOG.md` (Deploy: belum).
- [ ] Status spec dan plan menjadi Selesai dengan rentang commit; baris README diperbarui.
- [ ] `.venv/bin/pytest -q`. Expected: semua PASS.
- [ ] Commit `docs: changelog dan status sinyal Cycle`, push branch, minta persetujuan merge.

---

**Urutan:**
- Task 1 harus pertama.
- Task 2 tidak bergantung pada Task 1 dan boleh jalan bersamaan (file berbeda).
- Task 3 butuh Task 1 dan Task 2.
- Task 4 butuh Task 1 saja, dan boleh bersamaan dengan Task 3 (file berbeda).
