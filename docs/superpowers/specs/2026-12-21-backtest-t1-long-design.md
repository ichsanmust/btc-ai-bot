# T1-LONG (T1 tanpa short) di bot.backtest — desain dan hasil

Status: Selesai (2026-12-21, `38734f2`; lolos 5 dari 6 kriteria, gagal hanya jumlah trade OOS 59 < 100)

## 1. Maksud

Uji scratch 19 Des (saat menguji filter cycle) menemukan bahwa T1 tanpa short jauh lebih baik dari T1 biasa. Pemilik minta itu diuji resmi di `bot.backtest`, dengan mesin, fee, funding, dan kriteria lolos yang sama dengan R1 dan VBO (spec 2026-12-19 §6).

Ini riset saja. Bot live, paper test, dan T1 di akun paper tidak diubah.

## 2. Aturan

Sama persis dengan T1 (`t1_arm` di `bot/engine/t1_baseline.py`): Donchian 55 candle 4h, SL 2× ATR14 4h, TP 5R, maksimal 7 hari, tanpa Daily Brake. Satu-satunya perubahan: tembusan ke bawah channel diabaikan, jadi hanya long yang dibuka. Diimplementasikan sebagai `strategy="T1-LONG"` di `bot/backtest/engine.py`.

**Tidak ada pencarian parameter.** Parameter T1 dikunci dari project lama, jadi IS dan OOS dijalankan sekali dengan parameter yang sama. Satu-satunya pilihan yang diambil dengan melihat data adalah "buang short", dan pilihan itu datang dari uji scratch 19 Des di seluruh periode, termasuk OOS. Jadi OOS di sini **tidak sepenuhnya bersih**.

## 3. Hasil (fee MEXC: taker 0,02% + slippage 0,02%, funding historis)

| | T1-LONG IS | T1-LONG OOS | T1 IS | T1 OOS |
|---|---|---|---|---|
| Trade | 115 | 59 | 211 | 107 |
| Trade per bulan | 2,4 | 2,6 | 4,4 | 4,7 |
| PF | 1,49 | 1,48 | 1,18 | 1,21 |
| R/trade | +0,344 | +0,317 | +0,132 | +0,142 |
| Total R | +39,5 | +18,7 | +27,9 | +15,1 |
| Max drawdown | 11,5R | 7,2R | 17,4R | 15,7R |
| Win rate | 35% | 36% | 30% | 33% |
| Rata-rata hold | 84 jam | 80 jam | 77 jam | 81 jam |

R per tahun T1-LONG: 2020 +18,2 · 2021 +0,6 · 2022 −5,7 · 2023 +26,4 · 2024 +12,5 · 2025 +6,2.

**Sensitivitas fee Binance standar** (taker 0,05%, maker 0,02%): T1-LONG PF 1,45 IS / 1,43 OOS, R/trade +0,321 / +0,289. T1 PF 1,15 / 1,17.

**Kriteria lolos:**

| Kriteria | Hasil |
|---|---|
| PF > 1,2 di IS dan OOS | Lolos (1,49 / 1,48) |
| Minimal 100 trade OOS | **Gagal** (59) |
| Max drawdown OOS ≤ 15R | Lolos (7,2R) |
| R/trade OOS lebih baik dari T1 | Lolos (+0,317 vs +0,142) |
| Minimal 4 dari 6 tahun positif | Lolos (5; 2022 −5,7R) |

**Kekuatan statistik:** simpangan R per trade ±2,2R (TP 5R, win rate 35%), sehingga t-stat rata-rata R hanya 1,63 di IS, 1,15 di OOS, dan 2,0 untuk seluruh 174 trade. Hasil ini menjanjikan, tetapi belum cukup kuat untuk disebut terbukti.

## 4. Kesimpulan

T1-LONG **tidak lolos secara formal**. Kriteria 100 trade OOS mustahil dicapai strategi dengan ±2,6 trade per bulan dalam 23 bulan data OOS. Di semua kriteria lain, hasilnya lebih baik dari T1: R per trade lebih dari 2× dan drawdown separuh, dengan IS dan OOS yang konsisten (PF 1,49 vs 1,48).

Risiko utama:
- Data 2020–2025 didominasi pasar naik BTC. Membuang short menguntungkan di periode ini, tetapi bisa merugi di bear market panjang. 2022 (bear) memang rugi −5,7R.
- Keputusan membuang short diambil setelah melihat seluruh data, jadi OOS tidak sepenuhnya bersih.
- Jumlah trade kecil (t-stat 2,0 untuk seluruh periode).

Langkah yang masuk akal bila pemilik ingin lanjut: jalankan T1-LONG sebagai akun paper ketiga di samping T1. Itu fitur baru dan perlu spec sendiri, serta bertentangan dengan keputusan 16 Des (fokus paper test, tanpa mode baru), jadi diputuskan pemilik.

Folder hasil: `data/backtest/20261221-194952-T1-LONG`, pembanding `20261221-194129-T1`, laporan `compare-20261221-194953.html` (tidak masuk git).

```bash
.venv/bin/python -m bot.backtest run --strategy T1-LONG
```
