# Ringkasan btc-ai-bot

Terakhir diperbarui: 2026-12-23 (jalur breakout untuk AI tidak lolos replay, tetap mati)

Dokumen hidup: strategi, aturan, dan fitur yang **berlaku sekarang**. Setiap perubahan yang mengubah salah satunya ikut memperbarui file ini (aturan di [`CLAUDE.md`](../CLAUDE.md)). Riwayat perubahan ada di [`CHANGELOG.md`](CHANGELOG.md).

## 1. Apa ini

- Bot **paper trading** BTC_USDT futures intraday, data publik MEXC. Tidak ada order sungguhan dan tidak ada API key MEXC.
- Tiga akun paper: **AI**, **T1** (pembanding), dan **T1-LONG** (T1 tanpa short). Modal simulasi awal $1.000 per akun (`paper_start_equity`).
- AI lewat NanoGPT, model `qwen/qwen3.5-397b-a17b` (diatur di Setting).
- Dijalankan di Mac lokal (manual: `caffeinate -is .venv/bin/python -m bot`); VPS belum.

Pembagian dengan aplikasi lain: **BTC Trade and Investment** untuk spot dan spot plus (leverage ≤10×, patokan cycle). **btc-ai-bot** untuk futures intraday dengan AI.

## 2. Alur keputusan AI

### 2.1 Filter tren di kode (versi hemat)

Setiap candle 1h tutup, sebelum Entry Agent dipanggil, kode menilai tren ([`bot/market/trend.py`](../bot/market/trend.py)):

- **Tren 4h:** naik bila harga > EMA20 > EMA50 (4h), turun bila kebalikannya, selain itu datar.
- **Tren 1d:** naik bila high dan low candle harian tertutup terakhir sama-sama di atas candle 2 hari sebelumnya, turun bila sama-sama di bawah.
- Bila keduanya tidak searah atau datar: Entry Agent **tidak dipanggil** (0 token), tercatat "Filter tren: … Entry Agent tidak dipanggil".
- Bila searah: Entry Agent dipanggil. AI tidak melihat hasil filter ini dan tetap menilai tren sendiri. Jawaban yang berlawanan arah dengan filter ditolak (`trend_mismatch`).

### 2.2 Entry Agent

- NO_TRADE adalah jawaban bawaan. LONG/SHORT hanya bila: (1) tren 4h searah, (2) tren 1d searah, (3) ada level jelas untuk entry dan SL.
- Sasaran 1–2 trade per hari.
- AI menulis entry, SL, dan TP. Entry dalam 0,1× ATR dari harga sekarang dieksekusi market; lebih jauh jadi order limit di sisi pullback (LONG di bawah harga, SHORT di atas).
- TP minimal `target_rr_min` × jarak SL. SL diletakkan di luar level yang rawan stop hunt.

### 2.3 Re-entry

Setelah SL kena, Entry Agent dalam mode REENTRY boleh menilai ulang dalam `reentry_window_minutes` (120 menit). Syarat seleksi sama, risiko tidak dinaikkan.

### 2.4 Jalur breakout (mati, tidak lolos replay)

Dengan setting **Entry breakout** menyala, kode juga mengecek lonjakan setiap candle 15m tutup ([`bot/engine/breakout.py`](../bot/engine/breakout.py)):

- Harga bergerak > 3× ATR dalam 1 jam terakhir **dan** menembus high/low 24 jam sebelumnya.
- Entry Agent dipanggil dengan prompt khusus, tanpa filter tren 4h/1d, dan hanya boleh masuk searah lonjakan. SL sekitar 2× ATR, TP sekitar 3R.
- Satu lonjakan satu panggilan (jeda 4 jam), dan hanya bila tidak ada posisi. Risk Guard, Daily Brake, dan jeda setelah SL tetap berlaku.

### 2.5 Position Manager

Dipanggil setiap candle 1h tutup selama ada posisi, dan langsung bila ada pemicu darurat (harga melawan > 1× ATR dari ekstrem 15 menit, atau harga di 20% terakhir jarak ke SL). Pilihan:

| Aksi | Aturan |
|---|---|
| HOLD | — |
| CLOSE_NOW | Boleh disertai `reverse` (balik arah langsung, dicek Daily Brake setelah posisi ditutup) |
| PARTIAL_CLOSE | Tutup 50%, sekali per posisi |
| TIGHTEN_SL | SL hanya mendekat, minimal 0,3× ATR dari harga. Pada pemicu rutin hanya bila posisi ≥ +1R dan SL baru mengunci > +0,5R |
| RELEASE_TP | Hanya bila ≥ +1,5R, sekali per posisi. SL dikunci minimal +1R, lalu Trailing Stop 1,5× ATR mengikuti setiap candle 1h |

TP tidak bisa diubah selain lewat RELEASE_TP.

## 3. Aturan keras di kode

AI tidak bisa melewati aturan ini; jawaban yang melanggar dibuang. Nilai di bawah adalah setting live per 2026-12-21 (bisa diubah di halaman Setting tanpa restart; default ada di [`bot/settings_store.py`](../bot/settings_store.py)).

| Aturan | Nilai live | Default |
|---|---|---|
| Risiko per trade | 1% saldo | 1% |
| Jarak SL | 0,5–3× ATR14 1h | — |
| R:R minimal | 1,5 | 1,5 |
| Leverage | terkecil yang cukup untuk ukuran posisi, maks 50×, likuidasi harus di luar SL | maks 20× |
| Entry per hari | maks 10 | 5 |
| Rugi berturut-turut | berhenti setelah 3 | 3 |
| Rugi harian | berhenti di 10% | 5% |
| Jeda setelah SL | 120 menit (kecuali lewat re-entry) | 120 |
| Lama posisi | maks 24 jam | 24 |

Hari dihitung per hari WIB. Biaya simulasi: taker 0,02%, slippage 0,02%, funding dihitung.

## 4. Pembanding: T1 Baseline

Strategi tanpa AI di akun paper terpisah ([`bot/engine/t1_baseline.py`](../bot/engine/t1_baseline.py)): breakout Donchian 55 candle 4h, SL 2× ATR, TP 5R, maks 7 hari, tanpa Daily Brake. Dipakai untuk mengukur apakah AI lebih baik daripada aturan sederhana.

**T1-LONG** (akun `T1L`, aktif di lokal sejak 21 Des 20:23 WIB): aturan T1 persis, tetapi hanya long. Backtest resmi: PF 1,49 IS / 1,48 OOS, +0,317R/trade (T1 +0,142), drawdown OOS 7,2R, rata-rata hold ±3 hari, ±2,6 trade per bulan. Dijalankan di paper untuk diuji di data live, karena backtest hanya punya 59 trade OOS dan datanya didominasi pasar naik. Tidak dipakai untuk menilai AI.

## 5. Fitur

- **Web app berlogin** (`http://127.0.0.1:8001`):
  - Dashboard: chart, status sistem, posisi, aktivitas AI.
  - Audit: setiap keputusan AI dengan prompt, jawaban, dan alasan penolakan Risk Guard.
  - Performa: AI vs T1, Position Manager vs hold (counterfactual).
  - Setting: aturan risiko, model AI, tes koneksi Telegram dan AI.
- **Sumber data:** semua yang live (harga, chart, candle, funding) dari MEXC. Binance hanya untuk backtest dan replay; dijaga oleh tes.
- **Telegram:** notifikasi entry, keluar, Daily Brake, dan error.
- **Pemulihan saat start:** candle 1m yang terlewat diputar ulang.
- **Alat riset (tidak dipakai bot live):**
  - `python -m bot.replay`: menguji AI di 4 jendela historis 14 hari (naik, turun, sideways, volatil) dengan mesin bot asli. Bisa pause/lanjut: `run --resume data/replay/<run_id> --yes`. Lihat [README](../README.md#replay-historis).
  - `python -m bot.replay run --window-set bulanan` dan `breakout-ref`: menguji jalur breakout di 22 jendela bulanan, dengan dan tanpa AI.
  - `python -m bot.backtest`: menguji strategi tanpa AI di data 2020–2025 dalam hitungan detik.
  - `python -m bot.backtest alt-data` lalu `alt-run`: menguji T1-LONG di banyak alt sekaligus (data ±1,2 GB di `data/alt/`).

## 6. Status dan hasil terakhir

| | Nilai |
|---|---|
| Paper test | Jalan lagi sejak 21 Des 10:58 WIB (sempat berhenti 17 Des 21:00 karena kuota NanoGPT habis) |
| Saldo paper (21 Des) | AI $1.010,68 · T1 $989,69 · T1-LONG $1.000 (mulai 21 Des 20:23 WIB) |
| Replay versi hemat (2 seed, 56 hari) | 20–21 trade, rata-rata +0,015R/trade, drawdown 3–4R, token −60% vs versi sebelumnya |
| Replay jalur breakout AI (23 Des) | Tidak lolos: 97 trade, −0,046R per trade; AI ikut di hampir semua lonjakan. [Detail](superpowers/specs/2026-12-23-ai-breakout-design.md) |
| T1 di replay | +0,385R/trade |
| Perkiraan frekuensi | ±0,4 trade per hari |
| Backtest VBO tanpa AI (21 Des) | Tidak lolos: PF 1,95 IS / 1,24 OOS, 90 trade OOS, +0,080R/trade (T1 +0,142), hold ±9 jam; dibatasi 5 jam edge hilang. [Detail](superpowers/specs/2026-12-21-backtest-vbo-design.md) |
| Backtest T1-LONG tanpa AI (21 Des) | Lolos 5/6 kriteria: PF 1,49 IS / 1,48 OOS, +0,317R/trade (T1 +0,142), DD OOS 7,2R; gagal hanya 59 trade OOS (< 100). Data didominasi pasar naik, 2022 −5,7R. [Detail](superpowers/specs/2026-12-21-backtest-t1-long-design.md) |
| T1-LONG BTC di data baru, Des 2025–Nov 2026 (fee API MEXC) | Rugi: 27 trade, PF 0,69, −6,9R, drawdown 14,3R. Sampel kecil |
| Backtest T1-LONG di 30 alt (22 Des) | Tidak lolos: OOS 319 trade, PF 0,90, −0,076R/trade. [Detail](superpowers/specs/2026-12-22-backtest-alt-design.md) |

Kesimpulan saat ini: AI masih di sekitar impas dan belum mengalahkan T1. Fokus: pantau paper test, perbaikan diuji dulu lewat replay (satu perubahan per replay, 2 seed).

## 7. Riwayat versi strategi Entry

| Tanggal | Versi | Hasil replay | Status |
|---|---|---|---|
| 2026-12-17 | prompt-v1 | −0,154 / −0,067R per trade | Diganti |
| 2026-12-17 | entry-tighten (selektif tren 4h+1d, TIGHTEN_SL ≥ +1R) | −0,035 / +0,027R, DD 8,4 / 6,9R | Diganti |
| 2026-12-17 | filter tren di kode, AI disuruh tidak menilai ulang | −0,254 / −0,232R, DD 24R | Tidak lolos |
| 2026-12-21 | versi hemat (filter kode hanya melewati jam, prompt entry-tighten utuh) | +0,103 / −0,070R, DD 3,0 / 3,8R | **Aktif** |
| 2026-12-23 | tambahan jalur breakout (22 jendela bulanan, 1 seed) | −0,046R, DD 13,6R (tanpa AI +0,061R) | Tidak lolos, tetap mati |

## 8. Rencana berikutnya

### Bot alt coin (ditunda; backtest tanpa AI 2026-12-22 tidak lolos)

**Status:** langkah uji pertama selesai dan **tidak lolos**: T1-LONG di 30 alt teratas PF 0,90 dan −0,076R per trade di 2024–Nov 2025 ([hasil](superpowers/specs/2026-12-22-backtest-alt-design.md)). Akun paper, AI, dan order MEXC untuk alt tidak dilanjutkan dengan strategi ini; perlu ide strategi lain yang lolos backtest dulu.

**Sumber data:** MEXC untuk semua yang live (harga, chart, paper, dan nanti order lewat API); Binance hanya untuk candle historis backtest.

**Fee:** order lewat API MEXC tercatat maker 0,06% / taker 0,08% (sumber kedua, perlu dicek di akun), lebih mahal dari simulasi bot sekarang (0% / 0,02%).

Ide: agent ketiga yang mencari peluang di alt coin, lalu kandidatnya dinilai Entry Agent dan dikelola Position Manager.

```
Scanner (kode) → 1–3 kandidat alt terbaik → Entry Agent → Position Manager
```

**Syarat mulai:** AI di BTC sudah stabil dan lancar, yaitu terbukti profit di paper test dan replay (minimal mendekati atau melewati T1), tanpa bug yang mengganggu.

**Arah desain yang sudah disepakati:**
- Scanner berupa **kode**, bukan AI (memindai banyak koin dengan AI terlalu mahal). Contoh saringan: tren 4h+1d searah, volume naik, lebih kuat dari BTC. AI hanya menilai 1–3 kandidat teratas.
- **Tren BTC sebagai filter** untuk alt (misalnya long alt hanya bila tren BTC tidak turun).

**Yang perlu dirancang nanti:**
- Kode sekarang khusus satu simbol (BTC_USDT) dan satu posisi per akun: perlu banyak simbol, batas posisi bersamaan, dan risiko gabungan (beberapa posisi alt pada dasarnya satu taruhan arah pasar).
- Biaya alt lebih besar: spread lebar, wick panjang, funding bisa ekstrem.

**Urutan uji:** (1) ide alt diuji tanpa AI dulu dengan `bot.backtest` (filter tren BTC + kekuatan relatif alt), (2) bila ada edge, brainstorm dan spec, (3) baru tambah scanner dan AI, diuji lewat replay.
