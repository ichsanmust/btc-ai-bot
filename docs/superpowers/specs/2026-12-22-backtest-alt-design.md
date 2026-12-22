# Backtest alt coin tanpa AI (T1-LONG multi-koin) — desain

Status: Sedang dikerjakan (disetujui 2026-12-22, arah disetujui di chat; angka bertanda † adalah pilihan penulis dan boleh dikoreksi)

## 1. Maksud

Menguji apakah ide bot alt coin (`docs/ringkasan-bot.md` §8) punya edge **sebelum** membangun modulnya. Pemilik ingin menambah peluang di luar BTC dan nanti mengirim order langsung ke MEXC lewat API.

Pertanyaan yang dijawab:
1. Apakah aturan T1-LONG untung di alt setelah biaya API MEXC?
2. Apakah scanner (filter BTC + kekuatan relatif) benar-benar memperbaiki hasil?

**Bukan sasaran:** akun paper alt, AI, order MEXC, perubahan bot live, pencarian parameter.

**Dianggap gagal walau kodenya jalan:** hasil bagus karena data masa depan bocor atau karena parameter disetel sampai lolos.

## 2. Sumber data (keputusan pemilik, 2026-12-22)

- **Candle historis untuk backtest: Binance**, arsip publik `data.binance.vision` (futures USDT-M, bulanan).
- **Semua yang live (harga, chart, paper, order): MEXC.** Bot sekarang sudah begitu; tidak ada yang diubah di sini.

| Data | Dipakai untuk | Perkiraan ukuran |
|---|---|---|
| Candle 1d semua simbol USDT (930) | memilih koin tiap bulan | 41 MB |
| Candle 4h koin yang pernah terpilih | sinyal, ATR, kekuatan relatif | ≤ 195 MB |
| Candle 5m, hanya bulan terpilih + 1 bulan sesudahnya | eksekusi entry, SL, TP | ± 1 GB |
| Funding koin terpilih | biaya funding | beberapa MB |

Disimpan di `data/alt/` (tidak masuk git). Setiap file dicek dengan checksum resmi. Unduhan dijalankan setelah pemilik setuju ukurannya.

## 3. Pemilihan koin

- Tiap awal bulan (UTC): **30 alt** dengan total volume USDT terbesar dalam 30 candle harian sebelum bulan itu.
- Hanya memakai data sebelum bulan itu. Koin harus sudah punya ≥ 60 candle harian †.
- **Hanya kripto** (keputusan pemilik). Tidak ikut: BTC, stablecoin, indeks, saham, ETF, komoditas, dan valas. 224 simbol non-kripto dikenali dari volume akhir pekan < 0,42× hari kerja dan dari namanya.
- **Koin yang sudah delisting tidak ikut** (keputusan pemilik 2026-12-22, mengganti rancangan awal). Hanya koin yang masih diperdagangkan di Binance di akhir November 2026 yang dipakai; 49 koin keluar, 247 tersisa. Ini juga mengeluarkan koin yang hanya berganti simbol (misalnya MATIC, FTM, EOS, MKR).
  **Konsekuensi:** daftar koin memakai pengetahuan masa depan, jadi hasil cenderung lebih bagus dari kenyataan. Bagian daftar yang terkena: 2020 9%, 2021 17%, 2022 14%, 2023 18%, **2024 6%, 2025 3%**, 2026 1%. IS paling terpengaruh, OOS dan Uji 2026 sedikit.
- Bila data koin terhenti ≥ 24 jam saat posisi terbuka, posisi ditutup di harga terakhir dengan slippage 1% †, dan koin itu butuh 180 candle 4h baru sebelum boleh entry lagi. Candle bervolume 0 dibuang.
- Hasil **tidak** dibatasi ke koin yang sekarang ada di MEXC; hasil untuk koin yang masih ada di MEXC dilaporkan terpisah sebagai informasi.

## 4. Aturan trading

**Entry dan exit = T1-LONG tanpa perubahan** (`t1_arm`): tembus high Donchian 55 candle 4h, SL 2× ATR14 4h, TP 5R, maksimal 7 hari, hanya long.

| Varian | Filter BTC | Pilih koin | Posisi bersamaan | Risiko |
|---|---|---|---|---|
| **ALT-SCAN** (yang dinilai) | ya | 10 terkuat dari 30 † | maks 3 | 0,5% saldo per trade |
| **ALT-ALL** (tanpa scanner) | tidak | semua 30 | 1 per koin, tanpa batas total | R saja, tiap koin berdiri sendiri |
| **BTC T1-LONG** | — | BTC | 1 | pembanding, fee API |

- **Filter BTC:** entry baru hanya bila tren 4h BTC bukan `DOWN` (`trend_4h`: harga < EMA20 < EMA50), dinilai di candle 4h yang sudah tutup.
- **Kekuatan relatif:** return 30 hari (180 candle 4h) koin dikurangi return BTC, dihitung ulang setiap 4h tutup. Peringkat dipakai dua kali: hanya 10 teratas yang boleh entry, dan bila beberapa sinyal muncul di candle 5m yang sama, yang terkuat didahulukan.
- Slot yang kosong di tengah candle 5m baru bisa dipakai di candle berikutnya.
- Total margin tidak boleh melebihi saldo.
- Sinyal yang ditolak (slot, margin, atau leverage) hangus sampai batas 4h berikutnya.
- Posisi yang koinnya keluar dari daftar bulan berikutnya tetap dikelola sampai selesai.

Tidak ada parameter yang disetel dari hasil. Setiap varian dijalankan sekali.

## 5. Biaya

| Biaya | Nilai |
|---|---|
| Fee API MEXC | maker 0,06%, taker 0,08% |
| Slippage alt peringkat volume 1–10 | 0,05% † |
| Slippage alt peringkat 11–30 | 0,10% † |
| Slippage BTC | 0,02% (sama dengan bot) |
| Funding | historis per koin |

Fee API berasal dari pengumuman MEXC 1 Juni 2026 yang dibaca lewat sumber kedua. Pemilik perlu memastikan tarif akunnya.
Uji sensitivitas: ALT-SCAN dengan slippage 2×.

## 6. Periode dan kriteria lolos

| Periode | Rentang | Peran |
|---|---|---|
| IS | 2020-01 – 2023-12 | informasi |
| OOS | 2024-01 – 2025-11 | **penentu lolos** |
| Uji 2026 | 2025-12 – 2026-11 | data yang belum pernah dipakai di repo ini, dilaporkan terpisah |

ALT-SCAN lolos bila **semua** ini benar di OOS:
1. PF ≥ 1,2.
2. Minimal 100 trade.
3. Rata-rata R ≥ +0,142 (nilai T1 BTC dengan fee lama; T1 BTC dengan fee API hanya +0,088).
4. Total R tetap positif setelah koin terbaik dibuang.
5. Total R IS + OOS tetap positif setelah tahun terbaik dibuang.

Uji 2026 bukan syarat lolos, tetapi bila rugi, itu ditulis di kesimpulan dan modul paper tidak langsung diusulkan.

Karena alt bergerak bersama, t-stat dihitung dari **total R per bulan**, bukan per trade.

## 7. Pendekatan yang dipertimbangkan

| Pilihan | Untung rugi |
|---|---|
| **A. Mesin portofolio baru yang memakai `t1_arm`, `size_order`, `SimBroker` (dipilih)** | Aturan T1 tetap satu sumber, mesin BTC tidak disentuh, bisa dicek paritasnya |
| B. Jalankan `engine.run` per koin lalu gabungkan | Paling cepat, tetapi tidak bisa menguji batas 3 posisi dan peringkat antar koin |
| C. Langsung bangun modul penuh dengan AI | Alur cepat terlihat, tetapi besar dan edge belum terbukti |

## 8. Bukti kebenaran

- **Paritas:** mesin baru dengan BTC saja, tanpa filter, risiko 1%, dan fee lama harus menghasilkan trade yang sama dengan `engine.run(..., "T1-LONG")`: 115 trade IS dan 59 OOS, selisih R per trade < 0,01.
- **Tidak bocor:** mengubah data setelah waktu T tidak mengubah keputusan sebelum T (daftar koin, peringkat, entry).

## 9. Keluaran

`data/backtest/<waktu>-alt/`: `summary.json`, `trades.csv`, dan `ringkasan.md` (tabel per varian dan periode, R per tahun, 10 koin terbaik/terburuk, status tiap kriteria). Hasil akhir ditulis di bagian Hasil dokumen ini.

## 10. Setelah hasil keluar

- **Lolos:** spec baru untuk akun paper alt tanpa AI dengan data live MEXC. AI diuji belakangan sebagai penyaring lewat replay. Broker MEXC adalah proyek terpisah.
- **Tidak lolos:** berhenti, catat hasilnya. Aturan tidak disetel ulang di data yang sama.
