# Backtest scalp tanpa AI: SWEEP dan PULLBACK

Status: Selesai (2026-12-24, `b368aaf`; SWEEP dan PULLBACK tidak lolos)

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

## 6. Hasil (2026-12-24)

Aturan dan grid di-commit (`b368aaf`) sebelum backtest dijalankan. Tidak satu pun dari 72 kombinasi punya PF di atas 1 di IS (terbaik 0,75 untuk SWEEP dan 0,60 untuk PULLBACK).

| | SWEEP IS | SWEEP OOS | PULLBACK IS | PULLBACK OOS | T1 OOS (fee sama) |
|---|---|---|---|---|---|
| Trade | 575 | 328 | 2.976 | 1.592 | 107 |
| Win rate | 44,0% | 39,0% | 33,6% | 36,6% | — |
| PF | 0,75 | 0,54 | 0,59 | 0,60 | 1,12 |
| R per trade | −0,120 | −0,225 | −0,206 | −0,182 | +0,088 |
| R per trade tanpa fee dan slippage | +0,068 | −0,033 | −0,019 | +0,007 | — |
| Drawdown | 70R | 74R | 620R | 290R | — |

Terpilih: SWEEP `entry` close, `min_sl` 0,8, `tp_r` 1,5, searah tren 4h. PULLBACK `entry` close, `min_sl` 0,8, `tp_r` 1,5, `swing` 12.

- **Win rate tinggi tidak menolong.** Kombinasi dengan win rate tertinggi (SWEEP 53,8%, TP 0,7R) punya PF 0,41 dan −0,338R per trade.
- **Biaya sekitar 0,17R per trade, sedangkan keunggulan sebelum biaya mendekati nol** dan tidak bertahan di OOS.
- **Bukan akibat anggapan terburuk.** Dengan pengisian order paling menguntungkan, PF terbaik di grid tetap 0,81 (SWEEP) dan 0,63 (PULLBACK). Tanpa fee dan slippage pun, keduanya tidak melewati PF 1,2 di kedua periode.
- Review terpisah tidak menemukan bug yang mengubah hasil.

Kesimpulan: mode scalp dengan dua aturan ini ditutup dan tidak disetel ulang di data ini. Bot tidak diubah.

Mengulang: `.venv/bin/python -m bot.backtest scalp`. Folder hasil: `data/backtest/20261224-174702-scalp` (tidak masuk git).
