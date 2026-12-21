# Filter Tren di Kode Implementation Plan

Status: Selesai (2026-12-21, commit `45ed6ee..3c1530a`; versi hemat lolos replay, versi pertama tidak lolos; aktif lokal sejak 21 Des 10:58 WIB)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tren 4h+1d dinilai kode; bila tidak searah, Entry Agent tidak dipanggil (NO_TRADE tercatat, 0 token); bila searah, hanya arah itu yang boleh.

**Architecture:** Fungsi murni di `bot/market/trend.py` dipanggil `build_market_context` dan hasilnya masuk konteks sebagai `trend_filter`. `AIRunner._try_entry` membaca `trend_filter.allowed`: kosong → `EntryAgent.record_skip` tanpa LLM; terisi → panggil LLM, arah lain ditolak dengan alasan `trend_mismatch`.

**Tech Stack:** Python 3.13, SQLAlchemy, pytest, replay CLI `python -m bot.replay`.

**Spec:** `docs/superpowers/specs/2026-12-17-filter-tren-kode-design.md`

## Global Constraints

- Tren 4h: naik bila harga > ema20_4h > ema50_4h; turun bila harga < ema20_4h < ema50_4h; selain itu datar.
- Tren 1d: candle 1d tertutup terakhir vs 2 hari sebelumnya (`d[-1]` vs `d[-3]`): high dan low sama-sama lebih tinggi = naik, sama-sama lebih rendah = turun, selain itu datar. Kurang dari 3 candle = datar.
- Arah diizinkan: `"LONG"` bila keduanya naik, `"SHORT"` bila keduanya turun, selain itu `None`.
- Berlaku untuk ENTRY dan REENTRY. Tidak ada setting baru. Position Manager, Daily Brake, Risk Guard lain tidak berubah.
- Test tidak boleh memanggil LLM asli. Replay tidak menyentuh MySQL live, Telegram, atau port web.

## Review Focus

- ema20/ema50 4h `None` (data kurang) → tren 4h datar, bukan crash. (Task 1 test)
- Jam yang dilewati tetap tercatat sebagai NO_TRADE berperan ENTRY/REENTRY sehingga audit NO_TRADE replay menghitungnya. (Task 2 test)
- Aktivitas tidak ditulis setiap jam saat filter terus menolak; hanya saat status berubah. (Task 2 test)
- Daily Brake yang aktif tetap dicek sebelum filter (urutan sekarang dipertahankan; tidak ada record_skip saat brake aktif). (Task 2 test)
- AI memilih arah berlawanan → broker tidak dipanggil, keputusan REJECTED `trend_mismatch`. (Task 2 test)

---

### Task 1: Aturan tren dan field konteks

Tingkat: sulit · Model: opus

**Files:**
- Create: `bot/market/trend.py`
- Modify: `bot/market/context.py`
- Test: `tests/test_trend.py`, `tests/test_context.py`

**Interfaces:**
- Produces: `trend_4h(price: float, ema20: float | None, ema50: float | None) -> str` (`"UP"|"DOWN"|"FLAT"`), `trend_1d(c1d: list[Candle]) -> str`, `trend_filter(price, ema20_4h, ema50_4h, c1d) -> dict` dengan kunci `{"trend_4h", "trend_1d", "allowed"}` (`allowed`: `"LONG"|"SHORT"|None`). Konteks dari `build_market_context` punya kunci top-level `"trend_filter"` berisi dict itu.

- [ ] **Step 1: Test gagal** di `tests/test_trend.py`: `test_trend_4h_up_down_flat` (100>90>80 → UP; 70<80<90 → DOWN; 85 dengan 90/80 → FLAT; ema None → FLAT), `test_trend_1d_rules` (high&low naik → UP; turun → DOWN; high naik low turun → FLAT; 2 candle → FLAT; yang dibanding `d[-1]` vs `d[-3]`, bukan `d[-2]`), `test_trend_filter_allowed` (UP+UP → LONG; DOWN+DOWN → SHORT; UP+FLAT → None; UP+DOWN → None). Di `tests/test_context.py`: `test_context_has_trend_filter` — konteks memuat `trend_filter` dengan tiga kunci tadi.
- [ ] **Step 2:** `.venv/bin/pytest tests/test_trend.py tests/test_context.py -q` → FAIL (modul tidak ada).
- [ ] **Step 3:** Implementasi. Di `build_market_context`, pakai `ind["ema20_4h"]`, `ind["ema50_4h"]`, `price`, `c1d`.
- [ ] **Step 4:** Test yang sama → PASS.
- [ ] **Step 5:** Commit `feat(trend): aturan tren 4h+1d dan trend_filter di konteks`.

### Task 2: Runner melewati LLM dan menolak arah berlawanan

Tingkat: sulit · Model: opus

**Files:**
- Modify: `bot/ai/agents.py`, `bot/engine/ai_runner.py`, `bot/guard_text.py`
- Test: `tests/test_agents.py`, `tests/test_ai_runner.py`, `tests/test_guard_text.py`

**Interfaces:**
- Consumes: `context["trend_filter"]` dari Task 1.
- Produces: `EntryAgent.record_skip(mode: str, trigger: str, reason: str, ts: int) -> int` — menulis `AIDecision` role=mode, agent "Entry Agent", model `"trend-filter"`, action `NO_TRADE`, status `NO_ACTION`, `prompt_tokens=0`, `completion_tokens=0`, `parsed` = JSON EntryDecision NO_TRADE dengan `reason`. Alasan guard `"trend_mismatch"`, detail `{"action", "allowed", "trend_4h", "trend_1d"}`.

- [ ] **Step 1: Test gagal:**
  - `test_record_skip_writes_no_trade_zero_tokens` (agents).
  - `test_entry_skipped_when_trend_not_aligned`: FakeMarket context dengan `allowed=None` → FakeAgent `decide` tidak dipanggil, satu baris NO_TRADE role ENTRY dengan model `trend-filter`.
  - `test_skip_activity_only_on_change`: tiga jam berturut ditolak filter → satu entri aktivitas filter; lalu filter lolos → jalur LLM normal.
  - `test_brake_checked_before_trend_filter`: brake aktif + `allowed=None` → tidak ada record_skip.
  - `test_opposite_direction_rejected`: `allowed="LONG"`, agent menjawab SHORT → tidak ada trade, keputusan REJECTED `trend_mismatch`.
  - `test_allowed_direction_opens`: `allowed="LONG"`, agent LONG valid → trade terbuka seperti sebelumnya.
  - guard_text: `trend_mismatch` punya teks dan formatter berisi arah AI, arah diizinkan, tren 4h dan 1d.
- [ ] **Step 2:** `.venv/bin/pytest tests/test_agents.py tests/test_ai_runner.py tests/test_guard_text.py -q` → FAIL.
- [ ] **Step 3:** Implementasi di `_try_entry`: setelah cek brake, ambil `ctx = await self.market.context(now)` sekali (dipakai juga untuk `decide`). `allowed is None` → `record_skip` dengan alasan mis. `"Filter tren: 4h FLAT, 1d UP — tidak searah"`, aktivitas hanya bila status filter berubah dari panggilan sebelumnya (simpan di atribut runner), lalu return. Setelah LLM menjawab LONG/SHORT yang tidak sama dengan `allowed` → `mark(did, "REJECTED", "trend_mismatch", detail)` + `_rejected`, tanpa `_open`.
- [ ] **Step 4:** Test yang sama → PASS, lalu `.venv/bin/pytest -q` → semua lulus.
- [ ] **Step 5:** Commit `feat(entry): lewati LLM bila tren 4h+1d tidak searah; tolak arah berlawanan`.

### Task 3: Prompt Entry memakai `trend_filter`

Tingkat: sulit · Model: opus

**Files:**
- Modify: `bot/ai/prompts.py`
- Test: `tests/test_prompts.py`

- [ ] **Step 1: Test gagal** `test_entry_prompt_uses_trend_filter`: `ENTRY_SYSTEM` memuat `trend_filter` dan `allowed`, dan tidak lagi memuat `"beberapa hari terakhir"`. Perbarui `test_entry_prompt_is_selective` bila asersinya bergantung pada kalimat lama (NO_TRADE bawaan, level jelas, 1–2 trade/hari, REENTRY tetap diasersi).
- [ ] **Step 2:** `.venv/bin/pytest tests/test_prompts.py -q` → FAIL.
- [ ] **Step 3:** Ganti syarat (1) dan (2) di `ENTRY_SYSTEM` dengan: tren 4h dan 1d sudah dicek kode; `trend_filter.allowed` di konteks adalah satu-satunya arah yang boleh (arah lain akan ditolak); jangan menilai ulang tren. Syarat level jelas, NO_TRADE bawaan, sasaran 1–2 trade/hari, dan REENTRY tetap.
- [ ] **Step 4:** Test → PASS; `.venv/bin/pytest -q` → semua lulus.
- [ ] **Step 5:** Commit `feat(entry): prompt Entry memakai trend_filter dari kode`.

### Task 4: Replay dan compare

Tingkat: sedang · Model: (dikerjakan langsung)

- [ ] Tree bersih di commit terakhir. Jalankan dua seed paralel di background: `.venv/bin/python -m bot.replay run --label trend-filter-s1 --seed 1 --max-calls 2500 --yes` dan `--seed 2`.
- [ ] Expected: 0 FAILED, panggilan per seed jauh di bawah ±1.500.
- [ ] `python -m bot.replay compare` terhadap `data/replay/20261217-143135-entry-tighten-s1` dan `data/replay/20261217-143138-entry-tighten-s2`.
- [ ] Nilai dengan kriteria spec: token prompt per seed turun ≥ 30%, rata-rata R dua seed tidak lebih rendah dari −0,004R lebih dari 0,09R, max drawdown ≤ 8,4R. Laporkan juga jumlah `trend_mismatch`.

### Task 5: Dokumen

Tingkat: gampang · Model: haiku (dikerjakan langsung)

- [ ] Baris Fitur di `docs/CHANGELOG.md` 2026-12-17 dengan rentang commit dan hasil replay, Deploy: belum.
- [ ] Bagian "Hasil" dan status di plan ini, baris tabel `docs/superpowers/README.md`, memory `replay-langkah-berikutnya`.

## Hasil

Replay 2 seed di commit `0f389be` (run `data/replay/20261217-181029-trend-filter-s1`, `20261217-181032-trend-filter-s2`, 0 FAILED). Pembanding: entry-tighten s1/s2.

| | Entry-tighten s1 / s2 | Filter tren s1 / s2 |
|---|---|---|
| Panggilan LLM | 1.515 / 1.414 | 682 / 695 (+728 / +734 jam dilewati filter) |
| Token prompt | ±10,6 / ±9,6 juta | ±4,7 / ±4,8 juta (−55% / −50%) |
| Trade AI | 57 / 52 | 85 / 84 |
| Rata-rata R/trade | −0,035 / +0,027 | −0,254 / −0,232 |
| Win rate | 35% / 42% | 29% / 30% |
| Max drawdown (R) | 8,4 / 6,9 | 24,9 / 23,6 |

Per jendela (trade, rata-rata R s1 / s2): naik 12/14, −0,04/+0,18 · turun 44/42, −0,31/−0,37 · sideways 5/5, −0,99/−0,91 · volatil 24/23, −0,10/−0,08. `trend_mismatch`: 0.

Kriteria spec: token turun ≥ 30% — lolos. Rata-rata R turun 0,24R (batas 0,09R) — gagal. Max drawdown 24,9R > 8,4R — gagal.

Penyebab yang terlihat: SHORT melonjak di turun-1 (12–13 → 42–44 trade) dan volatil-1 (7–9 → 23–24). Saat penilaian tren dipindah ke kode dan prompt berkata "jangan menilai ulang tren", AI memperlakukan `allowed` sebagai ajakan masuk, bukan izin. Penilaian tren oleh AI sendiri di entry-tighten ternyata ikut menyaring setup buruk.

## Revisi: versi hemat (keputusan pemilik 2026-12-17)

- Prompt Entry dikembalikan persis ke entry-tighten (AI menilai tren 4h/1d sendiri).
- `trend_filter` tetap dihitung di konteks dan dipakai kode untuk melewati jam yang tidak searah (0 token), tetapi tidak ditunjukkan ke AI (`_HIDDEN_KEYS` di `bot/ai/prompts.py`). Penolakan `trend_mismatch` tetap ada sebagai pengaman.
- Uji: replay 2 seed vs entry-tighten, kriteria sama dengan spec.


### Hasil versi hemat (replay 21 Des 2026)

Replay 2 seed di commit `8bbc107` (= `740922a` + fitur resume replay), run `data/replay/20261221-090933-trend-skip-s1` dan `20261221-090936-trend-skip-s2`, 0 FAILED (1 timeout per seed pulih lewat retry). Run 17 Des yang terputus tidak dipakai; angka sementara naik-1 waktu itu (+0,37/+0,28R) tidak terulang. Pembanding: entry-tighten s1/s2.

| | Entry-tighten s1 / s2 | Versi hemat s1 / s2 |
|---|---|---|
| Panggilan LLM | 1.461 / 1.468 | 596 / 602 |
| Token prompt | ±10,1 / ±10,1 juta | ±4,0 / ±4,1 juta (−60%) |
| Durasi replay | 139 / 143 menit | 89 / 88 menit |
| Trade AI (56 hari) | 57 / 52 | 20 / 21 |
| Rata-rata R/trade | −0,035 / +0,027 | +0,103 / −0,070 |
| Total R | −2,0 / +1,4 | +2,1 / −1,5 |
| Win rate | 35% / 42% | 45% / 38% |
| Max drawdown (R) | 8,4 / 6,9 | 3,0 / 3,8 |

Per jendela (trade, rata-rata R s1 / s2): naik 12/12, −0,00/−0,11 · turun 3/4, +0,53/−0,15 · sideways 5/5, +0,10/+0,10 · volatil 0/0.

Kriteria spec: token turun ≥ 30% — lolos (−60%). Rata-rata R tidak turun lebih dari 0,09R — lolos (gabungan +0,015 vs −0,004R; selisih masih di dalam noise antar-seed, jadi tidak terbukti lebih baik). Max drawdown tidak naik — lolos (3–4R vs 7–8R).

Catatan: trade turun sekitar 60% (±0,4 trade/hari vs ±1/hari), volatil-1 tanpa trade sama sekali. Sideways membaik (+0,5R vs −4,5/−2,4R) karena jam yang trennya tidak searah dilewati. Total R kedua varian praktis sama (+0,6 vs −0,6R untuk 2 seed).
