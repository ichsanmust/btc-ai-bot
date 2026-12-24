# Backtest scalp tanpa AI: SWEEP dan PULLBACK

Status: Sedang dikerjakan (2026-12-24; aturan dan grid dikunci sebelum backtest dijalankan)

## 1. Maksud

Mode scalp ditunda sejak 16 Des karena biaya dan belum ada bukti edge. Pemilik minta dua aturan sederhana diuji dulu tanpa AI. Riset saja: bot live, paper test, dan kuota NanoGPT tidak tersentuh.

## 2. Aturan bersama

- Sinyal dinilai saat candle 15m tutup, eksekusi memakai candle 5m sesudahnya. Satu order atau posisi pada satu waktu.
- Entry order limit, berlaku 1 jam. Dianggap terisi hanya bila harga melewati limit 0,01%. Batal bila TP tercapai sebelum terisi.
- Jarak SL minimal `min_sl` % (SL yang lebih dekat dilebarkan). Sinyal dengan jarak SL > 1,0% dilewati.
- TP order limit di `tp_r` × jarak SL, juga harus terlewati 0,01%. Posisi ditutup market setelah 4 jam.
- Anggapan terburuk di dalam satu candle 5m: bila SL dan TP sama-sama tersentuh, SL yang dihitung. Di candle tempat entry terisi, TP tidak dihitung.
- Biaya API MEXC: maker 0,06%, taker 0,08%, slippage 0,02% untuk SL dan keluar karena waktu, funding historis. Fee berasal dari sumber kedua dan perlu dicek pemilik.

## 3. SWEEP

- Level: high/low kemarin, sesi Asia (00–08 UTC) dan London (08–16 UTC) hari itu setelah sesinya selesai.
- SHORT: high candle 15m di atas level high, close kembali di bawahnya. LONG kebalikannya di level low. Tiap level dipakai sekali per hari.
- SL di luar ekstrem 4 candle terakhir + 0,1× ATR 15m.
- Grid (36): `entry` {level, close} × `min_sl` {0,4, 0,6, 0,8} × `tp_r` {0,7, 1,0, 1,5} × `trend` {tanpa, searah tren 4h}.

## 4. PULLBACK

- LONG: harga > EMA20 > EMA50 di 4h, EMA20 > EMA50 di 1h, low candle 15m menyentuh EMA20 15m, close di atas EMA20 dan di atas open. SHORT kebalikannya.
- SL di luar ekstrem `swing` candle terakhir + 0,1× ATR 15m.
- Grid (36): `entry` {level (EMA20 15m), close} × `min_sl` {0,4, 0,6, 0,8} × `tp_r` {0,7, 1,0, 1,5} × `swing` {4, 12}.

## 5. Pemilihan dan kriteria lolos

- Parameter dicari di IS 2020–2023 dengan `pick` yang sudah ada (median PF kombinasi dan tetangganya), minimal 200 trade IS. OOS 2024–2025-11 dijalankan sekali untuk satu kombinasi terpilih per strategi.
- Lolos bila semua terpenuhi (`metrics.passes`): PF > 1,2 di IS dan OOS, minimal 100 trade OOS, drawdown OOS ≤ 15R, R per trade OOS lebih baik dari T1 dengan fee yang sama, minimal 4 tahun positif.
- Kalau gagal: dicatat di `docs/ringkasan-bot.md` §9 dan tidak disetel ulang di data ini.
