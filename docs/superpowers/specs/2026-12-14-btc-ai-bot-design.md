# BTC AI Bot — Dokumen Desain

Tanggal: 2026-12-14 (revisi 2: trailing/lepas TP, nama komponen, 4 halaman + chart live, login, siap VPS)
Status: Selesai, dikerjakan 2026-12-14, commit `9391325..24fdade` (revisi 2 disetujui dan diimplementasikan; plan: `docs/superpowers/plans/2026-12-14-btc-ai-bot.md`)

## 1. Maksud dan alasan

Bot trading futures **BTC_USDT (MEXC USDT-M perpetual)** gaya **intraday**, di mana **AI (LLM) yang memutuskan**: kapan masuk, SL, TP, memantau posisi berjalan, melepas TP untuk trailing, dan masuk lagi atau balik arah setelah stop hunt/pembalikan. Tujuannya menggantikan pemilik yang biasanya memantau posisi secara manual.

Ini pengganti project lama `experiment/mexc-ai-setup-scanner` (±70 ribu baris, banyak peran AI, multi-pair, dashboard besar), yang ditulis dengan alat lain dan menjadi terlalu besar sebelum ada strategi yang terbukti untung. Project baru ditulis **dari nol dengan Claude Code**: simple, tetapi fiturnya cukup lengkap (dashboard, chart live, audit, setting) seperti yang pemilik sukai dari project lama — tanpa membuat kewalahan. Pelajaran dari project lama dibawa; kodenya tidak (kecuali logika sinyal T1, lihat §6.8).

Data project lama yang membentuk desain ini:
- Paper AI automation 7–11 Des 2026: 34 trade closed, PF dalam R 0.90 (NO-GO). Entry AI "APPROVE" vs "SKIP" tidak berbeda.
- Playbook intraday BTC P1–P3 tidak punya keunggulan di data Binance 2020–2025. Varian T1 di timeframe 1h juga gagal.
- Satu-satunya strategi BTC dengan sedikit keunggulan: **T1** (breakout Donchian 55 candle 4h, SL 2×ATR14, TP 5R, maks 7 hari), PF ±1.24 di Binance 2020–2025 dan MEXC 2026.
- Menggeser SL ke BEP selalu menurunkan hasil; cut manual saat harga 75% menuju SL lebih buruk daripada membiarkan SL kena; risk 1% jauh lebih aman dari 3% (max DD 15% vs 40%); leverage tinggi membuat likuidasi terjadi sebelum SL.

Karena itu bot ini **mengukur sejak hari pertama** apakah AI menambah nilai: AI dibandingkan dengan T1 (tanpa AI), dan tindakan AI pada posisi dibandingkan dengan "seandainya ditahan".

## 2. Sasaran, bukan sasaran, anti-sasaran

**Sasaran**
- Paper trading BTC intraday yang berjalan sendiri, dengan AI memutuskan entry/SL/TP, memantau posisi (termasuk lepas TP + trailing), dan re-entry/balik arah.
- Aturan risiko keras di kode yang tidak bisa dilewati AI.
- Simulasi paper yang realistis (fee, slippage, funding, likuidasi).
- Web app 4 halaman — **Dashboard, Audit, Performa, Setting** — dengan chart BTC live dan pembaruan live lewat WebSocket, dilindungi **login**.
- Notifikasi Telegram untuk setiap keputusan penting.
- Pembanding T1 tanpa AI berjalan paralel; statistik dalam R.
- **Siap dipindah ke VPS** tanpa perubahan kode: pola deploy sama dengan panduan VPS project lama, plus panduan deploy sendiri.

**Bukan sasaran (versi ini)**
- Order sungguhan ke MEXC. Tidak ada kode private API MEXC sama sekali.
- Melakukan deploy ke VPS (yang dibuat: kesiapan + panduan; deploy dilakukan pemilik nanti).
- Pair selain BTC.
- Perintah dari Telegram (hanya notifikasi satu arah).
- Multi-user / peran pengguna (cukup satu akun login).
- Backtest AI di data historis.

**Anti-sasaran (gagal meskipun "jalan")**
- Membengkak seperti project lama: banyak peran AI, banyak mode, banyak halaman. Dua peran AI, empat halaman. Target kode backend ±3–4 ribu baris.
- AI bisa melewati aturan risiko, melebarkan SL, atau menaikkan risk.
- Hasil paper terlalu optimis (tanpa fee/slippage/funding, atau fill yang tidak mungkin).
- Tidak bisa menjawab "apakah AI lebih baik dari T1 / dari menahan posisi?".
- Tampilan "AI slop" (lihat §6.11).
- Dashboard yang bisa dibuka dan diubah tanpa login saat sudah di VPS.

## 3. Batasan

- Python 3.11+, MySQL. Jalan lokal dulu; kelak di VPS Ubuntu 22.04/24.04.
- LLM lewat **NanoGPT** (API OpenAI-compatible) dengan API key pemilik; model saat ini **DeepSeek Flash** atau **Qwen 3.6**. Nama model dan base URL bisa diubah; prompt tidak bergantung pada fitur khusus satu model (tanpa tool calling; jawaban JSON biasa).
- Data harga dari **API publik MEXC Futures** (tanpa API key): REST `https://contract.mexc.com/api/v1/contract/...` dan WebSocket `wss://contract.mexc.com/edge` (mirror `contract.mexc.fm` bila diblokir).
- Bot Telegram sudah ada (token + chat ID dari pemilik).
- Rahasia (NanoGPT key, Telegram token/chat ID, DATABASE_URL, secret sesi) di file `.env`, tidak pernah di database, API, log, atau halaman Setting. Password login disimpan sebagai hash di database.

## 4. Pendekatan yang dipertimbangkan

| | Pendekatan | Untung | Rugi |
|---|---|---|---|
| A | Satu program Python, notifikasi Telegram saja, tanpa web | Paling kecil | Memantau hanya lewat Telegram/log |
| **B (dipilih)** | **Seperti A + web app kecil (Dashboard, Audit, Performa, Setting)** | Bisa lihat chart live, posisi, audit keputusan AI, statistik R, dan ubah setting | Kode lebih banyak; risiko membengkak dijaga anti-sasaran |
| C | Claude Code sendiri yang dijalankan tiap jam dan trading | "Full Claude" secara harfiah | Tidak deterministik, sulit dijaga aturan keras, sulit diuji — ditolak |

Pemilik memilih B dengan MySQL, paper-only, lokal dulu dan siap VPS.

## 5. Nama komponen

Nama yang sama dipakai di kode, log, Telegram, dan web.

**AI (dua peran saja):**

| Nama | Tugas |
|---|---|
| **Entry Agent** | Mencari entry dan menentukan SL/TP. Juga dipanggil untuk re-entry setelah stop hunt (mode REENTRY). |
| **Position Manager** | Memantau posisi: TAHAN, TUTUP SEKARANG, TUTUP 50%, PERKETAT SL, LEPAS TP. Juga memutuskan balik arah. |

**Kode (tanpa AI):**

| Nama | Tugas |
|---|---|
| **Market Feed** | Harga dan candle dari MEXC (REST + WS) |
| **Market Context** | Menyiapkan data pasar yang dikirim ke AI |
| **Trigger Watcher** | Kapan AI dipanggil: candle 1h, darurat, stop hunt |
| **Risk Guard** | Mengecek keputusan AI (sisi SL/TP, jarak SL, R:R, aturan perketat SL / lepas TP) dan menolak yang melanggar |
| **Position Sizer** | Ukuran posisi dari risk % dan leverage aman (likuidasi di belakang SL) |
| **Daily Brake** | Rem harian: maks entry, rugi berturut, rugi harian, cooldown SL |
| **Trailing Stop** | Menggeser SL setelah TP dilepas |
| **Paper Broker** | Simulator order: fill, fee, slippage, funding, likuidasi, batas waktu |
| **T1 Baseline** | Strategi pembanding tanpa AI |
| **Performance Tracker** | Statistik R dan perbandingan AI manajemen vs tahan |
| **Notifier** | Pesan Telegram |

## 6. Desain rinci

### 6.1 Gambaran sistem

Satu proses Python (FastAPI + tugas latar asyncio), **satu worker**:

```
Market Feed (MEXC REST + WS)
      │ tick, candle 1m/5m/15m/1h/4h/1D, funding, holdVol
      ├──────────────► WebSocket browser (/ws): harga, candle, posisi, aktivitas
      ▼
Trigger Watcher ──► Entry Agent / Position Manager (LLM) ──► Risk Guard + Position Sizer + Daily Brake
                                                                   │ lolos / tolak
                                                                   ▼
                                    Paper Broker (akun AI) + Trailing Stop    Paper Broker (akun T1) ◄── T1 Baseline
                                                                   │
                              MySQL ◄── trade, event, keputusan AI, counterfactual, snapshot
                                │
               Web (Dashboard / Audit / Performa / Setting, login)      Notifier (Telegram)
```

### 6.2 Siklus dan pemicu (Trigger Watcher)

Semua pemicu dihitung **kode**. AI hanya dipanggil saat pemicu terjadi (0 token saat sepi).

| Pemicu | Kondisi | Peran AI |
|---|---|---|
| Candle 1h tutup, **tidak ada posisi/order** | Bot aktif, Daily Brake tidak memblokir | **Entry Agent** (ENTRY) |
| Candle 1h tutup, **ada posisi terbuka** | — | **Position Manager** (rutin) |
| **Darurat** saat ada posisi | (a) harga bergerak melawan posisi > 1×ATR14(1h) dalam 15 menit terakhir; (b) volume 5m > 3× rata-rata 20 candle 5m sebelumnya; (c) harga masuk 20% terakhir jarak entry→SL | **Position Manager** (darurat). Jeda min 15 menit antar panggilan darurat per posisi |
| **Stop hunt** | Posisi kena SL, lalu dalam `reentry_window_minutes` (default 120) harga kembali melewati level SL ke arah posisi semula | **Entry Agent** (REENTRY), maks 1× per kejadian SL |

Candle 1h diambil lewat REST beberapa detik setelah candle tutup. Pemicu darurat dan fill dihitung dari tick WS (fallback polling REST tiap ±5 detik bila WS putus).

### 6.3 Kontrak jawaban AI

Semua jawaban **JSON**, divalidasi. Jawaban tidak valid / timeout → 1× retry → bila tetap gagal: Entry Agent = tidak masuk, Position Manager = TAHAN. Setiap panggilan dicatat (§6.9). `reason` ditulis dalam Bahasa Indonesia, ringkas.

**Entry Agent** (ENTRY dan REENTRY):
```json
{"action": "LONG|SHORT|NO_TRADE", "entry": 0, "stop_loss": 0, "take_profit": 0, "reason": "..."}
```
Prompt meminta SL ditaruh di luar level yang jelas jadi sasaran stop hunt (high/low terdekat, angka bulat) dengan jarak minimal berbasis ATR.

**Position Manager**:
```json
{"action": "HOLD|CLOSE_NOW|PARTIAL_CLOSE|TIGHTEN_SL|RELEASE_TP", "new_stop_loss": null,
 "reverse": null, "reason": "..."}
```
- `PARTIAL_CLOSE` = tutup 50%, maksimal sekali per posisi.
- `reverse` (opsional, hanya bersama `CLOSE_NOW`) = objek seperti jawaban Entry Agent untuk **balik arah** langsung.
- `RELEASE_TP` = lepas TP dan pindah ke mode trailing (§6.5).

**Konteks untuk AI** (Market Context; builder boleh menyetel jumlah candle):
- Candle 1h (±48), 4h (±30), 1D (±14) OHLCV.
- Indikator: EMA20/50/200 (1h, 4h), ATR14 (1h, 4h), RSI14, ADX14.
- Level: high/low hari sebelumnya, high/low hari ini, high/low sesi Asia/London/NY, open mingguan, angka bulat terdekat (hari UTC).
- Funding rate + waktu funding berikutnya; perubahan open interest (holdVol) 1h/4h.
- Untuk Position Manager / REENTRY: detail posisi (arah, entry, SL awal & sekarang, TP atau "trailing", R berjalan, umur, pemicu) atau detail SL yang baru kena.
- Status bot: equity, entry hari ini, rugi berturut, ringkasan 5 trade terakhir.

### 6.4 Risk Guard, Position Sizer, Daily Brake (kode, tidak bisa dilewati AI)

Untuk entry, re-entry, dan balik arah:
- SL wajib dan di sisi yang benar; TP wajib dan di sisi yang benar.
- Jarak SL antara 0.5× dan 3× ATR14(1h).
- R:R (ke TP) ≥ `min_rr` (default 1.5).
- Position Sizer: risk = `risk_per_trade_pct` (default 1%) × equity; qty = risk ÷ jarak SL. Risk **tidak pernah** dinaikkan untuk re-entry.
- Leverage (isolated): terendah yang cukup untuk margin ≤ equity, maks `max_leverage` (default 20), dan harga likuidasi di belakang SL + bantalan 0.2%. Tidak mungkin → tolak.
- Maks 1 posisi (atau 1 order pending) per akun. Untuk T1, sepasang level stop beli/jual berlaku sebagai satu-batal-yang-lain dan bukan order pending di broker.
- Daily Brake (hari = 00:00–24:00 **WIB**):
  - maks `max_entries_per_day` entry (default **5**; FIRST, REENTRY, FLIP semua dihitung, termasuk limit yang kedaluwarsa);
  - berhenti setelah `max_losing_streak` rugi berturut-turut hari itu (default **3**; rugi = R bersih < 0, posisi dengan partial dihitung satu trade);
  - berhenti bila rugi terealisasi hari ini ≥ `max_daily_loss_pct` (default **5%**) dari equity awal hari;
  - cooldown setelah SL: `sl_cooldown_minutes` (default 120) tanpa entry FIRST; REENTRY dikecualikan.
  Rem hanya memblokir entry baru; posisi terbuka tetap dikelola sampai selesai.

Untuk Position Manager:
- `TIGHTEN_SL`: SL baru harus lebih dekat ke harga daripada SL sekarang (tidak pernah melebarkan), minimal 0.3×ATR14(1h) dari harga. Pada pemicu **rutin**, SL baru yang mengunci ≤ +0.25R (zona BEP) ditolak. Pada pemicu **darurat** boleh.
- `RELEASE_TP`: hanya bila R berjalan ≥ **+1.5R**, sekali per posisi, tidak bisa dikembalikan.
- TP tidak bisa diubah AI selain lewat `RELEASE_TP`.

Setiap penolakan dicatat dengan alasan dan dikirim ke Telegram.

### 6.5 Lepas TP dan Trailing Stop

Saat `RELEASE_TP` diterima:
1. TP dihapus.
2. SL langsung dikunci minimal **+1R**: `sl = max(sl_sekarang, entry + 1R)` untuk LONG (cermin untuk SHORT).
3. Sejak itu **Trailing Stop** (kode) di setiap candle 1h tutup: kandidat = harga terbaik sejak dilepas − 1.5×ATR14(1h) (LONG; cermin untuk SHORT); `sl = max(sl_sekarang, kandidat)`. SL tidak pernah mundur.
4. Position Manager tetap dipanggil seperti biasa dan boleh PERKETAT SL lebih jauh atau TUTUP SEKARANG.
5. Batas waktu `max_hold_hours` tetap berlaku. Exit oleh trailing dicatat dengan alasan `TRAIL`.

### 6.6 Entry dan Paper Broker

- AI memberi harga entry. Jika |entry − harga sekarang| ≤ 0.1×ATR14(1h) → **market** (fill di harga tick berikutnya + slippage, fee taker); jarak SL/R:R dihitung dari harga sekarang. Selain itu → **limit** di harga entry (fee maker), harus di sisi yang benar dari harga, kedaluwarsa setelah 4 jam. Selama ada order pending, Entry Agent tidak dipanggil.
- SL = stop-market (fill di harga tick saat tersentuh + slippage, fee taker — bukan di level SL bila harga melompat). TP = limit (fee maker). Likuidasi diperiksa sebelum SL.
- Batas waktu: posisi ditutup market setelah `max_hold_hours` (default 24), dihitung dari waktu fill dan disimpan per trade (mengubah setting tidak memengaruhi trade terbuka).
- Funding dihitung setiap waktu funding MEXC dengan rate aktual.
- Fee default: taker 0.02%, maker 0.00%, slippage 0.02% (di `.env`; **builder memverifikasi** tarif MEXC Futures saat ini).
- Equity awal paper default 1.000 USDT per akun (AI dan T1 terpisah).
- Saat start ulang setelah mati: posisi dipulihkan dari DB dan candle 1m sejak tick terakhir diputar ulang untuk SL/TP/limit/likuidasi/kedaluwarsa/batas waktu (bila SL dan TP tersentuh di candle 1m yang sama, anggap SL). Pemicu AI tidak diputar ulang.
- Paper Broker berada di balik antarmuka kecil supaya broker MEXC sungguhan bisa ditambahkan kelak — tidak dibangun sekarang.

Kategori trade akun AI: `FIRST` (pemicu 1h), `REENTRY` (setelah stop hunt), `FLIP` (balik arah).

### 6.7 Performance Tracker: AI manajemen vs tahan

Untuk setiap trade di mana Position Manager melakukan tindakan non-TAHAN yang diterima (TUTUP, TUTUP 50%, PERKETAT SL, LEPAS TP), dihitung skenario "seandainya ditahan": posisi penuh sejak tindakan pertama itu, dengan SL/TP awal dan batas waktu awal, memakai candle 1m, termasuk fee, tanpa funding. Disimpan R aktual vs R jika ditahan; ditampilkan di Dashboard, Audit (per trade), dan Performa (total).

### 6.8 T1 Baseline

Akun paper terpisah yang menjalankan **aturan sinyal** T1 seperti divalidasi di project lama:
- Order stop di kanal Donchian 55 candle 4h tertutup (high untuk LONG, low untuk SHORT), dipasang ulang setiap close 4h saat flat. SL = 2×ATR14(4h) dari harga isi, TP 5R, maks 168 jam, risk 1%.
- Tanpa Daily Brake dan tanpa batas 24 jam.
- Dieksekusi lewat **Paper Broker yang sama** dengan akun AI (fill tick, fee/slippage/funding/leverage/likuidasi sama) supaya perbandingan adil. Hasil per trade bisa sedikit berbeda dari backtest lama.
- Logika sinyal diport dari `app/core/btc_breakout.py` project lama (`run_breakout`, `LOCKED_PARAMS`). Uji paritas di **tingkat sinyal** memakai seluruh cache Binance project lama (`data/btc_klines/binance/`, ±25 MB: candle 5m–1D BTCUSDT 2020–2025, funding, premium) yang **disalin sekali** ke `data/binance/` project baru (tidak masuk git; uji memberi pesan jelas bila data belum ada). Saat bot jalan, T1 memakai data live MEXC.
- Akun T1 mulai dari nol saat bot pertama kali jalan.
- Ekspektasi backtest sebagai pembanding: PF 1.24, winrate 32%, ±4.6 trade/bulan, avgR +0.165.

### 6.9 Data (MySQL)

Minimal (skema detail diserahkan ke builder):
- `settings`, `bot_state` (kunci-nilai), `accounts` (AI/T1: saldo, awal periode).
- `trades` — akun, kategori, arah, jenis order, status, entry, SL awal/sekarang, TP (null setelah dilepas), qty, leverage, harga likuidasi, risk USDT, waktu buat/isi/batas/tutup, harga & alasan keluar (SL/TP/TRAIL/TIME/AI_CLOSE/LIQUIDATION/EXPIRED), fee, funding, PnL, **R**, alasan Entry Agent.
- `trade_events` — fill, partial, perubahan SL (oleh Position Manager atau Trailing Stop), lepas TP, exit; dengan tautan ke keputusan AI. Dipakai untuk penanda di chart Audit.
- `ai_decisions` — peran, pemicu, prompt, jawaban mentah, hasil parse, diterima/ditolak + alasan, token, latensi, model.
- `counterfactuals`, `equity_snapshots`, `oi_snapshots`.
- `users` (satu akun: username, hash password) dan `sessions` (token sesi, kedaluwarsa).
- Perubahan skema lewat **migrasi bernomor** (Alembic disarankan), dijalankan saat deploy/start, supaya update di VPS aman.

R = PnL bersih (setelah fee & funding) ÷ risk awal USDT.

### 6.10 Web app

Semua halaman di belakang login kecuali `/login` dan `/api/health`. Data awal lewat REST JSON; pembaruan live lewat **WebSocket `/ws`** (juga butuh sesi) yang mendorong: tick harga, update candle chart, perubahan posisi/order, aktivitas baru (keputusan AI, penolakan Risk Guard, event broker), status feed/bot. Browser menyambung ulang otomatis.

**Navigasi:** BTC AI Bot · paper · Dashboard · Audit · Performa · Setting · (kanan) status bot, status feed, harga BTC, logout.

**Dashboard**
- Chart BTC live (pilihan 1m / 5m / 15m / 1h / 4h): candle + volume; garis entry, SL, TP (atau SL trailing) posisi aktif; penanda entry Entry Agent, aksi Position Manager, exit untuk trade dalam rentang chart.
- Kartu Posisi AI (arah, kategori, entry, SL sekarang/awal, TP atau "trailing", size & leverage, R berjalan, umur/batas, alasan Entry Agent).
- Kartu T1 Baseline (posisi, atau level stop beli/jual yang sedang terpasang).
- Kartu Daily Brake (entry x/5, rugi berturut x/3, PnL hari ini x%/−5%, waktu reset).
- Aktivitas terbaru (Entry Agent, Position Manager, Risk Guard, Trailing Stop, Paper Broker) dengan alasan.
- Ringkas periode ini: AI, T1, AI manajemen vs tahan.

**Audit**
- Daftar trade dengan filter akun (AI/T1), kategori, hasil, rentang waktu.
- Pilih trade → chart di sekitar trade itu (candle 5m/15m otomatis sesuai lama trade) dengan penanda setiap keputusan: entry, TAHAN, PERKETAT SL, TUTUP 50%, LEPAS TP, exit; garis SL bertangga mengikuti perubahan SL; garis TP awal.
- Jejak keputusan: semua panggilan AI untuk trade itu (waktu, peran, pemicu, aksi, alasan, ditolak/diterima), gerakan Trailing Stop, event broker.
- Perbandingan aktual vs jika ditahan.
- Daftar terpisah "Keputusan tanpa trade": panggilan Entry Agent yang NO_TRADE, ditolak Risk Guard, atau gagal (filter peran/status).

**Performa**
- Kurva equity AI vs T1 (R kumulatif) sepanjang periode paper.
- Tabel: AI, AI FIRST / REENTRY / FLIP, T1, ekspektasi backtest T1 — trade, win%, total R, avg R, PF, max DD.
- AI manajemen vs tahan (jumlah, R aktual, R jika ditahan, selisih), per jenis tindakan.
- Progres menuju kriteria evaluasi: ≥ 50 trade AI, PF R > 1.2, lebih baik dari T1. Biaya LLM (token) per trade.
- Pilihan periode paper (sekarang / sebelumnya / semua).

**Setting (simple)** — nilai di DB, berlaku tanpa restart:
- Bot aktif (on/off) — off = tidak ada entry baru; posisi terbuka tetap dikelola.
- Risk per trade % (1), maks entry/hari (5), maks rugi berturut (3), maks rugi harian % (5), min R:R (1.5), maks lama posisi jam (24), cooldown setelah SL menit (120), jendela re-entry menit (120), maks leverage (20), equity awal paper (1000).
- Model LLM (nama model NanoGPT).
- Tombol "Mulai periode paper baru": satu periode bersama untuk akun AI dan T1. Hanya bisa dipakai bila **kedua akun** tidak punya posisi terbuka atau order pending (level stop T1 yang sedang terpasang bukan order dan tetap berlaku). Saldo kedua akun kembali ke modal awal; histori tetap dan bisa difilter per periode. Bila T1 sedang memegang posisi, tombol nonaktif dengan keterangan alasannya.
- Ganti password.

### 6.11 Tampilan (pilihan pemilik: palet A "Terminal klasik")

Diganti oleh [spec tampilan gaya X](2026-12-15-ui-gaya-x-design.md).

- Warna: latar `#131722`, panel `#1a1e29`, garis `#2a2e39`, teks `#d1d4dc`, teks redup `#787b86`, naik `#26a69a`, turun `#ef5350`, aksen `#5d7bd6` hanya untuk tab aktif/fokus/tombol utama.
- Font biasa (Inter / system-ui) untuk semua teks dan angka, dengan `font-variant-numeric: tabular-nums`; tanpa font dari CDN.
- Warna hanya dipakai untuk naik/turun, LONG/SHORT, dan PnL/R. Tanpa badge berwarna, gradien, glow, glassmorphism, emoji sebagai ikon, bayangan tebal, atau banner dekoratif.
- Padat data seperti terminal trading: panel bergaris tipis, radius kecil (4px), tabel rapi, hierarki jelas.
- Chart: **Lightweight Charts (TradingView, Apache-2.0)** yang file-nya disimpan di dalam project (bukan CDN), warna mengikuti palet.
- Mockup acuan: `.superpowers/brainstorm/*/content/dashboard-audit.html` (susunan) dan `palette-options.html` opsi A (warna).

### 6.12 Login

- Satu akun. Password di-hash (PBKDF2-SHA256 dari pustaka standar, salt acak, iterasi tinggi) di tabel `users`.
- Akun dibuat/diganti lewat perintah terminal (mis. `python -m bot.cli set-password`) dan bisa diganti dari halaman Setting (wajib password lama).
- Login membuat sesi acak di tabel `sessions` (kedaluwarsa 7 hari), dikirim sebagai cookie `HttpOnly`, `SameSite=Lax`, `Secure` bila `COOKIE_SECURE=true` (di VPS dengan HTTPS). Logout menghapus sesi. Ganti password menghapus semua sesi lain.
- Perlindungan tebak password: setelah 5 gagal berturut-turut, login dikunci 5 menit.
- Semua API yang mengubah data (POST) memakai sesi + pemeriksaan `Origin` untuk mencegah CSRF.

### 6.13 Telegram (Notifier, satu arah)

Pesan diawali `[PAPER]` dan nama komponen, mis. `[PAPER] Position Manager: TUTUP SEKARANG — …` atau `[PAPER] Risk Guard menolak Entry Agent: R:R 1.2 < 1.5`. Untuk: entry/order dibuat (alasan AI), fill, order kedaluwarsa, tindakan Position Manager, lepas TP, posisi ditutup (R, alasan keluar), penolakan Risk Guard, Daily Brake aktif (sekali per alasan per hari), error (AI gagal 3× berturut, data feed putus > 1 menit dan pulih). Trade T1 diberi label T1 Baseline.

### 6.14 Siap VPS

Mengikuti aturan panduan VPS project lama (`docs/vps_deployment_guide.md`), disesuaikan:
- Uvicorn **`--workers 1`** (loop bot in-memory tidak boleh ganda).
- App listen di **`127.0.0.1`** saja; di VPS di belakang **Caddy** (disarankan, HTTPS + `wss://` otomatis) atau Nginx; port app tidak dibuka ke publik. Uvicorn dengan `--proxy-headers --forwarded-allow-ips=127.0.0.1`.
- Endpoint **`/api/health`** (tanpa login): status DB, feed, loop bot.
- File **systemd** contoh (auto restart, `EnvironmentFile=.env`, user non-root).
- Migrasi DB bernomor dijalankan saat start.
- Semua waktu disimpan UTC; tampilan web memakai WIB.
- `docs/deploy-vps.md` (Bahasa Indonesia): persiapan VPS & firewall, MySQL & user DB, clone + venv + `.env`, migrasi + buat akun login, systemd, Caddy/Nginx (termasuk tanpa domain via `sslip.io`), verifikasi, update dari git, backup MySQL harian.
- Region VPS disarankan Singapura/Tokyo/Hong Kong (dekat MEXC).

## 7. Keputusan yang diambil

**Diputuskan pemilik:** paper-only; lokal dulu, siap VPS; pendekatan B; MySQL; NanoGPT (DeepSeek Flash / Qwen 3.6); bot Telegram yang ada; gaya intraday; AI memutuskan entry/SL/TP; AI proaktif memantau posisi; AI tidak boleh melebarkan SL; re-entry setelah stop hunt dan balik arah diizinkan; rem 5 entry/hari, 3 rugi berturut, 5% rugi harian; lepas TP + trailing; nama komponen §5; 4 halaman (Dashboard, Audit dengan chart bertitik, Performa, Setting) + WebSocket live; palet A; login.

**Usulan saya yang diterima atau tidak dibantah:** timeframe keputusan 1h dengan konteks 4h/1D; maks 1 posisi; risk 1%; R:R min 1.5; SL 0.5–3×ATR; leverage dibatasi likuidasi; batas 24 jam; pembanding T1 seperti aslinya (4h); tindakan Position Manager terbatas dengan guardrail anti-BEP; counterfactual; folder project `experiment/btc-ai-bot`; Lightweight Charts tersimpan lokal; aturan VPS dari panduan lama.

**Keputusan saya (bisa dikoreksi):** angka pemicu darurat (1×ATR/15 menit, volume 3×, 20% ke SL, jeda 15 menit); market vs limit (0.1×ATR), kedaluwarsa limit 4 jam; syarat lepas TP (≥ +1.5R, kunci +1R, trailing 1.5×ATR 1h tiap close 1h); hari rem = WIB, level pasar = UTC; rem hanya memblokir entry baru; definisi rugi untuk streak; fail-safe LLM; fee default; equity awal 1.000 USDT; T1 lewat broker yang sama (paritas sinyal) dan mulai dari nol; counterfactual per trade sejak tindakan pertama; periode paper bersama AI+T1, hanya bisa dimulai saat kedua akun flat; rahasia di `.env`; sesi login 7 hari, kunci 5 menit setelah 5 gagal; Telegram satu arah.

## 8. Diserahkan ke builder

- Struktur kode, nama modul, skema tabel detail, isi migrasi.
- Pustaka: FastAPI, uvicorn, SQLAlchemy 2 + PyMySQL, Alembic, httpx, websockets, pydantic, pytest; frontend HTML + CSS + JS biasa (tanpa framework build) + Lightweight Charts lokal.
- Isi prompt selama kontrak JSON §6.3 dipatuhi.
- Jumlah candle konteks dan rumus indikator standar.
- Verifikasi endpoint NanoGPT, endpoint/format WS MEXC (termasuk `push.kline` untuk chart), batas candle per request, dan tarif fee.
- Detail simulasi tick selama tidak lebih optimis dari kenyataan.
- Detail tata letak tiap halaman selama isi §6.10 dan aturan tampilan §6.11 dipenuhi.
- Pengujian: Risk Guard, Daily Brake, Position Sizer, Paper Broker (fill/fee/funding/likuidasi/pemulihan), Trailing Stop, paritas sinyal T1, parsing jawaban AI, login/sesi/CSRF, API web.
