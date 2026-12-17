# Varian Entry selektif dan TIGHTEN_SL lebih jarang — desain

Status: Disetujui (2026-12-17)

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
| Uji | dua varian terpisah · satu varian gabungan | **satu varian gabungan** (pilihan pemilik, 2026-12-17): token sekitar separuhnya, dan laporan replay tetap memisahkan efek TIGHTEN_SL (tabel Position Manager dibanding tahan posisi) dari kualitas entry (R bila ditahan) |

## 3. Varian gabungan `entry-tighten`

Kedua perubahan di bawah ini masuk satu branch dan diuji bersama.

### Bagian 1: Entry selektif (prompt Entry)

Arahan baru ditambahkan di `ENTRY_SYSTEM` (`bot/ai/prompts.py`). Isinya:

- NO_TRADE adalah pilihan bawaan. Entry hanya bila semua syarat terpenuhi.
- Tren 4h dan 1d searah dengan arah entry:
  - 4h dibaca dari `ema20_4h`/`ema50_4h` dan posisi harga;
  - 1d dibaca dari struktur `candles_1d` (high dan low yang naik atau turun).
  - Bila keduanya berbeda arah atau datar, pilih NO_TRADE.
- Ada level yang jelas (`levels`, swing high/low, EMA) sebagai dasar entry dan SL.
- Sasarannya sekitar 1–2 trade per hari. Lebih baik melewatkan setup yang ragu.
- Mode REENTRY memakai syarat yang sama.

Format jawaban dan `_RULES` tidak berubah.

### Bagian 2: TIGHTEN_SL rutin lebih jarang (kode)

TIGHTEN_SL pada pemicu rutin (HOUR_CLOSE) hanya diterima bila kedua syarat ini terpenuhi:

- R berjalan ≥ +1,0R;
- SL baru mengunci > +0,5R. Ambang lama +0,25R; `BEP_MIN_R` di `bot/risk_guard.py`.

Perubahan pendukung:

- `routine_tighten_sl_range` (`_routine_tighten_range` di `bot/engine/ai_runner.py`) bernilai null bila R berjalan < +1,0R, dan batas bawahnya ikut mengunci +0,5R. Prompt yang sudah ada otomatis melarang TIGHTEN_SL saat nilainya null.
- Teks "+0.25R" di `MANAGE_SYSTEM` disamakan menjadi aturan baru, supaya prompt tidak bertentangan dengan kode.
- Alasan penolakan baru, misalnya `r_too_low`, dicatat seperti penolakan Risk Guard lain.
- TIGHTEN_SL darurat (pemicu selain HOUR_CLOSE) tidak berubah.

## 4. Cara uji

- Varian dikerjakan di branch `feat/varian-entry-tighten` dan di-replay dari sana: `python -m bot.replay run --label entry-tighten-s<seed> --seed <1|2> --max-calls 2500 --yes`.
- Biaya: 2 seed, paling banyak sekitar 2.900 panggilan dan 20 juta token. Kemungkinan lebih sedikit, karena trade yang lebih jarang mengurangi panggilan Position Manager.
- Bandingkan per seed dengan patokan: `python -m bot.replay compare <patokan-sN> <entry-tighten-sN>`.

**Kriteria menang:**
- rata-rata R per trade dari 2 seed naik lebih dari 0,09R dibanding rata-rata patokan (−0,11R);
- total max drawdown (R) tidak lebih buruk.

**Membaca efek masing-masing:**
- TIGHTEN_SL: selisih "aktual dibanding tahan" untuk TIGHTEN_SL, patokan sekitar −9R per seed.
- Entry: R total bila semua posisi ditahan (hold R), patokan sekitar −19R dan −13R, ditambah jumlah trade dan win rate.
- Kalau hasil total tidak naik, bagian yang gagal dicari dari dua angka ini sebelum memutuskan run tambahan.

Bila menang, varian diusulkan masuk bot live (merge setelah pemilik setuju).

## 5. Batasan

- Bot live tidak berubah sampai ada varian yang menang dan pemilik menyetujui merge.
- Bukan mode trading baru (sesuai fokus paper test sejak 2026-12-16), hanya penyetelan Entry dan Position Manager yang sudah ada.
- Test tidak memanggil LLM asli. Replay tidak menyentuh MySQL live, Telegram, atau port web.
- Perubahan prompt dan Risk Guard termasuk task sulit (model opus).

## 6. Diserahkan ke pembuat

Susunan kalimat persis di prompt Entry dan nama alasan penolakan TIGHTEN_SL. Syaratnya: tidak mengubah format JSON jawaban, dan test yang ada tetap lulus.
