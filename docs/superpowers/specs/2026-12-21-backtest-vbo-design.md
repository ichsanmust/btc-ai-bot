# Volatility Breakout (VBO) di bot.backtest — desain dan hasil

Status: Selesai (2026-12-21, `4e4bc6b`; VBO tidak lolos: 90 trade OOS < 100 dan R/trade OOS +0,080 < T1 +0,142)

## 1. Maksud

Riset scratch 21 Des menguji 6 strategi intraday (momentum harian, NY opening range breakout, volatility breakout, premium index ekstrem, RSI(2), musiman jam) di data Binance 15m 2020–2025. Hanya Volatility Breakout long yang lolos di skrip scratch (PF 1,39 IS / 1,32 OOS, dalam % per trade). Pemilik minta strategi itu diuji resmi di `bot.backtest`, dengan satuan R, position sizer bot, fee MEXC, funding historis, dan kriteria lolos yang sama dengan R1 (spec 2026-12-19 §6).

Ini riset saja. Bot live, paper test, dan T1 tidak diubah (keputusan 16 Des: fokus paper test).

## 2. Aturan (`bot/backtest/vbo.py`)

- Dicek di setiap candle 15m tutup selama hari UTC, hanya bila tidak ada posisi dan belum ada trade hari itu (maksimal 1 trade per hari UTC).
- **Long:** close 15m > open hari UTC + `k` × (high − low hari kemarin). **Short** (bila `allow_short`): close < open − `k` × range.
- **Filter tren** (bila `trend`): long hanya bila close 1D kemarin > SMA20 close 1D; short kebalikannya.
- Entry market di open candle 5m berikutnya (+ slippage). Bila harga sudah lewat open hari, sinyal batal (`gap_past_stop`).
- **SL = open hari.** Tanpa TP. Keluar di harga pasar saat hari UTC tutup (00:00 UTC = 07:00 WIB), atau setelah `max_hold_hours` bila diisi.
- Ukuran posisi: `size_order`, risiko 1%, sama seperti T1. Risk Guard dan Daily Brake tidak dipakai, karena SL = open hari tidak mengikuti batas jarak SL 0,5–3×ATR milik entry AI.
- Mesin eksekusi sama dengan R1/T1: `SimBroker`, `tick_path`, fee MEXC taker 0,02% + slippage 0,02%, funding historis.

## 3. Pencarian parameter (IS 2020–2023 saja)

Grid 40 kombinasi: `k` {0,5, 0,6, 0,7, 0,8, 1,0} × `trend` {on, off} × `allow_short` {off, on} × `max_hold_hours` {tutup hari, 5}. Pemilihan memakai `pick` yang sama dengan R1 (median PF kombinasi dan tetangganya). Batas minimal trade IS diturunkan dari 200 ke **150**, karena VBO maksimal 1 trade per hari. Batas ini ditetapkan sebelum sweep dijalankan.

Terpilih: **k = 0,8, trend on, long saja, tahan sampai tutup hari** (skor 1,58, PF IS 1,95, 159 trade).

Pola di grid IS:
- Tahan sampai tutup hari selalu lebih baik dari maksimal 5 jam (contoh k=0,8 trend long: PF 1,95 vs 1,47). Rata-rata hold 9 jam vs 4,2 jam.
- Menambah short selalu memperburuk hasil (PF 1,13–1,32, drawdown 13–33R).
- Filter tren menaikkan PF dan menurunkan drawdown.

## 4. Hasil

| | IS 2020–2023 | OOS 2024–2025-11 | T1 OOS |
|---|---|---|---|
| Trade | 159 | 90 | 107 |
| PF | 1,95 | 1,24 | 1,21 |
| R/trade | +0,206 | +0,080 | +0,142 |
| Total R | +32,7 | +7,2 | +15,1 |
| Max drawdown | 4,4R | 6,3R | 15,7R |
| Win rate | 50% | 52% | 33% |
| Rata-rata hold | 9,0 jam | 9,6 jam | 80,6 jam |
| Biaya (fee + funding) | 0,032R | 0,037R | 0,031R |

R per tahun: 2020 +20,0 · 2021 +4,9 · 2022 +0,1 · 2023 +7,7 · 2024 +11,1 · 2025 −3,9.

**Kriteria lolos:**

| Kriteria | Hasil |
|---|---|
| PF > 1,2 di IS dan OOS | Lolos (1,95 / 1,24) |
| Minimal 100 trade OOS | **Gagal** (90) |
| Max drawdown OOS ≤ 15R | Lolos (6,3R) |
| R/trade OOS lebih baik dari T1 | **Gagal** (+0,080 vs +0,142) |
| Minimal 4 dari 6 tahun positif | Lolos (5; 2022 hanya +0,1R) |

## 5. Kesimpulan

VBO **tidak lolos**. Strategi ini untung, drawdown-nya kecil, dan hold-nya jauh lebih pendek dari T1 (±9 jam vs ±80 jam), tetapi R per trade di OOS hanya separuh T1, dan PF turun tajam dari IS (1,95) ke OOS (1,24). Penurunan sebesar itu tanda sebagian hasil IS adalah kebetulan. Edge VBO juga hilang bila posisi dibatasi 5 jam, jadi strategi ini tidak cocok dengan gaya hold 4–5 jam pemilik.

Bot tidak diubah. Folder hasil: `data/backtest/20261221-194103-sweep-VBO`, `20261221-194127-VBO`, `20261221-194129-T1`, laporan `compare-20261221-194130.html` (tidak masuk git).

Cara mengulang:

```bash
.venv/bin/python -m bot.backtest sweep --strategy VBO
.venv/bin/python -m bot.backtest run --strategy VBO --params data/backtest/<sweep>/picked.json
```
