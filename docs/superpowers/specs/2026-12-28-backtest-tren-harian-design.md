# Backtest tren harian gabungan (TREN-1D) tanpa AI

Status: Draft (2026-12-28; menunggu persetujuan pemilik, belum ada kode dan belum ada hasil yang dilihat)

## 1. Maksud

Menguji apakah gabungan beberapa breakout harian BTC layak menjadi kandidat strategi berikutnya. Strategi yang pernah untung di uji kita (T1, T1-LONG) sama-sama mengikuti tren dengan hold panjang.

Riset saja. Bot live, paper test, VPS, dan kuota NanoGPT tidak tersentuh.

**Bukan tujuan:** strategi hold 4 sampai 5 jam. Posisi di sini bertahan berhari-hari sampai berminggu-minggu.

## 2. Aturan (dikunci, tanpa pencarian parameter)

- **Dua varian, aturan lain sama** (permintaan pemilik 28 Des, ditambahkan sebelum ada hasil):
  - **LONG:** sinyal hanya bernilai 1 (naik) atau 0.
  - **LONG+SHORT:** sinyal bernilai 1 (naik), −1 (turun), atau 0.
- **Tiga sinyal:** N = 20, 50, dan 100 hari. Sinyal naik menyala saat close harian di atas high tertinggi N hari sebelumnya, dan mati saat close di bawah low terendah N/2 hari sebelumnya. Sinyal turun kebalikannya: menyala saat close di bawah low terendah N hari, mati saat close di atas high tertinggi N/2 hari.
- **Ukuran posisi:** (jumlah nilai ketiga sinyal ÷ 3) × faktor volatilitas. Nilai negatif berarti short; sinyal yang berlawanan saling mengurangi. Faktor = 25% ÷ volatilitas tahunan dari 30 hari terakhir, paling besar 1. Jadi posisi tidak pernah melebihi saldo (tanpa leverage).
- **Waktu:** dihitung saat candle harian tutup (07:00 WIB), dieksekusi di harga pembukaan hari berikutnya. Ukuran hanya diubah bila sinyal berubah atau selisihnya lebih dari 10% saldo, supaya fee tidak habis untuk penyesuaian kecil.
- **Tidak ada SL harga tetap.** Jalan keluarnya adalah sinyal yang mati. Bila nanti dibawa ke bot, SL di bursa perlu dirancang tersendiri.
- **Biaya:** taker 0,08% + slippage 0,02% per sisi (fee API MEXC, sama dengan uji alt dan scalp), funding historis.

## 3. Data

| Periode | Sumber | Peran |
|---|---|---|
| Agu 2017 – Des 2019 | Candle harian spot BTCUSDT dari arsip publik `data.binance.vision` (**perlu diunduh**, 29 file bulanan kecil) | **Uji A:** belum pernah dipakai untuk menguji strategi di repo ini. Funding belum ada, dianggap 0,01% per 8 jam |
| 2020 – 2023 | `data/binance` | Uji B: sudah sering dipakai |
| 2024 – Nov 2026 | `data/binance`, lalu `data/alt` untuk Des 2025 – Nov 2026 | Uji C: sudah pernah dipakai untuk T1 dan T1-LONG |

Setiap periode memakai candle sebelumnya sebagai pemanasan. Uji A dimulai setelah 100 hari pertama.

## 4. Pembanding

1. **Beli dan tahan** BTC.
2. **Kontrol tanpa sinyal:** ukuran posisi dan biaya sama, tetapi ketiga sinyal selalu naik. Ini memisahkan manfaat sinyal dari manfaat pengaturan ukuran.
3. **T1-LONG** (2020 ke atas), risiko 1% per trade, fee yang sama. Yang dilihat: Sharpe bulanan dan korelasi hasil bulanannya. Hanya dilaporkan, bukan syarat lolos.

## 5. Syarat lolos (dikunci sebelum hasil dilihat)

Kriteria lama (PF dan minimal 100 trade OOS) tidak cocok karena posisi ini berubah ukuran bertahap dan jarang. Penggantinya, semua harus terpenuhi, dinilai terpisah untuk tiap varian:

| Syarat | Batas |
|---|---|
| Hasil bersih setelah biaya | Positif di Uji A, B, dan C |
| Sharpe harian (365 hari) | Minimal 0,7 di Uji B dan C |
| Dibanding kontrol tanpa sinyal | Sharpe lebih tinggi di ketiga periode |
| Penurunan saldo terbesar | Paling besar 25%, di setiap periode |
| Tahan terhadap pilihan angka | Sharpe seluruh periode minimal 0,5 untuk N = 15/40/80 dan N = 30/70/150. Keduanya hanya pemeriksaan, tidak boleh dipilih sebagai pengganti |
| Per tahun | Tidak ada tahun yang rugi lebih dari 15% |

**Bila kedua varian lolos:** LONG+SHORT dipilih hanya bila Sharpe-nya lebih tinggi dari LONG di Uji A dan di seluruh periode. Selain itu dipilih LONG, karena lebih sederhana. Hasil sisi short juga dilaporkan sendiri (untung rugi dan biayanya).

Bila gagal: dicatat di `docs/ringkasan-bot.md` §9 dan tidak disetel ulang di data ini. Bila lolos: hasilnya dibawa ke pemilik dulu. Akun paper baru butuh spec sendiri.

## 6. Pendekatan yang dipertimbangkan

| Pendekatan | Untung | Rugi |
|---|---|---|
| **A. Modul kecil `bot/backtest/trend_daily.py` dengan simulasi harian (diusulkan)** | Sederhana, mudah diperiksa, mesin lama tidak disentuh | Perlu test sendiri |
| B. Masuk ke `engine.py` dan `SimBroker` | Satu mesin | Mesin itu mengenal satu posisi dengan SL dan TP, bukan ukuran yang berubah. Berisiko mengubah hasil lama |

## 7. Pemeriksaan

- Test: sinyal menyala dan mati di candle yang benar, tidak memakai data masa depan, batas ukuran 1×, serta fee dan funding dihitung tangan untuk kasus kecil.
- Aturan dan kode di-commit **sebelum** backtest dijalankan. Backtest dijalankan sekali.
- Review terpisah atas kode simulasi sebelum hasilnya disimpulkan.

## 8. Batasan yang sudah diketahui

- BTC naik jauh selama 2017 – 2026, sehingga varian LONG terbantu dan sisi short dirugikan. Kontrol tanpa sinyal dipakai untuk melihat ini, tetapi tidak menghapusnya.
- Ide ini dipilih setelah tahu T1-LONG berhasil di 2020 – 2025, jadi Uji B dan C tidak sepenuhnya bersih. Uji A yang paling jujur, tetapi pendek (sekitar 2 tahun) dan memakai harga spot.
- Menguji dua varian menambah peluang salah satunya lolos karena kebetulan. Karena itu aturan pemilihannya dikunci di §5.
- Perubahan posisi sedikit, sehingga hasil bagus pun tetap bukti yang lemah.
