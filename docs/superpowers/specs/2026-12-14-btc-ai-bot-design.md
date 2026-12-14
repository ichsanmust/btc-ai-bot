# BTC AI Bot — Dokumen Desain

Tanggal: 2026-12-14
Status: draft, menunggu persetujuan

## 1. Maksud dan alasan

Bot trading futures **BTC_USDT (MEXC USDT-M perpetual)** gaya **intraday**, di mana **AI (LLM) yang memutuskan**: kapan masuk, SL, TP, memantau posisi berjalan, dan masuk lagi atau balik arah setelah stop hunt/pembalikan. Tujuannya menggantikan pemilik yang biasanya memantau posisi secara manual.

Ini pengganti project lama `experiment/mexc-ai-setup-scanner` (±70 ribu baris, banyak peran AI, multi-pair, MySQL, dashboard besar), yang ditulis dengan alat lain dan menjadi terlalu besar sebelum ada strategi yang terbukti untung. Project baru ditulis **dari nol dengan Claude Code**, kecil dan dipahami seluruhnya oleh pemilik. Pelajaran dari project lama dibawa; kodenya tidak (kecuali logika T1, lihat §6.7).

Data project lama yang membentuk desain ini:
- Paper AI automation 7–11 Des 2026: 34 trade closed, PF dalam R 0.90 (NO-GO). Entry AI "APPROVE" vs "SKIP" tidak berbeda.
- Playbook intraday BTC P1–P3 tidak punya keunggulan di data Binance 2020–2025.
- Satu-satunya strategi BTC dengan sedikit keunggulan: **T1** (breakout Donchian 55 candle 4h, SL 2×ATR14, TP 5R, maks 7 hari), PF ±1.24 di Binance 2020–2025 dan MEXC 2026.
- Menggeser SL ke BEP selalu menurunkan hasil; cut manual saat harga 75% menuju SL lebih buruk daripada membiarkan SL kena; risk 1% jauh lebih aman dari 3% (max DD 15% vs 40%); leverage tinggi membuat likuidasi terjadi sebelum SL.

Karena itu bot ini **mengukur sejak hari pertama** apakah AI menambah nilai: AI dibandingkan dengan T1 (tanpa AI), dan setiap tindakan AI pada posisi dibandingkan dengan "seandainya ditahan".

## 2. Sasaran, bukan sasaran, anti-sasaran

**Sasaran**
- Paper trading BTC intraday yang berjalan sendiri di komputer lokal, dengan AI memutuskan entry/SL/TP, memantau posisi, dan re-entry/balik arah.
- Aturan risiko keras di kode yang tidak bisa dilewati AI.
- Simulasi paper yang realistis (fee, slippage, funding, likuidasi).
- Satu halaman dashboard (posisi, riwayat, statistik R) dan satu halaman Setting.
- Notifikasi Telegram untuk setiap keputusan penting.
- Pembanding T1 tanpa AI berjalan paralel; statistik dalam R.

**Bukan sasaran (versi ini)**
- Order sungguhan ke MEXC. Tidak ada kode private API MEXC sama sekali.
- Deploy ke VPS.
- Pair selain BTC.
- Perintah dari Telegram (hanya notifikasi satu arah).
- Login/multi-user (dashboard hanya di 127.0.0.1).
- Backtest AI di data historis.

**Anti-sasaran (gagal meskipun "jalan")**
- Membengkak seperti project lama: banyak peran AI, banyak mode, banyak halaman. Target kode inti ±2–3 ribu baris.
- AI bisa melewati aturan risiko, melebarkan SL, atau menaikkan risk.
- Hasil paper terlalu optimis (tanpa fee/slippage/funding, atau fill yang tidak mungkin).
- Tidak bisa menjawab "apakah AI lebih baik dari T1 / dari menahan posisi?".

## 3. Batasan

- Lokal, Python 3.11+, MySQL lokal.
- LLM lewat **NanoGPT** (API OpenAI-compatible) dengan API key pemilik; model saat ini terbatas ke **DeepSeek Flash** atau **Qwen 3.6**. Nama model dan base URL bisa diubah; model bisa berganti, jadi prompt tidak bergantung pada fitur khusus satu model (tanpa tool calling; jawaban JSON biasa).
- Data harga dari **API publik MEXC Futures** (tanpa API key): REST `https://contract.mexc.com/api/v1/contract/...` dan WebSocket `wss://contract.mexc.com/edge` (dipakai juga oleh project lama; mirror `contract.mexc.fm` bisa dipakai bila diblokir).
- Bot Telegram sudah ada (token + chat ID dari pemilik).
- Rahasia (NanoGPT key, Telegram token/chat ID, DATABASE_URL) di file `.env`, tidak pernah di database atau di halaman Setting.

## 4. Pendekatan yang dipertimbangkan

| | Pendekatan | Untung | Rugi |
|---|---|---|---|
| A | Satu program Python, notifikasi Telegram saja, tanpa web | Paling kecil | Memantau hanya lewat Telegram/log |
| **B (dipilih)** | **Seperti A + dashboard web kecil (1 halaman + Setting)** | Bisa lihat posisi, riwayat, statistik R, dan ubah setting | Kode lebih banyak; risiko membengkak dijaga oleh anti-sasaran |
| C | Claude Code sendiri yang dijalankan tiap jam dan trading | "Full Claude" secara harfiah | Tidak deterministik, sulit dijaga aturan keras, sulit diuji — ditolak |

Pemilik memilih B, dengan MySQL (bukan SQLite) dan paper-only lokal.

## 5. Gambaran sistem

Satu proses Python (FastAPI + tugas latar asyncio):

```
MEXC publik (REST + WS ticker/deal)
      │ harga tick, candle 1m/5m/1h/4h/1D, funding, holdVol
      ▼
[Market Data] ──► [Pemicu (kode)] ──► [AI: Entry / Manage / Re-entry] ──► [Penjaga Risiko (kode)]
                                                                               │ lolos / tolak
                                                                               ▼
                                                    [Paper Broker akun AI]  [Paper Broker akun T1] ◄── [T1 (kode)]
                                                                               │
                                                     MySQL ◄── semua trade, event, keputusan AI, counterfactual
                                                       │
                                     Dashboard + Setting (FastAPI)      Telegram (notifikasi)
```

## 6. Desain rinci

### 6.1 Siklus dan pemicu

Semua pemicu dihitung **kode**, bukan AI. AI hanya dipanggil saat pemicu terjadi (0 token saat sepi).

| Pemicu | Kondisi | Peran AI yang dipanggil |
|---|---|---|
| Candle 1h tutup, **tidak ada posisi/order** | Bot aktif, rem tidak aktif, tidak dalam cooldown SL | **ENTRY** |
| Candle 1h tutup, **ada posisi terbuka** | — | **MANAGE** (rutin) |
| **Darurat** saat ada posisi | (a) harga bergerak melawan posisi > 1×ATR14(1h) dalam 15 menit terakhir; (b) volume 5m > 3× rata-rata 20 candle 5m sebelumnya; (c) harga masuk 20% terakhir jarak ke SL | **MANAGE** (darurat). Jeda min 15 menit antar panggilan darurat per posisi |
| **Stop hunt** | Posisi kena SL, lalu dalam `reentry_window_minutes` (default 120) harga kembali melewati level SL ke arah posisi semula | **REENTRY** (maks 1× per kejadian SL) |

Candle 1h diambil lewat REST beberapa detik setelah candle tutup. Pemicu darurat dan fill dihitung dari tick WS (fallback polling REST tiap ±5 detik bila WS putus).

### 6.2 Peran AI dan kontrak jawaban

Semua jawaban **JSON**, divalidasi dengan pydantic. Jawaban tidak valid / timeout → 1× retry → bila tetap gagal: ENTRY/REENTRY = tidak masuk, MANAGE = TAHAN. Setiap panggilan dicatat (lihat §6.8).

**ENTRY**
```json
{"action": "LONG|SHORT|NO_TRADE", "entry": 0, "stop_loss": 0, "take_profit": 0, "reason": "..."}
```
Prompt meminta SL ditaruh di luar level yang jelas jadi sasaran stop hunt (high/low terdekat, angka bulat) dengan jarak minimal berbasis ATR.

**MANAGE**
```json
{"action": "HOLD|CLOSE_NOW|PARTIAL_CLOSE|TIGHTEN_SL", "new_stop_loss": null,
 "reverse": null, "reason": "..."}
```
`reverse` (opsional, hanya bersama `CLOSE_NOW`) = objek seperti jawaban ENTRY untuk **balik arah** langsung. `PARTIAL_CLOSE` = tutup 50%, maksimal sekali per posisi.

**REENTRY**: format sama dengan ENTRY.

**Konteks yang dikirim ke AI** (dihitung kode; builder boleh menyetel jumlah candle):
- Candle 1h (±48), 4h (±30), 1D (±14) OHLCV.
- Indikator: EMA20/50/200 (1h, 4h), ATR14 (1h, 4h), RSI14, ADX14.
- Level: high/low hari sebelumnya, high/low hari ini, high/low sesi Asia/London/NY, open mingguan, angka bulat terdekat.
- Funding rate saat ini + waktu funding berikutnya; perubahan open interest (holdVol) 1h/4h (bot menyimpan snapshot holdVol sendiri).
- Untuk MANAGE/REENTRY: detail posisi (arah, entry, SL awal & sekarang, TP, R berjalan, umur posisi, pemicu yang memanggil), atau detail SL yang baru kena.
- Status bot: equity, entry hari ini, losing streak, ringkasan 5 trade terakhir.

### 6.3 Penjaga risiko (kode, tidak bisa dilewati AI)

Berlaku untuk entry, re-entry, dan balik arah:
- SL wajib ada dan di sisi yang benar; TP wajib ada.
- Jarak SL antara 0.5× dan 3× ATR14(1h).
- R:R (ke TP) ≥ `min_rr` (default 1.5).
- Ukuran posisi: risk = `risk_per_trade_pct` (default 1%) × equity saat ini; qty = risk ÷ jarak SL. Risk **tidak pernah** dinaikkan untuk re-entry.
- Leverage (isolated): yang terendah yang cukup untuk margin ≤ equity, maksimal `max_leverage` (default 20), dan harga likuidasi harus di belakang SL + bantalan 0.2%. Kalau tidak mungkin → tolak.
- Maks 1 posisi (atau 1 order pending) dalam satu waktu.
- Rem harian (hari = 00:00–24:00 **WIB**):
  - maks `max_entries_per_day` entry (default **5**; entry pertama, re-entry, dan balik arah semua dihitung);
  - berhenti setelah `max_losing_streak` rugi berturut-turut (default **3**), sampai hari berikutnya;
  - berhenti bila rugi terealisasi hari ini ≥ `max_daily_loss_pct` (default **5%**) dari equity awal hari.
  Rem hanya memblokir entry baru; posisi yang sedang terbuka tetap dikelola sampai selesai.
- Cooldown setelah SL: `sl_cooldown_minutes` (default 120) tanpa entry biasa; **kecuali** re-entry stop hunt (§6.1).

Untuk MANAGE:
- `TIGHTEN_SL`: SL baru harus lebih dekat ke harga daripada SL sekarang (tidak pernah melebarkan), minimal 0.3×ATR14(1h) dari harga sekarang. Pada pemicu **rutin**, SL baru yang mengunci ≤ +0.25R (zona BEP) ditolak → TAHAN. Pada pemicu **darurat** boleh.
- TP tidak diubah oleh AI.

Setiap penolakan dicatat beserta alasannya dan ikut dikirim ke Telegram.

### 6.4 Entry dan paper broker

- AI memberi harga entry. Jika |entry − harga sekarang| ≤ 0.1×ATR14(1h) → **market** (fill di harga tick berikutnya + slippage, fee taker). Selain itu → **limit** di harga entry (fee maker), kedaluwarsa setelah 4 jam. Selama ada order pending, ENTRY tidak dipanggil.
- SL = stop-market (fill di harga SL + slippage, fee taker). TP = limit (fee maker).
- Batas waktu: posisi ditutup market setelah `max_hold_hours` (default 24).
- Funding dihitung setiap waktu funding MEXC dengan rate aktual.
- Fee default: taker 0.02%, maker 0.00%, slippage 0.02% (bisa diubah di `.env`/konstanta; **builder memverifikasi** tarif fee MEXC Futures saat ini).
- Equity awal paper default 1.000 USDT per akun (AI dan T1 terpisah).
- Saat start ulang setelah mati: bot memulihkan posisi dari DB dan memutar candle 1m sejak tick terakhir untuk memeriksa apakah SL/TP/limit/likuidasi tersentuh selama mati (bila SL dan TP tersentuh di candle 1m yang sama, anggap SL).
- Paper broker dibuat di balik antarmuka kecil (buka, tutup, ubah SL, posisi) supaya broker MEXC sungguhan bisa ditambahkan kelak — tapi tidak dibangun sekarang.

### 6.5 Kategori entry (untuk diukur terpisah)

Setiap trade akun AI diberi label: `FIRST` (dari pemicu 1h), `REENTRY` (setelah stop hunt), `FLIP` (balik arah dari MANAGE).

### 6.6 Counterfactual "seandainya ditahan"

Setiap kali MANAGE melakukan `CLOSE_NOW`, `PARTIAL_CLOSE`, atau `TIGHTEN_SL` yang lalu kena, bot mensimulasikan bagian posisi yang terpengaruh seolah-olah ditahan dengan SL/TP awal dan batas waktu awal, memakai candle 1m, sampai selesai. Hasil disimpan dalam R. Dashboard menampilkan total "AI manajemen vs tahan".

### 6.7 Pembanding T1 (tanpa AI)

Akun paper terpisah yang menjalankan **aturan sinyal** T1 seperti divalidasi di project lama:
- Order stop di kanal Donchian 55 candle 4h (high untuk LONG, low untuk SHORT), SL 2×ATR14(4h), TP 5R, maks 168 jam, risk 1%.
- Tanpa rem harian dan tanpa batas 24 jam (supaya aturannya sama dengan yang divalidasi).
- **T1 dieksekusi lewat paper broker yang sama dengan akun AI** (fill dari tick, fee/slippage/funding/leverage/likuidasi sama), supaya perbandingan AI vs T1 adil. Konsekuensinya, hasil per trade bisa sedikit berbeda dari backtest lama (yang punya aturan fill 5m sendiri dan slippage 0.03%).
- Logika sinyal diport dari project lama: `app/core/btc_breakout.py` (`run_breakout`, `LOCKED_PARAMS`). Uji paritas di **tingkat sinyal**: pada candle historis yang sama (seluruh cache Binance dari project lama, `data/btc_klines/binance/` ±25 MB: candle 5m–1D BTCUSDT 2020–2025, funding, premium; **disalin sekali** ke `data/binance/` di project baru supaya tidak bergantung pada folder lama; folder ini tidak masuk git karena besar, dan uji paritas memberi pesan jelas bila datanya belum ada), level stop entry, SL, dan TP harus sama dengan `run_breakout`. Paritas hasil per trade tidak diuji.
- Akun T1 mulai dari nol saat bot baru pertama kali jalan (forward test T1 di project lama baru dimulai 2026-12-14, jadi tidak ada data berarti untuk dibawa).
- Ekspektasi backtest sebagai pembanding di dashboard: PF 1.24, winrate 32%, ±4.6 trade/bulan, avgR +0.165.

### 6.8 Data yang disimpan (MySQL)

Minimal (skema detail diserahkan ke builder):
- `settings` — nilai yang bisa diubah dari halaman Setting.
- `trades` — akun (AI/T1), kategori (FIRST/REENTRY/FLIP), arah, entry, SL awal, SL sekarang, TP, qty, leverage, status (PENDING/OPEN/CLOSED/CANCELLED/EXPIRED), waktu buka/tutup, harga keluar, alasan keluar (SL/TP/TIME/AI_CLOSE/LIQUIDATION/…), fee, funding, PnL USDT, **R**, alasan AI saat entry.
- `trade_events` — partial close, perubahan SL, dll., dengan tautan ke keputusan AI.
- `ai_decisions` — peran, pemicu, prompt, jawaban mentah, hasil parse, diterima/ditolak penjaga + alasan, token, latensi, model.
- `counterfactuals` — per tindakan MANAGE: R aktual vs R seandainya ditahan.
- `equity_snapshots` dan `oi_snapshots`.

R = PnL bersih (setelah fee & funding) ÷ risk awal USDT.

### 6.9 Dashboard (satu halaman)

```
┌ BTC AI Bot (PAPER) ── Bot: AKTIF ── Equity AI: 1,023.4 | T1: 1,004.1 ┐
│ Posisi aktif: LONG @ 101,250  SL 100,400  TP 102,900  +0.42R  3j    │
│   alasan AI: ...                    Rem: entry 2/5, streak 0/3, -0.8%/5% │
├ Statistik ───────────────────────────────────────────────────────────┤
│              Trade  Win%  Total R  Avg R  PF    Max DD               │
│ AI (semua)    18    44%   +3.1R   +0.17  1.31  -4.0R                 │
│   FIRST       12    ...                                              │
│   REENTRY      4    ...                                              │
│   FLIP         2    ...                                              │
│ T1             3    ...                                              │
│ AI manajemen vs tahan: 7 tindakan, +1.4R                             │
├ Riwayat trade (dengan alasan AI) ────────────────────────────────────┤
├ Keputusan AI terakhir (termasuk yang ditolak penjaga) ───────────────┤
└──────────────────────────────────────────────────────────────────────┘
```
**Tampilan (permintaan pemilik): modern, dark mode, bukan "AI slop".** Artinya:
- Latar gelap netral (bukan hitam pekat, bukan biru-ungu), satu warna aksen saja; hijau/merah hanya untuk PnL/R dan arah LONG/SHORT.
- Tanpa gradien warna-warni, glassmorphism, glow, emoji sebagai ikon, kartu bersudut besar berbayang tebal, atau hero/banner dekoratif.
- Padat data seperti terminal trading: tipografi rapi (sans-serif untuk teks, angka tabular/monospace untuk harga dan R), hierarki jelas, spasi konsisten, tabel dengan garis tipis.
- Halaman Setting mengikuti gaya yang sama.

Kurva equity sederhana boleh ditambahkan bila murah. Halaman memuat ulang data berkala (polling); tidak wajib WebSocket ke browser.

### 6.10 Halaman Setting (simple)

Nilai di DB, berlaku tanpa restart:
- Bot aktif (on/off) — off = tidak ada entry baru; posisi terbuka tetap dikelola.
- Risk per trade % (1), maks entry/hari (5), maks rugi berturut (3), maks rugi harian % (5), min R:R (1.5), maks lama posisi jam (24), cooldown setelah SL menit (120), jendela re-entry menit (120), maks leverage (20).
- Model LLM (nama model NanoGPT).
- Tombol "Mulai periode paper baru" (reset equity ke modal awal, histori tetap tersimpan dan statistik bisa difilter per periode).

### 6.11 Telegram (satu arah)

Pesan untuk: entry/order dibuat (dengan alasan AI), order kedaluwarsa, tindakan MANAGE (dengan alasan), posisi ditutup (R, alasan keluar), keputusan AI yang ditolak penjaga, rem harian aktif, error (LLM gagal berulang, data feed putus > 1 menit). Trade T1 juga dikirim, diberi label T1.

### 6.12 Cara menilai (untuk pemilik, bukan fitur gate otomatis)

Dashboard menampilkan progres menuju: ≥ 50 trade AI closed, PF dalam R > 1.2, dan lebih baik dari T1. Tidak ada order sungguhan sampai pemilik memutuskan berdasarkan angka ini (versi berikutnya).

## 7. Keputusan yang diambil

**Diputuskan pemilik:** paper-only lokal; pendekatan B; MySQL; NanoGPT (DeepSeek Flash / Qwen 3.6); bot Telegram yang ada; gaya intraday; AI memutuskan entry/SL/TP; AI proaktif memantau posisi; AI tidak boleh melebarkan SL; re-entry setelah stop hunt dan balik arah diizinkan; rem 5 entry/hari, 3 rugi berturut, 5% rugi harian; halaman Setting simple; dashboard posisi/riwayat/statistik R.

**Usulan saya yang diterima atau tidak dibantah:** timeframe keputusan 1h dengan konteks 4h/1D; maks 1 posisi; risk 1%; R:R min 1.5; SL 0.5–3×ATR; leverage dibatasi likuidasi; batas 24 jam; pembanding T1; tindakan MANAGE terbatas (TAHAN/TUTUP/50%/PERKETAT SL) dengan guardrail anti-BEP; counterfactual; folder project baru `experiment/btc-ai-bot`.

**Keputusan saya (bisa dikoreksi):** angka pemicu darurat (1×ATR/15 menit, volume 3×, 20% ke SL, jeda 15 menit); aturan market vs limit (0.1×ATR) dan kedaluwarsa limit 4 jam; hari = WIB; rem hanya memblokir entry baru; "rugi" untuk streak = trade dengan R bersih < 0 (posisi dengan partial dihitung sebagai satu trade); T1 dieksekusi lewat broker yang sama (paritas tingkat sinyal) dan mulai dari nol; fail-safe LLM; fee default; equity awal 1.000 USDT; rahasia di `.env`; dashboard hanya di 127.0.0.1 tanpa login; Telegram satu arah.

## 8. Diserahkan ke builder

- Struktur kode, nama modul, skema tabel detail, migrasi.
- Pustaka: disarankan FastAPI, uvicorn, SQLAlchemy 2 + PyMySQL, httpx, websockets, pydantic, pytest; frontend HTML + JS biasa (tanpa framework build).
- Isi prompt (bahasa, struktur) selama kontrak JSON §6.2 dipatuhi.
- Jumlah candle konteks dan rumus indikator standar.
- Verifikasi endpoint NanoGPT (OpenAI-compatible chat completions) dan endpoint/format WS MEXC.
- Detail simulasi tick (urutan fill dalam tick yang sama, dll.) selama tidak lebih optimis dari kenyataan.
- Pengujian: penjaga risiko, rem harian, paper broker (fill/fee/funding/likuidasi/pemulihan), paritas sinyal T1 dengan project lama, parsing jawaban AI.
