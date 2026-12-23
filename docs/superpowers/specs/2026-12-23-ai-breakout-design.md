# Jalur breakout untuk Entry Agent — desain

Status: Selesai (2026-12-23, `952e8cd..e02d852`; tidak lolos replay: −0,046R per trade, di bawah aturan tanpa AI +0,061R; kode hanya di branch `feat/ai-breakout`, tidak di-merge)

## 1. Maksud

23 Des 2026 mulai 03:15 WIB, BTC naik dari ±45.400 ke 49.579 dalam 2 jam. AI tidak ikut: jam 03:00 menjawab NO_TRADE (tren turun), jam 04:00 dan 05:00 tidak dipanggil (4h datar, 1d turun). T1 dan T1-LONG masuk LONG di 48.146 jam 04:51. Pemilik ingin AI cekatan saat harga meledak, termasuk ketika pemilik tidur.

Mematikan filter tren saja tidak cukup: prompt Entry juga mewajibkan tren 4h dan 1d searah, dan AI hanya dicek sejam sekali.

Ini pengecualian dari keputusan 16 Des (tidak menambah mode selama paper test), disetujui pemilik 23 Des dengan syarat replay dulu.

## 2. Tujuan dan batas

- **Tujuan:** AI dipanggil paling lambat ±15 menit setelah lonjakan besar, dan menilai apakah layak diikuti.
- **Bukan tujuan:** mengubah entry tren per jam, prompt Entry sekarang, Position Manager, T1, atau T1-LONG.
- **Gagal walaupun jalan:** AI mengejar setiap lonjakan dan rugi, atau hasil jalur tren memburuk.

## 3. Pendekatan

- **Dipilih: pemicu kode + prompt breakout khusus.** Token hanya terpakai saat ada lonjakan. Kekurangan: prompt baru, butuh replay sendiri.
- Akun paper breakout tanpa AI: murah dan mudah diukur, tetapi bukan AI yang memutuskan.
- Longgarkan filter dan prompt: token naik dan sinyal lemah ikut masuk.

## 4. Aturan pemicu

Dicek setiap candle 15m tutup:

- **LONG:** close − low terendah 4 candle 15m terakhir > 3× ATR, dan close > high tertinggi 96 candle sebelum keempatnya (24 jam). **SHORT** kebalikannya.
- **ATR** = ATR14 1h dari candle 1h yang tutup paling lambat 1 jam lalu, supaya lonjakannya sendiri tidak menaikkan ambang.
- **Satu lonjakan satu panggilan:** setelah AI menjawab, jeda 4 jam (kedua arah), diingat setelah restart. Bila AI gagal menjawab, jeda tidak dipakai dan candle 15m berikutnya boleh mencoba lagi.
- Dilewati bila ada posisi atau order aktif, bot nonaktif, atau Daily Brake aktif. Jeda setelah SL (120 menit) juga berlaku.

## 5. Keputusan AI

- Mode `BREAKOUT`, prompt terpisah; `ENTRY_SYSTEM` tidak berubah satu huruf pun. AI menerima konteks biasa ditambah data lonjakan (arah, besar gerak dalam ATR, level yang ditembus) dan 16 candle 15m terakhir.
- Pertanyaannya: layak diikuti, atau palsu/terlambat? NO_TRADE tetap jawaban yang sah. Tren 4h/1d yang belum searah bukan alasan menolak.
- Hanya boleh searah lonjakan; arah lain ditolak kode (`breakout_mismatch`).
- SL sekitar 2× ATR, TP sekitar 3R (arahan prompt). Risk Guard, risiko 1%, dan batas lama posisi tidak berubah.
- Trade berkategori `BREAKOUT`: muncul di Telegram, Audit, dan Performa sebagai baris sendiri.

## 6. Setting

- `breakout_enabled` (default **mati**, ada di halaman Setting). Merge tidak mengubah bot live sampai pemilik menyalakannya. Rollback = matikan.
- `trend_entry_enabled` (default nyala, tidak ditampilkan di halaman): dimatikan hanya di replay khusus breakout supaya hemat token.

## 7. Bukti awal (tanpa AI)

Skrip sementara, data Binance, aturan §4, SL 2× ATR, TP 3R, maks 24 jam, 2024–Nov 2025:

| | Trade | R/trade, fee simulasi | R/trade, fee API MEXC |
|---|---|---|---|
| Semua lonjakan | 198 | +0,17 | +0,04 |
| Yang ditahan filter tren sekarang | 129 | +0,01 | −0,12 |
| 22 jendela bulanan (§8) | 105 | +0,08 | −0,04 |

- Aturan dipilih dari 30 variasi yang juga melihat data 2024–2025, jadi angkanya cenderung terlalu bagus.
- Lonjakan yang selama ini dilewatkan rata-rata **impas**. Jalur ini baru berguna bila AI bisa memilih lonjakan yang bagus; itulah yang diuji replay.
- Pemicu menyala 23 Des 03:30 WIB di ±46.587 (dicek lagi dengan kode bot dan candle MEXC).
- Angka resmi pembanding memakai `python -m bot.replay breakout-ref`, yang melewati sinyal saat posisi terbuka seperti bot: 107 trade, **+0,061R** dan drawdown 13,8R pada biaya 0,08%; −0,062R dan 20,4R pada 0,20%.

## 8. Uji replay

**A. Khusus breakout:** 22 jendela 14 hari, mulai tanggal 1 setiap bulan Jan 2024–Okt 2025 (tidak dipilih berdasarkan hasil), `trend_entry_enabled` mati. ±105 lonjakan. Pembanding: aturan tanpa AI pada sinyal yang sama.
**B. Gabungan:** 4 jendela standar, 2 seed, kedua jalur nyala, dibanding `trend-skip` (+0,103 / −0,070R, DD 3,0 / 3,8R). Hanya ±19 lonjakan, jadi B memeriksa gangguan pada jalur tren, bukan kualitas breakout.

A dijalankan 1 seed dulu; seed kedua dan B hanya bila seed pertama lolos.

**Lolos bila semua terpenuhi:**

1. A: rata-rata R kedua seed > 0 dan lebih baik dari pembanding tanpa AI.
2. A: minimal 30 trade BREAKOUT per seed, drawdown ≤ 10R.
3. B: rata-rata R gabungan 2 seed tidak lebih buruk dari +0,015 − 0,09 = −0,075R, dan drawdown ≤ 8R.

Batas uji: simpangan ±1,65R per trade, jadi dengan 60–100 trade ketidakpastiannya ±0,2R. Replay bisa membuang ide yang buruk, tetapi tidak bisa membuktikan keuntungan kecil. Lolos berarti layak masuk paper, bukan terbukti untung.

## 9. Diserahkan ke pelaksana

Susunan fungsi, teks persis prompt di luar poin §5, dan tata letak laporan.

## 10. Hasil replay (2026-12-23)

Uji A seed 1, commit `1b82fa4`, model `qwen/qwen3.5-397b-a17b`, 22 jendela bulanan, dibagi 3 proses paralel dengan seed yang sama (`data/replay/20261223-061524-breakout-a-s1-p1..p3`, tidak masuk git). 767 panggilan, 5,5 juta token prompt, 43 menit, tanpa kegagalan LLM.

| | AI breakout | Aturan tanpa AI |
|---|---|---|
| Trade | 97 | 107 |
| Rata-rata R | **−0,046** (±0,10) | +0,061 |
| Total R | −4,5 | +6,6 |
| Drawdown | 13,6R | 13,8R |

| Kriteria | Hasil |
|---|---|
| A: rata-rata R > 0 dan lebih baik dari tanpa AI | **Gagal** |
| A: minimal 30 trade | Lolos (97) |
| A: drawdown ≤ 10R | **Gagal** (13,6R) |

Seed kedua dan uji B tidak dijalankan, sesuai §8.

**Sebabnya:**

- **AI tidak memilah.** Dari 107 lonjakan, AI mencoba masuk di 98 (1 ditolak Risk Guard) dan menolak 9. Yang diambil bernilai +0,073R dengan aturan tetap, yang dilewati −0,056R; hanya 10 lonjakan, jadi bukan bukti kemampuan memilah.
- **Posisi ditutup terlalu cepat.** Position Manager menutup 63 dari 97 trade dengan CLOSE_NOW: total −37,2R, sedangkan bila dibiarkan −30,3R. Seluruh campur tangannya berselisih −8,7R dari hold. Tanpa itu pun rata-ratanya hanya sekitar +0,04R, masih di bawah aturan tanpa AI.
- LONG −0,141R (56 trade), SHORT +0,084R (41 trade); terlalu sedikit untuk memilih satu arah.

Selisih AI dengan aturan tetap di 97 trade yang sama: −0,12R dengan ketidakpastian ±0,11R. Jadi belum terbukti AI lebih buruk, tetapi tidak ada tanda AI menambah nilai.

**Keputusan (pemilik, 23 Des):** jalur ini tidak dinyalakan. Hanya catatannya yang masuk `main`; kode hanya di branch `feat/ai-breakout`, tidak di-merge.
