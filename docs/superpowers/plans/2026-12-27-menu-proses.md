# Menu Proses Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

Status: Sedang dikerjakan (2026-12-27; task 1-6 selesai di branch `feat/menu-proses`, review akhir selesai, menunggu persetujuan merge)

**Goal:** Halaman `/process` yang menunjukkan apa yang sedang dikerjakan bot, semua aturan beserta cara mengubahnya, dan catatan otomatis saat aturan berubah.

**Architecture:** `ProcessLog` di memori mencatat tahap, pekerjaan berkala, dan kejadian dari `AIRunner` dan `BotRunner`, lalu menyiarkannya lewat `EventHub`. `bot/rules.py` adalah daftar aturan yang nilainya dibaca dari konstanta dan Setting. `GET /api/process` menggabungkan keduanya; animasi sepenuhnya di browser.

**Tech Stack:** Python, FastAPI, SQLAlchemy, JS modules tanpa build, Three.js 0.170.0 (file di repo).

**Spec:** [2026-12-27-menu-proses-design.md](../specs/2026-12-27-menu-proses-design.md)

## Global Constraints

- Branch `feat/menu-proses`. Test: `.venv/bin/pytest`. Teks tampilan dan dokumen Bahasa Indonesia.
- Logika trading, prompt, isi `ai_decisions`, dan jumlah panggilan AI tidak berubah. Test lama tidak diubah hasilnya.
- Pencatatan tidak pernah melempar error ke jalur trading.
- Tidak ada tabel, kolom, atau migrasi baru. Kunci baru di `bot_state`: `rules_snapshot`, `rules_log` (maks 100).
- Token, chat ID, API key, dan alamat server tidak boleh muncul di `/api/process`, kejadian, atau `rules_log`.
- Halaman hanya membaca. Warna JS hanya dari `PALETTE`; tanpa gradient, shadow, glow, HURUF BESAR, titik tengah, dan teks di bawah 12px.
- Animasi: maks 30 gambar per detik, pixel ratio maks 1,5, berhenti saat tab atau canvas tidak terlihat, mati pada mode kurangi gerakan.
- Tombol 32-36px dengan area sentuh 44px. Tidak ada halaman yang melebar ke samping.

## Review Focus

1. Pencatatan rusak saat AI membuka order: order tetap terbuka (Task 1).
2. Halaman dibuka tepat setelah restart: tahap diambil dari keputusan terakhir di database, bukan kosong atau error (Task 3).
3. Setting disimpan dengan nilai sama tetapi tipe berbeda (`3` dan `3.0`): tidak tercatat sebagai perubahan (Task 2).
4. Jam perangkat berbeda dari server: hitung mundur dan orbit memakai jam server (Task 4).
5. Laptop bangun dari tidur atau WebSocket tersambung lagi: data diambil ulang dan kejadian lama tidak dianimasikan sekaligus (Task 4).

## Urutan dan pengerjaan

Task 1, 2, 3 berurutan. Task 4 setelah 3, Task 5 setelah 4, Task 6 terakhir. Task `opus` dikerjakan sesi utama dan direview subagent `opus`; Task 2-5 oleh subagent `sonnet` dan direview `sonnet`; Task 6 `haiku`, diff diperiksa sesi utama.

---

### Task 1: Pencatat proses di mesin bot

Tingkat: sulit · Model: opus

**Files:**
- Create: `bot/process_log.py`, `tests/test_process_log.py`
- Modify: `bot/engine/ai_runner.py`, `bot/engine/runner.py`, `bot/engine/trigger_watcher.py`, `bot/engine/t1_baseline.py`, `bot/trailing.py`, `bot/__main__.py`
- Test: `tests/test_ai_runner.py`, `tests/test_runner.py`

**Interfaces — Produces:**
- `STAGES = (("data","Data pasar"),("brake","Daily Brake"),("trend","Filter tren"),("entry","Entry Agent"),("guard","Risk Guard"),("manage","Position Manager"))`
- `class ProcessLog(hub=None)`, semua method menangkap error sendiri dan menulis log:
  - `begin(kind: str, trigger: str, now: int)`; `kind` = `"entry"` atau `"manage"`; semua tahap kembali ke `"wait"`
  - `stage(id: str, state: str, text: str, now: int)`; `state` = `run|pass|stop|skip`
  - `end(now: int)`; tahap yang masih `wait` menjadi `skip`
  - `job(name: str, now: int, ok: bool)`
  - `event(kind: str, text: str, now: int)`; `kind` = `job|ai|rule|order|setting`; deque 50 terakhir
  - `snapshot() -> {"run": {"kind","trigger","started_ts","ended_ts","stages": {id: {"state","text","ts"}}} | None, "jobs": {name: {"last_ts","ok"}}, "events": [{"kind","text","ts"}]}`, terbaru dulu, berupa salinan
- Pesan hub: `("trace", {"stage": ...} | {"job": ...} | {"event": ...} | {"run": ...})`. Pesan `process` lama tidak berubah.
- `AIRunner(..., env, trace: ProcessLog | None = None)`; `BotRunner(..., trace: ProcessLog | None = None)`; atribut `trace`. Tanpa argumen: `ProcessLog()` tanpa hub, supaya replay tidak berubah.
- `runner.JOBS: tuple[Job, ...]`, `Job(name, step, delay, label, info)` dengan nama lama: `1h, 4h, 5m, spike, funding, feed, oi, equity, counterfactual`.
- Konstanta baru bernilai sama: `TRAIL_ATR = 1.5` (trailing), `ADVERSE_MOVE_ATR = 1.0`, `EMERGENCY_MIN_GAP_S = 900` (trigger_watcher), `T1_RISK_PCT = 1.0` (t1_baseline).

- [ ] **Step 1: Test gagal `tests/test_process_log.py`**

```python
def test_stages_reset_and_unvisited_become_skipped():
    p = ProcessLog()
    p.begin("entry", "HOUR_CLOSE", 100)
    p.stage("brake", "stop", "3 rugi berturut", 101)
    p.end(102)
    run = p.snapshot()["run"]
    assert run["stages"]["brake"] == {"state": "stop", "text": "3 rugi berturut", "ts": 101}
    assert run["stages"]["entry"]["state"] == "skip" and run["ended_ts"] == 102

def test_keeps_last_50_events_newest_first():
    p = ProcessLog()
    for i in range(60):
        p.event("job", str(i), i)
    ev = p.snapshot()["events"]
    assert len(ev) == 50 and ev[0]["text"] == "59"

def test_broken_hub_never_raises():
    class Hub:
        def publish(self, *a): raise RuntimeError("x")
    p = ProcessLog(Hub())
    p.begin("entry", "HOUR_CLOSE", 1); p.stage("data", "pass", "", 1); p.job("1h", 1, True); p.event("ai", "", 1); p.end(1)
```

- [ ] **Step 2: Test gagal di `tests/test_ai_runner.py`** (rig yang ada, `runner.trace = ProcessLog()`):
  - `test_trace_entry_opened`: long diterima; data, brake, trend, entry, guard semua `pass`; manage `skip`.
  - `test_trace_no_trade`: entry `stop` dengan teks `NO_TRADE`; guard `skip`.
  - `test_trace_brake_and_trend_block`: brake `stop`; dan pada kasus tren tidak searah, trend `stop`, Entry Agent tidak dipanggil.
  - `test_trace_guard_rejection`: guard `stop`, teks sama dengan `explain_guard_reason(reason, detail)`.
  - `test_trace_manage`: `HOLD` membuat manage `pass`; aksi yang ditolak membuat guard `stop`.
  - `test_broken_trace_does_not_stop_entry`: trace yang semua methodnya melempar `RuntimeError`; trade tetap `OPEN`.
- [ ] **Step 3: Test gagal di `tests/test_runner.py`**: `test_jobs_recorded` (job sukses `ok=True`, job melempar `ok=False`, loop tetap jalan) dan `test_failed_hour_decision_marks_job` (error di `ai.on_hour_close` membuat job `1h` `ok=False`).
- [ ] **Step 4:** Jalankan ketiga file test. Expected: FAIL (`ProcessLog` belum ada).
- [ ] **Step 5: Implementasi.** Pemanggilan dari `AIRunner` lewat satu helper `_trace(method: str, *args)` dengan `try/except Exception: log.exception`, supaya objek trace yang rusak pun aman. Catatan disisipkan tanpa `await` baru dan tanpa mengubah urutan. `end` dipanggil di `finally` milik `_try_entry` dan `_manage`. Kejadian order dan penolakan memakai teks yang sudah dikirim ke `_activity`. `start()` membangun loop dari `JOBS`.
- [ ] **Step 6:** `.venv/bin/pytest`. Expected: semua PASS, termasuk test paritas replay dan T1.
- [ ] **Step 7:** Commit `feat: catat tahap keputusan dan pekerjaan berkala di memori`.

### Task 2: Daftar aturan dan catatan pembaruan

Tingkat: sedang · Model: sonnet

**Files:**
- Create: `bot/rules.py`, `tests/test_rules.py`
- Modify: `bot/engine/runner.py` (`start`), `bot/web/api.py` (`post_settings`, `put_llm`, `post_llm_activate`)

**Interfaces — Consumes:** konstanta dan `JOBS` dari Task 1; `BotSettings`, `GUARD_REASON_ID`, `get_state`, `set_state`.

**Produces:**
- `RuleCtx(settings: BotSettings, env)`
- `Rule(id, group, name, source, value, info=None, setting=None, covers=(), reasons=())`; `source` = `"setting" | "code" | "ai"`; `value: Callable[[RuleCtx], str]`; `covers` berisi `"modul.KONSTANTA"`; `info` wajib untuk `code` dan `ai`, sedangkan `setting` memakai teks dari halaman Setting (Task 4).
- `RULES: tuple[Rule, ...]`; `GROUPS = ("Entry Agent","Position Manager","Risk Guard dan ukuran posisi","Daily Brake","Trailing Stop","Paper Broker","T1 dan T1-LONG","Notifikasi lonjakan")`; `NOT_RULES: frozenset[str]` untuk konstanta teknis.
- `snapshot(ctx) -> dict[str, {"name","value","source"}]`
- `diff(old, new, now) -> list[{"ts","id","name","source","kind","old","new"}]`; `kind` = `changed|new|removed`
- `sync_rules(session, env, now) -> list[dict]`: bandingkan, simpan, tambah ke `rules_log` terbaru dulu.

Keputusan isi: angka diformat `:g` dengan koma desimal. Prompt Entry, Re-entry, dan Manage bernilai 8 karakter pertama SHA-256 teksnya, `source="ai"`. Model aktif adalah aturan `ai_model`, `source="setting"`, nilainya `settings.llm_model`. Filter tren didaftarkan dengan `reasons=("trend_mismatch",)`.

- [ ] **Step 1: Test gagal `tests/test_rules.py`**

```python
MODULES = (risk_guard, trigger_watcher, trailing, spike, broker, t1_baseline)

def test_every_numeric_constant_is_registered():
    covered = {c for r in RULES for c in r.covers} | NOT_RULES
    for m in MODULES:
        short = m.__name__.rsplit(".", 1)[-1]
        for k, v in vars(m).items():
            if k.isupper() and (k == "T1_PARAMS" or (isinstance(v, (int, float)) and not isinstance(v, bool))):
                assert f"{short}.{k}" in covered, f"daftarkan {short}.{k} di bot/rules.py"

def test_every_guard_reason_has_one_rule():
    reasons = [x for r in RULES for x in r.reasons]
    assert sorted(reasons) == sorted(GUARD_REASON_ID)

def test_every_setting_is_registered():
    keys = {r.setting for r in RULES if r.setting}
    assert set(_RANGES) | {"bot_enabled"} | set(env_settings.RANGES) <= keys

def test_same_number_other_type_is_not_a_change():
    a, b = (snapshot(RuleCtx(BotSettings(risk_per_trade_pct=v), Env())) for v in (3, 3.0))
    assert diff(a, b, 1) == []
```

  Ditambah: id unik; grup terdaftar; `info` ada untuk `code` dan `ai`; setiap `JOBS` punya `label` dan `info`; `test_first_sync_only_stores_snapshot` (log kosong); `test_setting_change_logged` (3 menjadi 1: `old="3%"`, `new="1%"`); `new` dan `removed`; log dipotong di 100; `test_no_secrets_in_rules` (env berisi token, chat ID, dan alamat contoh tidak muncul di `json.dumps` snapshot dan log); kegagalan `sync_rules` tidak menggagalkan `POST /api/settings` atau `start()`.
- [ ] **Step 2:** `.venv/bin/pytest tests/test_rules.py`. Expected: FAIL (modul belum ada).
- [ ] **Step 3: Implementasi.** Pemanggil membungkus `sync_rules` dengan `try/except` dan `log.exception`. Tiap perubahan dikirim juga sebagai `trace.event("setting", "<nama>: <lama> menjadi <baru>", now)`; untuk `source="ai"` teksnya `"<nama> berubah"`.
- [ ] **Step 4:** `.venv/bin/pytest`. Expected: semua PASS.
- [ ] **Step 5:** Commit `feat: daftar aturan bot dan catatan perubahan otomatis`.

### Task 3: Data halaman Proses

Tingkat: sedang · Model: sonnet

**Files:**
- Create: `bot/web/process.py`, `tests/test_process.py`
- Modify: `bot/web/api.py`, `bot/web/app.py` (`PAGES["/process"] = "process"`)

**Interfaces — Consumes:** `runner.trace.snapshot()`, `JOBS`, `STAGES`, `RULES`, `RuleCtx`, `rules_log`, `build_status`.

**Produces:** `build_process(s, runner, now) -> dict`, `GET /api/process` (wajib login):

```
now, server_started_ts
headline: {state, title, detail, next_ts}      state = problem|ai|off|blocked|position|order|wait
run:      {kind, trigger, started_ts, ended_ts, from_db, stages: [{id, name, state, text, ts}]} | null
position: {side, id, r, entry, sl, tp, price, triggers: [{name, text, price}]} | null
jobs:     [{name, label, info, step, last_ts, ok, next_ts}]
events:   [{kind, text, ts}]
rules:    [{id, group, name, info, source, setting, value, live, changed}]
updates:  [isi rules_log]
```

Prioritas headline: harga berhenti atau loop mati, AI sedang menjawab, bot nonaktif, Daily Brake menahan, posisi terbuka, order limit menunggu, lalu menunggu. `live` diisi untuk entry hari ini, rugi berturut, rugi harian, cooldown, dan jendela re-entry; selain itu `null`. `changed` = catatan terbaru aturan itu, atau `null`. Tanpa `run` di memori: dibangun dari `AIDecision` terakhir dengan `from_db: true`; tahap yang tidak diketahui berteks "Belum ada sejak bot start".

- [ ] **Step 1: Test gagal `tests/test_process.py`** memakai `fake_runner` dari `tests/test_status.py`: satu test per `state` headline (7), prioritas `problem` di atas `position`, `from_db` setelah restart, database tanpa keputusan (`run is None`, status 200), pemicu dekat SL untuk LONG entry 100.000 dan SL 99.000 adalah 99.200 dan untuk SHORT entry 100.000 dan SL 101.000 adalah 100.800, `live` rugi berturut `"1 dari 3"`, `GET /api/process` tanpa login 401, dan rahasia tidak ada di respons.
- [ ] **Step 2:** Jalankan. Expected: FAIL.
- [ ] **Step 3: Implementasi.** Hanya query baca; harga pemicu dihitung dari konstanta `trigger_watcher`.
- [ ] **Step 4:** `.venv/bin/pytest`. Expected: semua PASS.
- [ ] **Step 5:** Commit `feat: API keadaan proses bot`.

### Task 4: Halaman Proses

Tingkat: sedang · Model: sonnet

**Files:**
- Create: `bot/web/static/process.html`, `process.js`, `setting-fields.js`
- Modify: `settings.js`, `shell.js` (menu antara Dashboard dan Audit, `pageName`), `app.css`, `tests/test_ui_style.py`, `tests/test_web.py`

**Interfaces — Consumes:** `GET /api/process`, pesan `trace`, `process`, `tick`. **Produces:** `setting-fields.js` mengekspor `GROUPS` dan `FIELDS` (dipindah dari `settings.js`, isi sama); `<canvas id="scene">` di dalam `#scene-box`; `process.js` memanggil antarmuka scene dari Task 5 bila ada.

- [ ] **Step 1: Test gagal:** `/process` ada di daftar halaman yang disajikan dan wajib login; menu berisi lima tautan dengan Proses setelah Dashboard; setiap `Rule.setting` punya `info` di `setting-fields.js`; `test_every_setting_has_info` membaca `setting-fields.js`.
- [ ] **Step 2:** Jalankan. Expected: FAIL.
- [ ] **Step 3: Implementasi halaman.** Urutan: keadaan sekarang dan hitung mundur, ruang kontrol, tahap, kejadian live, Aturan, Jadwal, Pembaruan.
  - Waktu: selisih `now` server dan jam perangkat disimpan; hitung mundur memakai jam server.
  - Ambil ulang penuh saat dibuka, saat pesan `open` (WebSocket tersambung), saat tab terlihat lagi, dan tiap 60 detik selama terlihat. Ambil ulang mengganti isi tanpa animasi.
  - Kejadian live maksimal 50 baris, tombol Jeda; harga diringkas di browser menjadi satu baris per menit: "N harga diterima".
  - Terputus: "Terputus, data terakhir HH:MM", hitung mundur berhenti.
  - Aturan: kelompok `<details>` terlipat, ikon i dari `info.js`, penyaring Semua / Bisa di Setting / Hanya lewat kode. `source` tampil sebagai "Setting" (tautan `/settings#s-<key>`; `ai_model` ke `/settings`), "Kode", atau "Kode, dinilai AI". Nilai sidik prompt tidak ditampilkan. Tanda "Baru" selama 7 hari.
  - `settings.js`: hash `#s-<key>` membuka kelompoknya dan memfokuskan isian.
- [ ] **Step 4:** `.venv/bin/pytest tests/test_ui_style.py tests/test_web.py`. Expected: PASS.
- [ ] **Step 5: Cek di browser** dengan data contoh (server sementara di luar repo, SQLite, runner contoh): 1440, 1280, 1280x800, 800x1280, 393x852, 852x393. Periksa `scrollWidth <= innerWidth`, lima menu bawah muat, tanpa error console, dan putus-sambung WebSocket.
- [ ] **Step 6:** Commit `feat: halaman Proses`.

### Task 5: Ruang kontrol 3D

Tingkat: sedang · Model: sonnet

**Files:**
- Create: `bot/web/static/process-scene.js`, `process-scene-2d.js`, `vendor/three.module.min.js`, `vendor/three.LICENSE`
- Modify: `process.js`, `app.css`, `tests/test_ui_style.py`

**Interfaces — Produces:** kedua file scene mengekspor `createScene(canvas, {jobs, now, onStats}) -> {setBusy(bool), fire(jobName), tick(), setPaused(bool), resize(), destroy()}`; `now()` mengembalikan jam server dalam detik.

- [ ] **Step 1: Test gagal:** `process.html` tidak memuat Three.js langsung dan halaman lain tidak menyebutnya; `process.js` memuat scene lewat `import()`; file vendor ada dan memuat `170`; tidak ada URL CDN di `static/*.js`.
- [ ] **Step 2:** Jalankan. Expected: FAIL.
- [ ] **Step 3: Vendor** dari `https://cdn.jsdelivr.net/npm/three@0.170.0/build/three.module.min.js` dan `LICENSE` paket yang sama; cocokkan dengan isi tarball npm `three@0.170.0`.
- [ ] **Step 4: Implementasi 3D** mengikuti contoh yang disetujui: inti 1.400 titik radius 0,92; orbit 5m, spike, 1h, 4h dengan radius 1,55, 1,95, 2,4, 2,85; sudut = sisa waktu asli `now % step / step`; 60 partikel harga di satu `Points`, satu dilepas tiap `tick()`; bola 1h oranye; `setBusy(true)` membuat inti oranye dan bergelombang; geser memutar tanpa menghalangi gulir vertikal.
  - Batas: 30 gambar per detik, pixel ratio `min(dpr, 1.5)`. Di bawah 24 selama 2 detik: pixel ratio 1; bila masih, 700 titik.
  - Berhenti saat `document.hidden`, canvas di luar layar (`IntersectionObserver`), dijeda, atau mode kurangi gerakan (satu gambar diam).
  - WebGL tidak ada, konteks hilang, atau `import()` gagal: pakai `process-scene-2d.js` (orbit canvas 2D dengan antarmuka sama).
- [ ] **Step 5: Cek di browser** pada enam ukuran Task 4, ditambah: paksa 2D dengan menolak `getContext("webgl2")` dan `getContext("webgl")`, tab disembunyikan (tidak ada gambar baru), dan mode kurangi gerakan. Kirim screenshot tiap ukuran ke pemilik.
- [ ] **Step 6:** `.venv/bin/pytest`. Expected: semua PASS.
- [ ] **Step 7:** Commit `feat: ruang kontrol 3D di halaman Proses`.

### Task 6: Dokumen

Tingkat: gampang · Model: haiku

**Files:** Modify `CLAUDE.md`, `docs/ringkasan-bot.md`, `docs/CHANGELOG.md`, `docs/superpowers/README.md`, spec, dan plan ini.

- [ ] **Step 1:** `CLAUDE.md`, bagian baru "Aturan bot": setiap aturan, konstanta trading, pekerjaan berkala, atau agent baru didaftarkan di `bot/rules.py` atau `JOBS` di branch yang sama.
- [ ] **Step 2:** `ringkasan-bot.md`: menu Proses di §5; model live Claude Haiku 5.5 sejak 27 Des 10:19 WIB; risiko per trade 1% menurut pemilik (27 Des); pemicu volume 5 menit ditambahkan di §2.4; tanggal diperbarui.
- [ ] **Step 3:** Changelog: menu Proses di Fitur (Deploy: belum), pergantian model dan risiko di Dokumen. Status spec, plan, dan tabel README diperbarui.
- [ ] **Step 4:** `.venv/bin/pytest`, commit `docs: menu Proses`, push branch, lalu minta persetujuan merge. Bot sudah di VPS; tidak ada perubahan struktur database, jadi tidak ada file `database/update/`. Deploy butuh restart bot, dan tahap di memori mulai kosong.

## Uji di perangkat asli

iPhone 15 Pro dan Legion Tab dicoba pemilik setelah deploy: kelancaran, panas, dan baterai. Bila berat, tombol Jeda tersedia dan batas gambar bisa diturunkan.

## Rollback

`git revert` commit Task 1-5 lalu restart. Dua kunci `bot_state` boleh dibiarkan.
