# Varian Entry selektif dan TIGHTEN_SL lebih jarang — desain

Status: Draft

## 1. Maksud

Run patokan `prompt-v1` (2026-12-17, 2 seed, 4 jendela) menunjukkan AI rugi tipis: −0,154R dan −0,067R per trade dari 224 trade per seed, win rate 41–43%. T1 mencatat +0,385R dari 9 trade. Dua sumber kerugian yang terlihat di kedua seed:

- **Entry terlalu banyak dan kualitasnya rendah.** Sekitar 4 trade per hari. Tanpa Position Manager pun hasilnya tetap negatif (sekitar −19R dan −13R).
- **TIGHTEN_SL merugikan** sekitar −9R per seed dibanding membiarkan SL di tempatnya.

Tujuannya menaikkan rata-rata R per trade, bukan jumlah trade.

## 2. Pendekatan

| Bagian | Pilihan | Dipilih |
|---|---|---|
| Entry | A. arahan di prompt · B. setting saja (`max_entries_per_day`, `min_rr`) · C. filter tren di kode | **A** (pilihan pemilik): masalahnya kualitas entry, sedangkan B hanya memotong trade yang datang belakangan dan C menambah aturan kaku |
| TIGHTEN_SL | aturan di kode · arahan di prompt · matikan TIGHTEN_SL rutin | **aturan di kode** (usulan Claude): pasti dipatuhi, dan TIGHTEN_SL darurat tetap ada |
| Uji | satu run gabungan · dua varian terpisah | **dua varian terpisah** (pilihan pemilik): efek masing-masing bisa dibedakan |

## 3. Varian

### V1 `entry-selektif`: hanya prompt Entry yang berubah

Arahan baru ditambahkan di `ENTRY_SYSTEM` (`bot/ai/prompts.py`). Isinya:

- NO_TRADE adalah pilihan bawaan. Entry hanya bila semua syarat terpenuhi.
- Tren 4h dan 1d searah dengan arah entry:
  - 4h dibaca dari `ema20_4h`/`ema50_4h` dan posisi harga;
  - 1d dibaca dari struktur `candles_1d` (high dan low yang naik atau turun).
  - Bila keduanya berbeda arah atau datar, pilih NO_TRADE.
- Ada level yang jelas (`levels`, swing high/low, EMA) sebagai dasar entry dan SL.
- Sasarannya sekitar 1–2 trade per hari. Lebih baik melewatkan setup yang ragu.
- Mode REENTRY memakai syarat yang sama.

Format jawaban, `_RULES`, prompt Position Manager, dan kode lain tidak berubah.

### V2 `tighten-ambang`: hanya aturan TIGHTEN_SL rutin yang berubah

TIGHTEN_SL pada pemicu rutin (HOUR_CLOSE) hanya diterima bila kedua syarat ini terpenuhi:

- R berjalan ≥ +1,0R;
- SL baru mengunci > +0,5R. Ambang lama +0,25R; `BEP_MIN_R` di `bot/risk_guard.py`.

Perubahan pendukung:

- `routine_tighten_sl_range` (`_routine_tighten_range` di `bot/engine/ai_runner.py`) bernilai null bila R berjalan < +1,0R, dan batas bawahnya ikut mengunci +0,5R. Prompt yang sudah ada otomatis melarang TIGHTEN_SL saat nilainya null.
- Teks "+0.25R" di `MANAGE_SYSTEM` disamakan menjadi aturan baru, supaya prompt tidak bertentangan dengan kode.
- Alasan penolakan baru, misalnya `r_too_low`, dicatat seperti penolakan Risk Guard lain.
- TIGHTEN_SL darurat (pemicu selain HOUR_CLOSE) tidak berubah.

## 4. Cara uji

- Setiap varian dikerjakan di branch dan worktree sendiri, dari `main` + spec ini, lalu di-replay dari worktree itu: `python -m bot.replay run --label <varian>-s<seed> --seed <1|2> --max-calls 2500 --yes`.
- Kedua varian berjalan bersamaan, sekitar 5 jam. Total sekitar 5.800 panggilan dan 40 juta token NanoGPT.
- Bandingkan dengan patokan memakai `python -m bot.replay compare <patokan-sN> <varian-sN>` untuk seed yang sama.

**Kriteria menang:**
- rata-rata R per trade dari 2 seed naik lebih dari 0,09R dibanding rata-rata patokan (−0,11R);
- total max drawdown (R) tidak lebih buruk.

Varian yang menang digabung lalu di-replay 2 seed lagi sebelum diusulkan masuk bot live.

## 5. Batasan

- Bot live tidak berubah sampai ada varian yang menang dan pemilik menyetujui merge.
- Bukan mode trading baru (sesuai fokus paper test sejak 2026-12-16), hanya penyetelan Entry dan Position Manager yang sudah ada.
- Test tidak memanggil LLM asli. Replay tidak menyentuh MySQL live, Telegram, atau port web.
- Perubahan prompt dan Risk Guard termasuk task sulit (model opus).

## 6. Diserahkan ke pembuat

Susunan kalimat persis di prompt V1 dan nama alasan penolakan di V2. Syaratnya: tidak mengubah format JSON jawaban, dan test yang ada tetap lulus.
