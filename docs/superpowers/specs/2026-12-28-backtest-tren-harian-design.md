# Backtest tren harian gabungan (TREN-1D) tanpa AI

Status: Selesai (2026-12-28, `68f9a4a..cf3495a`; **kedua varian tidak lolos**)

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

## 9. Hasil (dijalankan sekali, 2026-12-28)

Kode di-commit dan diperiksa terpisah sebelum dijalankan. Pemeriksa membuat simulasi kedua dan mencocokkannya di 600 jalur harga buatan; tidak ada bug yang mengubah hasil.

| | LONG | LONG+SHORT | Kontrol tanpa sinyal | Beli dan tahan |
|---|---|---|---|---|
| Uji A (25 Nov 2017 – 2019): total / Sharpe / DD | +55,9% / 1,23 / 24,6% | +53,5% / 0,99 / 27,9% | +11,8% / 0,32 / 47,8% | −11,8% / 0,33 / 83,2% |
| Uji B (2020 – 2023) | +67,1% / 0,80 / **27,5%** | +35,5% / **0,46** / **39,7%** | +112,9% / 0,79 / 47,6% | +487,4% / 1,00 / 76,7% |
| Uji C (2024 – Nov 2026) | +16,4% / **0,41** / 19,4% | +5,1% / **0,18** / **27,6%** | +1,3% / 0,16 / 45,2% | +40,5% / 0,48 / 53,0% |
| Seluruh periode | +203,9% / 0,79 / 27,5% | +120,5% / 0,52 / 39,7% | +141,9% / 0,48 / 47,8% | +630,7% / 0,67 / 83,2% |
| Per tahun, seluruh periode | +13,1% | +9,2% | +10,3% | +24,7% |

Tebal = melanggar syarat Sharpe 0,7 atau DD 25%.

| Tahun | 2017* | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026** |
|---|---|---|---|---|---|---|---|---|---|---|
| LONG | +16,7% | −13,9% | +55,2% | +66,3% | +3,2% | −13,0% | +11,9% | +32,9% | −6,0% | −6,6% |
| LONG+SHORT | +16,7% | −5,4% | +39,2% | +63,3% | −2,9% | −5,7% | −8,7% | +18,4% | −14,1% | +3,5% |

\* sejak 25 Nov. \** sampai Nov.

- **LONG gagal di 2 syarat:** Sharpe Uji C 0,41 (minimal 0,7) dan DD Uji B 27,5% (maksimal 25%). Syarat lain lolos: untung di ketiga periode, selalu di atas kontrol, tetangga N 0,76 dan 0,73.
- **LONG+SHORT gagal di 7 pemeriksaan**, termasuk kalah dari kontrol di Uji B.
- **Sisi short rugi:** −29,9% dari saldo awal di seluruh periode, setelah menerima funding bersih 2,9%. Short memperkecil rugi di tahun turun 2018 dan 2022, tetapi menggerus hasil di 2019, 2021, 2023, 2024, dan 2025.
- **Dibanding T1-LONG** (bulanan, 2020 – Nov 2025, risiko 1%): Sharpe LONG 0,66, LONG+SHORT 0,34, T1-LONG 0,72. Korelasi LONG dengan T1-LONG 0,60, jadi sebagian besar menangkap gerakan yang sama.
- **Keunggulan melemah:** Sharpe LONG turun dari 1,23 ke 0,80 lalu 0,41. 2025 dan 2026 sama-sama rugi.

Kesimpulan: tidak diusulkan ke akun paper dan tidak disetel ulang di data ini. Sinyal trennya memang mengurangi penurunan saldo dibanding memegang BTC terus, tetapi belum cukup kuat di data terbaru.

Mengulang: `.venv/bin/python -m bot.backtest trend-daily`. Data spot: 29 file bulanan `BTCUSDT-1d` dari `data.binance.vision/data/spot/monthly/klines` di `data/spot/BTCUSDT-1d/`. Folder hasil: `data/backtest/20261228-081414-trend-daily`. Keduanya tidak masuk git.
