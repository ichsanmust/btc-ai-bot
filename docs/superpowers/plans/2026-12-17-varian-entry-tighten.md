# Varian gabungan entry-tighten — Implementation Plan

Status: Selesai (2026-12-17, kode `689734b..1e9f66e`; replay varian lolos kriteria; merge `13946a9`, aktif di lokal sejak 17 Des 17:07 WIB)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Entry AI lebih selektif lewat prompt, dan TIGHTEN_SL rutin hanya saat posisi ≥ +1R dengan kunci > +0,5R. Lalu ukur dengan replay 2 seed dibanding patokan `prompt-v1`.

**Architecture:** Tiga perubahan kecil di kode bot asli: Risk Guard (`check_tighten_sl`), AIRunner (`_routine_tighten_range` dan teks prompt Position Manager), dan prompt Entry. Replay memakai mesin bot asli, jadi varian diukur cukup dengan menjalankan `python -m bot.replay` dari branch ini.

**Tech Stack:** Python 3.13, pytest, CLI replay `bot/replay`.

**Spec:** `docs/superpowers/specs/2026-12-17-varian-entry-tighten-design.md`

## Global Constraints

- Branch: `feat/varian-entry-tighten`. Jangan commit ke `main`.
- Format JSON jawaban Entry dan Position Manager tidak berubah. `_RULES` tidak berubah.
- TIGHTEN_SL darurat (`emergency=True`, pemicu selain HOUR_CLOSE) tidak berubah.
- Angka: R berjalan minimal `1.0`, kunci SL rutin harus `> 0.5`R (sebelumnya `0.25`).
- Test tidak memanggil LLM asli. Replay tidak menyentuh MySQL live, Telegram, atau port web.
- Commit diakhiri `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- `.venv/bin/pytest` lulus semua sebelum replay dan sebelum minta merge.

## Review Focus

1. **Batas R berjalan tepat +1,0R.** R berjalan persis 1.0 harus diterima; 0.99 ditolak `r_too_low`.
2. **SHORT dihitung dengan tanda yang benar.** R berjalan SHORT = (entry − harga) / risk. Rentang SHORT null di bawah +1R.
3. **Darurat tidak ikut tertolak.** `emergency=True` dengan R berjalan 0,2 tetap boleh (selama aturan lain lolos).
4. **Rentang di prompt dan pemeriksaan kode selaras.** Harga apa pun di dalam `routine_tighten_sl_range` lolos `check_tighten_sl(..., emergency=False)`.
5. **Teks lama "+0.25R" tidak tersisa** di prompt, `guard_text`, atau docstring.

---

### Task 1: Risk Guard — syarat R berjalan dan kunci +0,5R

Tingkat: sulit · Model: opus

**Files:**
- Modify: `bot/risk_guard.py`, `bot/guard_text.py`
- Test: `tests/test_risk_guard.py`, `tests/test_guard_text.py`, `tests/test_notifier.py` (bila teks berubah)

**Interfaces:**
- Produces: konstanta `BEP_MIN_R = 0.5` dan `ROUTINE_TIGHTEN_MIN_R = 1.0` di `bot/risk_guard.py`, dipakai Task 2. Kode penolakan baru `"r_too_low"` dengan detail `{"r_now": float, "min_r": 1.0}`.

- [ ] **Step 1: Tulis test yang gagal** di `tests/test_risk_guard.py`:
  - `test_routine_tighten_needs_r_now_1`:
    - LONG entry 100_000, sl_initial 99_000, harga 100_990 (R 0,99) → `"r_too_low"` dengan `d == {"r_now": approx(0.99), "min_r": 1.0}`;
    - harga 101_000 (R 1,0) dengan new_sl 100_600 → `None`.
  - `test_routine_tighten_short_r_now`: SHORT entry 100_000, sl_initial 101_000, harga 99_010 → `"r_too_low"`.
  - `test_routine_lock_must_exceed_half_r`: LONG harga 101_500, new_sl 100_500 (kunci 0,5) → `"bep_zone"` dengan `min_r == 0.5`; new_sl 100_510 → `None`.
  - `test_emergency_tighten_ignores_r_now`: LONG harga 100_200, new_sl 99_500, `emergency=True` → `None`.
  - Perbarui test lama yang memakai `min_r: 0.25` atau harga di bawah +1R menjadi angka baru.
- [ ] **Step 2:** `.venv/bin/pytest tests/test_risk_guard.py -q` → test baru FAIL.
- [ ] **Step 3: Implementasi.**
  - Di `check_tighten_sl`, dalam blok `if not emergency:`, sebelum cek `bep_zone`: `r_now = _r_multiple(side, entry, sl_initial, price)`. Bila `r_now < ROUTINE_TIGHTEN_MIN_R`, kembalikan `"r_too_low"`.
  - Set `BEP_MIN_R = 0.5`.
  - `guard_text.py`:
    - `"r_too_low"` di `GUARD_REASON_ID`: "pada cek rutin, SL baru boleh diperketat setelah posisi minimal +1.0R";
    - formatter detail mengikuti gaya `_bep`: "Posisi baru {r_now}R, minimal +1.00R pada cek rutin";
    - teks `bep_zone` menjadi "> +0.5R".
- [ ] **Step 4:** `.venv/bin/pytest tests/test_risk_guard.py tests/test_guard_text.py tests/test_notifier.py -q` → PASS (termasuk `test_all_codes_explained` dan `test_every_detail_code_is_covered_and_ends_with_code`).
- [ ] **Step 5:** Commit `feat(guard): TIGHTEN_SL rutin hanya saat posisi >= +1R dan kunci > +0.5R`.

### Task 2: AIRunner — rentang tighten rutin dan teks prompt Position Manager

Tingkat: sulit · Model: opus

**Files:**
- Modify: `bot/engine/ai_runner.py` (`_routine_tighten_range`), `bot/ai/prompts.py` (`MANAGE_SYSTEM`)
- Test: `tests/test_ai_runner.py`, `tests/test_prompts.py`

**Interfaces:**
- Consumes: `BEP_MIN_R`, `ROUTINE_TIGHTEN_MIN_R` dari Task 1.
- Produces: `routine_tighten_sl_range` bernilai `None` bila R berjalan < `ROUTINE_TIGHTEN_MIN_R`; batas dekat entry = entry ± `(BEP_MIN_R + 0.01) × risk`.

- [ ] **Step 1: Tulis test yang gagal.**
  - `tests/test_ai_runner.py`:
    - perbarui `test_position_carries_routine_tighten_sl_range` ke angka baru;
    - tambah kasus: LONG di +0,9R → `None`, di +1,2R → `[lo, hi]` dengan `lo == round(entry + 0.51 × risk, 1)`; SHORT simetris;
    - tambah `test_routine_range_always_passes_guard`: untuk beberapa harga ≥ +1R, `lo` dan `hi` lolos `check_tighten_sl(..., emergency=False)`.
  - Perbarui test `bep_zone` (baris sekitar 215 dan 541) supaya skenarionya tetap menghasilkan `bep_zone`: harga ≥ +1R dan kunci ≤ 0,5R.
  - `tests/test_prompts.py`: `test_manage_prompt_states_routine_tighten_rule`, yaitu `MANAGE_SYSTEM` memuat "+1.0R" dan "+0.5R" dan tidak memuat "0.25R".
- [ ] **Step 2:** `.venv/bin/pytest tests/test_ai_runner.py tests/test_prompts.py -q` → FAIL.
- [ ] **Step 3: Implementasi.**
  - `_routine_tighten_range` menghitung R berjalan dengan cara yang sama seperti Risk Guard (entry = `fill_price`, risk = `|fill − sl_initial|`). Bila di bawah `ROUTINE_TIGHTEN_MIN_R`, kembalikan `None`. Ganti `0.26` dengan `BEP_MIN_R + 0.01`; batas jarak ATR `0.31` tetap. Perbarui docstring.
  - Kalimat TIGHTEN_SL di `MANAGE_SYSTEM`: "Pada pemicu rutin (HOUR_CLOSE), TIGHTEN_SL hanya boleh bila posisi sudah minimal +1.0R dan SL baru mengunci lebih dari +0.5R: wajib pilih new_stop_loss di dalam `routine_tighten_sl_range` …". Sisanya tetap.
- [ ] **Step 4:** `.venv/bin/pytest -q` → semua PASS.
- [ ] **Step 5:** Commit `feat(pm): rentang tighten rutin ikut aturan +1R / +0.5R`.

### Task 3: Prompt Entry selektif

Tingkat: sulit · Model: opus

**Files:**
- Modify: `bot/ai/prompts.py` (`ENTRY_SYSTEM`)
- Test: `tests/test_prompts.py`

**Interfaces:** tidak ada yang baru. `build_entry_prompt` tetap sama; arahan baru masuk ke `ENTRY_SYSTEM`, jadi ikut terpakai di mode ENTRY dan REENTRY.

- [ ] **Step 1: Tulis test yang gagal** `test_entry_prompt_is_selective`. `ENTRY_SYSTEM` memuat:
  - "NO_TRADE adalah jawaban bawaan";
  - `ema20_4h`, `ema50_4h`, `candles_1d`;
  - "1–2 trade per hari";
  - "REENTRY".

  Format JSON `{"action": "LONG|SHORT|NO_TRADE"` tetap ada.
- [ ] **Step 2:** `.venv/bin/pytest tests/test_prompts.py -q` → FAIL.
- [ ] **Step 3: Implementasi.** Tambahkan teks ini persis setelah kalimat "Tugas: …" dan sebelum format jawaban:

```
Seleksi entry: NO_TRADE adalah jawaban bawaan; pilih LONG atau SHORT hanya bila SEMUA syarat ini terpenuhi.
(1) Tren 4h searah: untuk LONG harga di atas ema20_4h dan ema20_4h di atas ema50_4h; untuk SHORT kebalikannya.
(2) Tren 1d searah: pada `candles_1d`, high dan low beberapa hari terakhir naik untuk LONG, turun untuk SHORT.
Bila tren 4h dan 1d berbeda arah atau datar, jawab NO_TRADE.
(3) Ada level jelas sebagai dasar entry dan SL (`levels`, swing high/low, atau EMA).
Sasaran 1–2 trade per hari; lebih baik melewatkan setup yang meragukan daripada masuk.
Syarat ini juga berlaku di mode REENTRY.
```

  Teks ditulis sebagai string Python satu paragraf, dengan baris diakhiri spasi, bukan newline, mengikuti gaya `_RULES`.
- [ ] **Step 4:** `.venv/bin/pytest -q` → semua PASS.
- [ ] **Step 5:** Commit `feat(entry): prompt Entry selektif (tren 4h+1d searah, 1-2 trade/hari)`.

### Task 4: Replay 2 seed dan compare

Tingkat: sedang · Model: controller (butuh NanoGPT asli; minta OK kuota dulu)

- [ ] **Step 1:** Pastikan `git status` bersih (meta replay mencatat commit dan `dirty`).
- [ ] **Step 2:** Jalankan di background, berurutan atau paralel: `caffeinate -i .venv/bin/python -m bot.replay run --label entry-tighten-s<1|2> --seed <1|2> --max-calls 2500 --yes`.
- [ ] **Step 3:** Jalankan `python -m bot.replay compare data/replay/20261217-090132-prompt-v1-s1 <run-s1>` dan hal yang sama untuk s2.
- [ ] **Step 4:** Ringkas untuk pemilik:
  - rata-rata R AI per jendela dan total, dibanding patokan (−0,154 / −0,067);
  - jumlah trade dan win rate;
  - selisih "aktual dibanding tahan" untuk TIGHTEN_SL (patokan −9R);
  - hold R (patokan −19R / −13R);
  - max drawdown;
  - jumlah FAILED;
  - penolakan `r_too_low`;
  - token.

  Nilai dengan kriteria menang di spec §4.

### Task 5: Dokumen

Tingkat: gampang · Model: haiku (dikerjakan langsung)

- [ ] `docs/CHANGELOG.md`: satu baris di kelompok Fitur 2026-12-17 dengan rentang commit dan hasil replay. Deploy: belum (menunggu keputusan pemilik).
- [ ] Bagian "Hasil" di plan ini dan status di tabel `docs/superpowers/README.md`.
- [ ] Memory `replay-langkah-berikutnya` diperbarui dengan hasil varian.

## Hasil

Replay 2 seed di commit `1e9f66e` (run `data/replay/20261217-143135-entry-tighten-s1` dan `20261217-143138-entry-tighten-s2`, 0 FAILED, 1.515 / 1.414 panggilan, ±10,6 / ±9,6 juta token prompt). Pembanding: patokan `prompt-v1` s1/s2.

| | Patokan s1 / s2 | Varian s1 / s2 |
|---|---|---|
| Trade AI | 224 / 224 | 57 / 52 |
| Rata-rata R/trade | −0,154 / −0,067 | −0,035 / +0,027 |
| Total R | −34,5 / −14,9 | −2,0 / +1,4 |
| Win rate | 41,1% / 42,9% | 35,1% / 42,3% |
| Max drawdown (R) | 40,0 / 28,6 | 8,4 / 6,9 |
| TIGHTEN_SL aktual vs hold | ±−9R | +2,3R / +6,2R (12 / 13 kali) |
| CLOSE_NOW aktual vs hold | ±netral | −3,8R / −3,1R (35 / 25 kali) |

Per jendela (rata-rata R s1 / s2): naik −0,10 / +0,02, turun +0,31 / +0,26, sideways −0,28 / −0,19, volatil +0,09 / +0,02.

Kriteria spec §4: rata-rata dua seed −0,004R vs patokan −0,11R, naik +0,106R (> 0,09R) — lolos tipis. Max drawdown jauh lebih kecil — lolos. Penolakan `r_too_low`: 0.

Catatan: sampel kecil (±55 trade/seed), masih di bawah T1 (+0,385R); sideways tetap negatif; CLOSE_NOW kini sedikit merugikan dibanding hold.

