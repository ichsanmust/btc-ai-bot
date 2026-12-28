# AI Perencana Implementation Plan

Status: Selesai dikerjakan 2026-12-28 (`45d8b6b` dan commit berikutnya di `feat/ai-perencana`), menunggu persetujuan merge; belum aktif

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Akun paper keempat (`AIP`): AI menulis skenario, kode masuk saat candle 15m mengonfirmasi, posisi dicek tiap 15 menit dan boleh ditambah sekali.

**Architecture:** `AIRunner` dibuat bisa dipakai untuk akun lain tanpa mengubah perilaku akun AI, lalu `PlannerRunner` mewarisinya dan mengganti jalur entry. Aturan skenario dan Risk Guard adalah fungsi murni. `BotRunner` menjalankan keduanya dengan antrean AI terpisah.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy, Alembic, MySQL (test: SQLite), JavaScript tanpa framework.

**Spec:** [2026-12-28-ai-perencana-design.md](../specs/2026-12-28-ai-perencana-design.md)

**Cara eksekusi** (aturan `CLAUDE.md`): task `opus` dikerjakan di sesi utama, task `sonnet` oleh subagent `sonnet`, task sulit di-review terpisah.

## Global Constraints

- Kode akun `AIP`, nama tampilan "AI Perencana", kategori trade `PLAN`.
- `planner_enabled` bawaan `False`. Akun jalan hanya bila `bot_enabled` dan `planner_enabled` aktif; bila mati, posisi terbuka tetap dijaga.
- Prompt, aturan, jadwal, dan hasil akun AI, T1, dan T1-LONG tidak berubah. Prompt akun AI sama byte demi byte.
- Angka: risiko 1%, 4 entry per hari, 3 rugi berturut, −10R berhenti total, skenario maks 2 dan berlaku 2 jam, zona maks 1× ATR 1h, rencana baru saat gerak > 1× ATR dengan jeda 15 menit, `ADD` 0,5× ukuran awal mulai +1R.
- Setiap angka jadi konstanta bernama dan didaftarkan di `bot/rules.py` pada task yang membuatnya; setiap kode penolakan baru juga masuk `GUARD_REASON_ID`.
- Teks tampilan Bahasa Indonesia. Tidak ada huruf besar semua, titik tengah, atau teks di bawah 12px.
- Repo publik: tidak ada rahasia atau data pribadi di commit.

## Review Focus

1. Harga melompat melewati zona dan `invalid_price` dalam satu tick: skenario batal, tidak menjadi Siap (Task 2).
2. Posisi tertutup SL saat AI masih menjawab `ADD`: jawaban ditolak `trade_closed`, tidak membuka posisi baru (Task 5).
3. `planner_enabled` dimatikan saat AI masih menulis rencana: jawabannya dibuang (Task 5).
4. Kedua AI menjawab bersamaan: Proses menampilkan masing-masing, yang satu selesai tidak menghapus yang lain (Task 3).
5. Bot restart dengan posisi `AIP` yang sudah ditambah: SL di candle yang terlewat menutup seluruh ukuran dengan R yang benar (Task 6).

## File

| File | Tanggung jawab |
|---|---|
| `bot/engine/scenario.py` (baru) | keadaan skenario, fungsi murni |
| `bot/engine/planner.py` (baru) | `PlannerRunner`: kapan meminta rencana, memantau, masuk, mengelola |
| `bot/risk_guard.py` | R:R bersih, pemeriksaan rencana, entry skenario, dan `ADD` |
| `bot/broker.py`, `bot/models.py`, `migrations/versions/0006_*.py` | tambah posisi, kolom, tabel `plan_scenarios` |
| `bot/engine/ai_runner.py`, `bot/process_log.py` | bisa dipakai lebih dari satu akun |
| `bot/ai/prompts.py`, `schemas.py`, `agents.py`, `bot/market/context.py` | rencana dan pengelolaan dari AI |
| `bot/engine/runner.py`, `bot/__main__.py`, `bot/settings_store.py` | perakitan, jadwal, pemulihan, Setting |
| `bot/web/*`, `bot/performance.py`, `bot/notifier.py` | API dan tampilan |

---

### Task 1: Database dan tambah posisi di Paper Broker

Tingkat: sulit · Model: opus

**Files:** Create `migrations/versions/0006_ai_perencana.py`; Modify `bot/models.py`, `bot/db.py`, `bot/broker.py`, `bot/rules.py`; Test `tests/test_broker.py`, `tests/test_migrations.py`.

**Interfaces — Produces:**
- `AIDecision.account: str` (String(16), `server_default="AI"`), `Trade.base_price: float | None`, `Trade.added_ts: int | None`
- `PlanScenario` (`plan_scenarios`): `id, decision_id, ts, renewed_ts, side, zone_low, zone_high, confirm_price, stop_loss, take_profit, invalid_price, reason, state, touched_ts, ended_ts, end_reason, trade_id`
- `broker.ADD_FRACTION = 0.5`; `broker.entry_ref(t: Trade) -> float` = `base_price` bila ada, selain itu `fill_price`
- `PaperBroker.add(trade_id: int, price: float, new_sl: float, leverage: int, liq_price: float, now: int, decision_id: int | None = None) -> BrokerEvent` dengan `kind="ADDED"`; event detail berisi `qty`, `old_sl`, `new_sl`; `ValueError` bila tidak OPEN, sudah ditambah, atau `partial_done`

- [ ] **Step 1: Test gagal** di `tests/test_broker.py`, broker dengan fee dan slippage 0, LONG 100, SL 90, qty 1, `risk_usdt` 10:

```python
def test_add_keeps_risk_and_averages_entry(...):
    ev = b.add(t.id, 110.0, 105.0, leverage=2, liq_price=50.0, now=NOW + 60)
    t = b.active_trade()
    assert ev.kind == "ADDED"
    assert (t.qty, t.qty_open, t.risk_usdt) == (1.5, 1.5, 10)
    assert t.fill_price == pytest.approx(155 / 1.5) and t.base_price == 100 and t.sl_current == 105
    b.on_tick(105.0, NOW + 120)
    assert closed(t.id).r_multiple == pytest.approx(0.25)
```

  Tambah: cermin SHORT dengan hasil +0,25R; menambah dua kali dan menambah setelah `partial_close` melempar `ValueError`; dengan fee taker 0,02% dan slippage 0,02% `fees_usdt` naik `0.5 * 110.022 * 0.0002`; `unrealized_r` di 110 sesaat setelah menambah (fee 0) tetap 1,0.
- [ ] **Step 2:** `.venv/bin/pytest -q tests/test_broker.py` → gagal karena `add` belum ada.
- [ ] **Step 3:** Implementasi model, migrasi, `add`, `entry_ref`, dan `AIP` di `seed_defaults`. Daftarkan `ADD_FRACTION` sebagai aturan.
- [ ] **Step 4:** Test migrasi: naik dari `0005` dengan satu baris `ai_decisions`, `account` baris itu `AI`; turun kembali ke `0005` berhasil.
- [ ] **Step 5:** `.venv/bin/pytest -q tests/test_broker.py tests/test_migrations.py tests/test_rules.py` → lolos. Commit `feat(broker): tambah posisi dan tabel skenario`.

### Task 2: Aturan skenario dan Risk Guard

Tingkat: sulit · Model: opus

**Files:** Create `bot/engine/scenario.py`, `tests/test_scenario.py`; Modify `bot/risk_guard.py`, `bot/guard_text.py`, `bot/rules.py`; Test `tests/test_risk_guard.py`.

**Interfaces — Produces:**
- `scenario.Scenario` (dataclass): `side, zone_low, zone_high, confirm_price, stop_loss, take_profit, invalid_price, reason, state="WAITING", touched_ts=None, renewed_ts=0, row_id=None`
- `scenario.SCENARIO_TTL_S = 7200`, `MAX_SCENARIOS = 2`
- `scenario.on_price(sc, price: float, now: int) -> str | None`: mengubah keadaan, mengembalikan `"ARMED" | "INVALID" | "EXPIRED"` bila berubah
- `scenario.confirmed(sc, c15: Candle) -> bool`: ikut menandai sentuhan zona dari high/low candle; `False` bila candle menembus `invalid_price`
- `risk_guard.net_rr(side, entry, sl, tp, taker_pct, maker_pct, slip_pct) -> float`: entry dan SL taker + slippage, TP maker
- `risk_guard.check_scenario(sc, atr1h, s, fees) -> Rejection | None`
- `risk_guard.check_plan_entry(sc, price, atr1h, equity, s, mmr, liq_buffer_pct, fees) -> GuardResult`: selalu `MARKET`
- `risk_guard.check_add(t: Trade, price, atr1h, equity, s, mmr, liq_buffer_pct, fees) -> tuple[Rejection | None, AddOrder | None]`; `AddOrder(new_sl, leverage, liq_price)`
- Konstanta `ZONE_MAX_ATR = 1.0`, `ADD_MIN_R = 1.0`, `ADD_LOCK_R = 0.5`, `ADD_SL_GAP_R = 0.5`
- Kode baru: `zone_invalid`, `zone_too_wide`, `confirm_wrong_side`, `invalid_level_wrong`, `net_rr_too_low`, `add_not_enough_profit`, `add_done`, `add_after_partial`

- [ ] **Step 1: Test skenario.** LONG zona 99–100, konfirmasi 101, batal 98:

```python
def test_touch_then_close_above_confirms():
    assert on_price(sc, 100.0, T) == "ARMED"
    assert not confirmed(sc, candle(open=100, high=101.5, low=99.5, close=100.9))
    assert confirmed(sc, candle(open=100.9, high=102, low=100.5, close=101.2))

def test_jump_through_zone_and_invalid_is_invalid():
    assert on_price(sc, 97.0, T) == "INVALID"
```

  Tambah: satu candle low 99,5 dan close 101,2 langsung terkonfirmasi dari `WAITING`; close 101,2 tanpa menyentuh zona tidak; candle dengan low 97,9 tidak; tepat 7.200 detik setelah `renewed_ts` menjadi `EXPIRED`; semua kasus dicerminkan untuk SHORT.
- [ ] **Step 2: Test Risk Guard.** `net_rr("LONG", 100, 99, 102, 0, 0, 0) == 2`; dengan taker 0,08, maker 0,06, slippage 0,02 hasilnya `(2 - 0.1 - 0.0612) / (1 + 0.1 + 0.099)` dengan toleransi 0,001. Satu test per kode penolakan. `check_add` LONG entry 100, SL 90, tanpa TP, ATR 10: di 109,9 ditolak `add_not_enough_profit`; di 110 `new_sl == 105`; di 120 `new_sl == 115`; bila `sl_current` 107 dan harga 110, `too_close_to_price` tidak muncul dengan ATR 9 dan `new_sl == 107`. TP 113 di harga 110 ditolak `net_rr_too_low`; TP 118 lolos.
- [ ] **Step 3:** Jalankan kedua file test → gagal. Implementasi. Semua batas R memakai `broker.entry_ref`.
- [ ] **Step 4:** `.venv/bin/pytest -q tests/test_scenario.py tests/test_risk_guard.py tests/test_rules.py tests/test_guard_text.py` → lolos. Commit `feat(risk): aturan skenario, R:R bersih, dan tambah posisi`.

### Task 3: AIRunner dan ProcessLog untuk lebih dari satu akun

Tingkat: sulit · Model: opus

**Files:** Modify `bot/engine/ai_runner.py`, `bot/ai/agents.py`, `bot/process_log.py`, `bot/web/status.py`, `bot/web/process.py`, `bot/web/api.py`; Test `tests/test_ai_runner.py`, `tests/test_process_log.py`, `tests/test_status.py`, `tests/test_process.py`.

**Interfaces — Produces:**
- `AIRunner.account = "AI"` (atribut kelas), `AIRunner._settings(s: Session) -> BotSettings` (bawaan `load_settings`), `AIRunner._key(name: str) -> str` (akun AI: nama lama `pending_reentry` dan `brakes_notified`; akun lain: `f"{name}_{account}"`)
- `_Agent(llm, session_factory, account="AI")`; setiap baris `ai_decisions` memakai `account` itu
- `ProcessLog.begin/stage/end/event(..., account="AI")`; `snapshot()["runs"]: dict[str, dict]`, setiap event punya `account`
- Pesan hub `process` menjadi `{"ai": {...} | None, "account": "AI"}`; `activity(...)` mendapat argumen `account`
- `status._last_decision` dan `process._run`/`_trouble` disaring menurut akun
- `reset_brakes` menghapus catatan pemberitahuan kedua akun

- [ ] **Step 1: Test gagal:** dua run berjalan bersamaan di `ProcessLog`, `end` untuk `AIP` tidak mengubah run `AI`; keputusan `AIP` yang lebih baru tidak menjadi "keputusan terakhir" akun AI di status, Proses, dan headline; `reset_brakes` membuat pemberitahuan kedua akun bisa dikirim lagi.
- [ ] **Step 2:** Jalankan → gagal. Implementasi.
- [ ] **Step 3:** `.venv/bin/pytest -q tests/test_ai_runner.py tests/test_price_gap.py tests/test_replay_driver.py tests/test_prompts.py tests/test_process_log.py tests/test_status.py tests/test_process.py tests/test_web.py` → lolos. Test lama hanya boleh berubah karena bentuk data `runs`/`account`, bukan nilai trading.
- [ ] **Step 4:** Commit `refactor: mesin AI dan catatan proses per akun`.

### Task 4: Prompt, jawaban, dan konteks AI Perencana

Tingkat: sulit · Model: opus

**Files:** Modify `bot/ai/prompts.py`, `bot/ai/schemas.py`, `bot/ai/agents.py`, `bot/market/context.py`, `bot/engine/runner.py` (`LiveMarketView`), `bot/rules.py`; Test `tests/test_prompts.py`, `tests/test_schemas.py`, `tests/test_agents.py`, `tests/test_context.py`.

**Interfaces — Produces:**
- `PlanDecision(action: "REPLACE"|"KEEP"|"NONE", scenarios: list[PlanScenarioIn], reason)`; `REPLACE` wajib 1–2 skenario; `KEEP`/`NONE` mengabaikan daftar
- `PlannerManageDecision`: `ManageDecision` ditambah aksi `ADD`
- `PlannerAgent.decide(context, status, scenarios: list[dict], trigger, model, ts) -> tuple[PlanDecision | None, int]`, `agent_name = "AI Perencana"`, `role = "PLAN"`
- `PlannerPositionManager`, `agent_name = "Position Manager"`, `account="AIP"`
- `LiveMarketView.plan_context(now) -> dict`: `context(now)` ditambah `candles_15m` (48 baris)
- `prompts.PLAN_SYSTEM`, `prompts.PLAN_MANAGE_SYSTEM`

- [ ] **Step 1: Test gagal:** hash SHA-256 `ENTRY_SYSTEM`, `REENTRY_NOTE`, dan `MANAGE_SYSTEM` sama dengan nilai di `main` (ditulis tetap di test); `trend_filter` tidak ada di prompt rencana; `candles_15m` tidak ada di prompt akun AI; `REPLACE` dengan 0 atau 3 skenario gagal validasi; `ADD` ditolak `ManageDecision` lama.
- [ ] **Step 2:** Implementasi. `PLAN_SYSTEM` memuat: format JSON §4.3 spec, arti tiap field, contoh pullback dan breakout, `NONE` adalah jawaban yang wajar, `KEEP` bila rencana lama masih berlaku, dan batas §4.4. `PLAN_MANAGE_SYSTEM` memuat aturan §8 termasuk `ADD`.
- [ ] **Step 3:** `.venv/bin/pytest -q tests/test_prompts.py tests/test_schemas.py tests/test_agents.py tests/test_context.py tests/test_rules.py` → lolos. Commit `feat(ai): prompt dan jawaban AI Perencana`.

### Task 5: PlannerRunner

Tingkat: sulit · Model: opus

**Files:** Create `bot/engine/planner.py`, `tests/test_planner.py`; Modify `bot/rules.py`, `bot/guard_text.py`, `bot/notifier.py`, `bot/process_log.py` (`STAGES`: `("plan", "AI Perencana")`, `("confirm", "Konfirmasi 15 menit")`).

**Interfaces:**
- Consumes: Task 1–4.
- Produces: `PlannerRunner(AIRunner)` dengan `account = "AIP"`; `scenarios: list[Scenario]`; `async on_15m_close(c15_closed: list[Candle], now: int, price: float) -> None`; `on_hour_trail(now: int) -> None`; `drop_scenarios(reason: str, now: int) -> None`; Setting `planner_risk_pct`, `planner_max_entries`, `planner_max_losing_streak` (semula konstanta kode, dipindah 28 Des); konstanta `STOP_TOTAL_R = -10.0`, `REPLAN_MOVE_ATR = 1.0`, `REPLAN_MIN_GAP_S = 900`, `REVIEW_TRADES = 30`; kode `planner_stop`, `planner_disabled`; pemicu `M15_CLOSE`, `PLAN_MOVE`, `PLAN_START`

Urutan `on_15m_close`: (1) posisi terbuka → `_manage(M15_CLOSE)` lalu selesai; (2) periksa konfirmasi tiap skenario menurut urutan, masuk pada yang pertama lolos; (3) bila tidak masuk, dan sekarang pergantian jam atau rencana diminta ulang → minta rencana.

- [ ] **Step 1: Test gagal** (pakai `FakeMarket`, `RecHub`, `RecNotifier` dari `tests/test_ai_runner.py`):
  - rencana → harga ke zona → candle konfirmasi → posisi `PLAN` terbuka tanpa panggilan AI baru, skenario lain `REPLACED`
  - harga live sudah lari sehingga R:R bersih kurang → `REJECTED`, tidak dicoba lagi
  - `KEEP` mempertahankan `ARMED` dan memperpanjang waktu; `NONE` menghapus; AI gagal → skenario tetap ada, dan `EXPIRED` setelah 2 jam
  - gerak 1,01× ATR sejak rencana meminta rencana baru; dua kali dalam 15 menit hanya satu panggilan
  - entry ke-5 dalam sehari, rugi ke-3, dan total −10R ditahan; −10R mengirim Telegram sekali dan tetap berlaku setelah periode baru
  - cek 15 menit saat ada posisi memanggil Position Manager; `ADD` di +1R menambah posisi; di +0,9R ditolak; SL kena saat AI menjawab `ADD` → `trade_closed`
  - `planner_enabled` mati saat AI menjawab → jawaban dibuang dan skenario kosong, tetapi posisi terbuka tetap dikelola
  - trade ke-30 tertutup mengirim pengingat sekali; rencana dan skenario tidak pernah dikirim ke Telegram
  - setiap perubahan skenario tersimpan di `plan_scenarios` dan muncul sebagai aktivitas dengan `account="AIP"`; `KEEP` hanya di `ProcessLog`
- [ ] **Step 2:** Jalankan → gagal. Implementasi. Tidak ada `await` antara pemeriksaan Risk Guard dan `broker.open`/`broker.add`, sama seperti `AIRunner._open`. Tidak mencatat `Counterfactual`.
- [ ] **Step 3:** `.venv/bin/pytest -q tests/test_planner.py tests/test_ai_runner.py tests/test_rules.py tests/test_notifier.py` → lolos. Commit `feat: mesin AI Perencana`.

### Task 6: Perakitan di BotRunner

Tingkat: sulit · Model: opus

**Files:** Modify `bot/engine/runner.py`, `bot/__main__.py`, `bot/settings_store.py`, `bot/rules.py`; Test `tests/test_runner.py`, `tests/test_price_gap.py`, `tests/test_main.py`, `tests/test_settings_store.py`.

**Interfaces — Produces:** `BotRunner(..., planner: PlannerRunner | None = None, planner_broker: PaperBroker | None = None)`; `BotSettings.planner_enabled: bool = False`; `Job("15m", 900, "_planner_step", 8, "AI Perencana", ...)`; `BotRunner.ai_engines() -> dict[str, AIRunner]`

- [ ] **Step 1: Test gagal:** funding, saldo per jam, perubahan fee, `wait_price`, `gaps`, dan pemulihan berlaku untuk `AIP`; harga putus > 60 detik menghapus skenario dan meminta rencana pada batas 15 menit berikutnya; error di planner tidak menghentikan `on_tick` akun lain; panggilan AI akun AI yang macet tidak menahan planner; posisi `AIP` yang sudah ditambah dan kena SL saat bot mati tertutup dengan `qty` penuh dan R benar.
- [ ] **Step 2:** Implementasi. Trailing `AIP` digeser di `_hour_close` setelah ATR diperbarui.
- [ ] **Step 3:** `.venv/bin/pytest -q tests/test_runner.py tests/test_price_gap.py tests/test_main.py tests/test_settings_store.py tests/test_rules.py` → lolos. Commit `feat: AI Perencana dijalankan bot, bawaan mati`.
- [ ] **Step 4:** Review terpisah Task 1–6 oleh subagent `opus`; perbaiki temuannya sebelum lanjut.

### Task 7: API dan Performa

Tingkat: sedang · Model: sonnet

**Files:** Modify `bot/web/api.py`, `bot/web/status.py`, `bot/web/process.py`, `bot/performance.py`; Test `tests/test_web.py`, `tests/test_process.py`, `tests/test_status.py`, `tests/test_performance.py`.

**Interfaces — Produces:**
- `/api/state`: `accounts` dan `positions` memuat `AIP`; `brakes` menjadi `{"AI": ..., "AIP": ...}`; `planner: {"enabled": bool, "scenarios": [...]}`
- `/api/process?account=AI|AIP` (bawaan `AI`): isi untuk akun itu, ditambah `trouble: {"AI": bool, "AIP": bool}`; tahap yang bukan milik akun tidak dikirim
- `POST /api/trades/{id}/close|cancel` berlaku untuk `AI` dan `AIP`; akun lain tetap 409
- `/api/decisions?account=`, `/api/decisions/{id}` menambah `scenarios` untuk `role="PLAN"`; `/api/trades`, `/api/markers`, `/api/equity` menerima `AIP`
- `performance.mexc_r(trade, events) -> float | None` dengan `MEXC_TAKER_PCT = 0.08`, `MEXC_MAKER_PCT = 0.06`; `stats["AI"]` dan `stats["AIP"]` menambah `avg_r_mexc`

- [ ] **Step 1: Test gagal** untuk setiap butir di atas. `mexc_r`: trade market LONG 100 → TP 110, qty 1, `risk_usdt` 10, funding 0 menghasilkan `(10 - 0.08 - 0.066) / 10`; satu test dengan `ADDED` dan `PARTIAL`. Manage vs hold dan `progress` tetap hanya menghitung akun AI.
- [ ] **Step 2:** Implementasi, lalu `.venv/bin/pytest -q tests/test_web.py tests/test_process.py tests/test_status.py tests/test_performance.py` → lolos. Commit `feat(web): API AI Perencana`.

### Task 8: Dashboard

Tingkat: sedang · Model: sonnet

**Files:** Modify `bot/web/static/index.html`, `dashboard.js`, `chart.js`, `labels.js`, `status-card.js`, `app.css`; Test `tests/test_ui_style.py`.

**Interfaces — Produces:** `labels.js` `ACCOUNT.AIP = "AI Perencana"`, `CATEGORY.PLAN = "Skenario"`; `chart.setZones([{low, high, confirm, side, label}])`; pilihan akun disimpan di `localStorage` kunci `btcbot.account`.

- [ ] **Step 1:** Pilihan akun di atas chart. Garis, titik, ringkasan, rincian, dan Daily Brake mengikuti pilihan, dengan aturan pilihan awal §10 spec. Akun yang punya posisi diberi titik dengan teks untuk pembaca layar.
- [ ] **Step 2:** Zona skenario dan garis konfirmasi saat `AIP` tanpa posisi, dengan keadaan "menunggu harga masuk zona" atau "menunggu konfirmasi 15 menit". Bila `planner_enabled` mati, tulis "AI Perencana belum dinyalakan" dengan link ke Setting.
- [ ] **Step 3:** Konfirmasi "Tutup posisi" menyebut nama akun, arah, dan nomor trade. Aktivitas menyebut akun di setiap baris. Teks reset Daily Brake menyebut kedua akun AI.
- [ ] **Step 4:** Cek 6 ukuran layar dengan data contoh, lalu `.venv/bin/pytest -q tests/test_ui_style.py tests/test_web.py`. Commit `feat(web): AI Perencana di Dashboard`.

### Task 9: Proses

Tingkat: sedang · Model: sonnet

**Files:** Modify `bot/web/static/process.html`, `process.js`, `process-logic.js`, `scene-common.js`, `app.css`; Test `tests/test_process_js.py`.

- [ ] **Step 1: Test gagal:** `rememberRun` menyimpan run `AI` dan `AIP` dengan waktu mulai sama sebagai dua baris; `plain()` menerjemahkan `REPLACE`, `KEEP`, `NONE`, `ADD`, `M15_CLOSE`, `PLAN_MOVE`, `PLAN_START`; `isCalmStop` benar untuk tahap `plan` dengan `NONE` dan `confirm` yang belum terpenuhi; nama orbit tidak saling menutupi pada 5 orbit.
- [ ] **Step 2:** Pilihan akun untuk Sekarang, Tahap keputusan, dan posisi, dengan tanda peringatan bila akun lain bermasalah. Aktivitas live menggabungkan kedua akun dan menyebut namanya. Orbit baru `{job: "15m", every: 900, label: "Perencana"}` dengan warna sendiri. Bola tengah menyala bila salah satu AI menjawab.
- [ ] **Step 3:** Cek 6 ukuran layar, mode 3D dan 2D, lalu `.venv/bin/pytest -q tests/test_process_js.py tests/test_ui_style.py`. Commit `feat(web): AI Perencana di Proses`.

### Task 10: Audit, Performa, dan Setting

Tingkat: sedang · Model: sonnet

**Files:** Modify `bot/web/static/audit.html`, `audit.js`, `performance.html`, `performance.js`, `settings.js`, `setting-fields.js`; Test `tests/test_web.py`, `tests/test_ui_style.py`.

- [ ] **Step 1:** Audit: filter akun dan kategori, keputusan `PLAN` menampilkan tiap skenario dengan level, keadaan akhir, dan alasannya. Performa: kurva dan statistik `AIP`, serta baris "R per trade dengan fee API MEXC" untuk AI dan AI Perencana. Setting: tombol AI Perencana, dan periode baru diblokir bila `AIP` punya posisi.
- [ ] **Step 2:** Cek 6 ukuran layar, jalankan kedua file test. Commit `feat(web): AI Perencana di Audit, Performa, dan Setting`.

### Task 11: Dokumen, database update, dan pemeriksaan akhir

Tingkat: sedang · Model: sonnet

**Files:** Create `database/update/<waktu>_ai_perencana.sql` lewat `.venv/bin/python scripts/db.py new ai_perencana --revision 0006`; Modify `docs/ringkasan-bot.md` (§1, §2, §3, §5, §9.1), `docs/CHANGELOG.md`, `docs/superpowers/README.md`, status spec dan plan.

- [ ] **Step 1:** Tulis dokumen dan buat file update.
- [ ] **Step 2:** Jalankan seluruh suite. Harapan: 0 gagal, jumlah test ≥ 909.
- [ ] **Step 3:** Jalankan bot lokal dengan database terpisah dan AI palsu: rencana → zona → entry → tambah posisi → tutup, dan pastikan setiap langkah terlihat di Dashboard, Aktivitas live, Proses, dan Audit.
- [ ] **Step 4:** Review seluruh branch oleh subagent `opus`, perbaiki temuannya, commit, push, lalu minta persetujuan merge. Deploy ditanyakan terpisah.
