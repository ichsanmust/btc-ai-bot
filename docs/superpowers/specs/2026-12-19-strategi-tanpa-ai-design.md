# Strategi tanpa AI (R1, R1-NY) dan backtest 2020–2025 — desain

Status: Selesai (2026-12-19; R1 dan R1-NY tidak lolos, T1 tetap satu-satunya yang untung)

## 1. Maksud

Pemilik trader intraday dan memegang posisi maksimal 4–5 jam. Peluang yang paling ingin diambil ada di sesi New York, yang jatuh malam hari WIB, saat pemilik sudah tidur. Pemilik ingin bot yang mengerjakan bagian itu **dengan aturan tetap, tanpa AI**.

Bot sekarang memakai AI (Entry Agent dan Position Manager lewat NanoGPT). Tapi isi prompt Entry Agent sebagian besar sudah berupa aturan: tren 4h dari EMA, tren 1D, level sebagai dasar SL, dan batas R:R. Hasil replay 17 Des menunjukkan versi AI terbaik (entry-tighten) rata-ratanya −0.004R per trade, jadi praktis impas. AI juga membawa biaya token, gangguan NanoGPT, dan keputusan yang tidak bisa diulang persis.

Karena itu aturan di prompt diterjemahkan jadi kode, lalu diuji di data Binance 2020–2025. Data 6 tahun bisa dijalankan dalam hitungan menit, gratis, dan bisa diulang.

Ini **riset dulu**. Strategi baru masuk bot hanya setelah lolos backtest dan disetujui pemilik. Paper test AI vs T1 yang sedang jalan tidak diubah (keputusan 16 Des: fokus paper test, tidak menambah mode baru dulu).

## 2. Sasaran, bukan sasaran, anti-sasaran

**Sasaran**
- Tiga strategi diuji dengan aturan biaya yang sama:
  - **R1:** aturan Entry Agent dan Position Manager versi entry-tighten diterjemahkan jadi kode. Batas posisi 24 jam seperti bot sekarang.
  - **R1-NY:** R1 dengan dua perubahan: entry hanya di sesi NY, dan posisi maksimal 5 jam.
  - **T1:** patokan, aturan yang sama dengan `bot/engine/t1_baseline.py`.
- Satu perintah CLI menjalankan backtest, satu perintah lagi mencari parameter.
- Hasil berupa laporan HTML: tabel per strategi dan per periode, kurva R kumulatif, dan daftar trade.
- Kriteria lolos ditetapkan sebelum melihat hasil (§6).

**Bukan sasaran**
- Memasang strategi ke bot live, membuat akun paper ketiga, atau mengubah halaman web. Itu spec terpisah setelah ada pemenang.
- Mengubah AI, prompt, Risk Guard, atau T1 yang sedang jalan.
- Order sungguhan. Bot tetap paper saja.

**Anti-sasaran** (gagal walaupun "jalan")
- **Curve-fitting:** parameter disetel sampai bagus di semua data, lalu gagal di live. Data 2024–2025 tidak boleh dipakai saat mencari parameter.
- **Mengintip masa depan:** sinyal memakai candle yang belum tutup, atau SL dan TP kena di candle yang sama dengan entry tanpa aturan urutan yang konservatif.
- **Biaya terlalu ringan:** fee, slippage, atau funding tidak dihitung. Ini yang membuat posisi pendek tampak untung padahal tidak.
- **Logika berbeda dari bot:** backtest memakai aturan Risk Guard, ukuran posisi, atau Trailing Stop yang berbeda dari bot. Akibatnya hasil bagus tidak bisa dipasang apa adanya.

## 3. Batasan

- Data: `data/binance/` (candle BTCUSDT 5m, 15m, 30m, 1h, 4h, 1D, funding, premium, 2020–2025). Tidak masuk git. Tes yang butuh data memberi pesan jelas bila data tidak ada, sama seperti tes paritas T1.
- Tidak ada LLM, tidak ada database MySQL, tidak ada Telegram, tidak ada port web.
- Biaya memakai `FeeConfig` bot (taker, maker, slippage dari konfigurasi yang sama) dan funding historis dari `BTCUSDT_funding.json.gz`.
- Risk 1% per trade, ekuitas awal 1.000 USDT, maksimal 1 posisi. Hasil utama dalam R, jadi ekuitas hanya untuk kurva.
- Fungsi bot dipakai ulang langsung bila bisa: `bot/market/indicators.py` (EMA, ATR, RSI, ADX), `bot/risk_guard.py`, `bot/position_sizer.py`, `bot/trailing.py`, dan `t1_arm` dari `bot/engine/t1_baseline.py`.

## 4. Pendekatan yang dipertimbangkan

| Pendekatan | Kelebihan | Kekurangan |
|---|---|---|
| **A. Simulator cepat sendiri** (loop candle 5m, tanpa database) | 6 tahun selesai dalam hitungan detik sampai menit, sehingga pencarian parameter bisa dilakukan | Mesin eksekusinya bukan Paper Broker asli, jadi bisa sedikit berbeda dari bot |
| **B. Pasang aturan sebagai "LLM palsu" di replay driver** | Mesin bot persis sama (AIRunner, Paper Broker, SQLite) | Replay commit ke database setiap tick. 6 tahun data jadi berjam-jam per run, dan pencarian parameter tidak mungkin |
| **C. Gabungan:** A untuk riset dan pencarian parameter, lalu pemenangnya dicek ulang dengan B di jendela replay 14 hari | Cepat dan tetap terbukti sama dengan mesin bot | Dua jalur yang harus dijaga sama, tetapi jalur B hanya cek akhir |

**Pilihan: C** (keputusan Claude, pemilik menyerahkan cara pembuatannya). A saja berisiko terkena anti-sasaran "logika berbeda dari bot". B saja terlalu lambat. Cek paritas di C dilakukan di jendela replay yang sudah ada (`bot/replay/windows.json`): jumlah trade dan R per trade dari simulator A harus mendekati hasil replay B.

## 5. Aturan strategi

Semua waktu sinyal memakai candle yang **sudah tutup**. Indikator dihitung dengan fungsi bot yang sama seperti di `bot/market/context.py`.

### 5.1 R1 (aturan Entry Agent sebagai kode)

Dicek setiap candle 1h tutup, hanya bila tidak ada posisi, Daily Brake tidak aktif, dan cooldown setelah SL sudah lewat (`sl_cooldown_minutes`, default 120).

**Syarat LONG** (SHORT kebalikannya):
1. **Tren 4h:** close 1h terakhir > EMA20 4h, dan EMA20 4h > EMA50 4h.
2. **Tren 1D:** dari candle 1D yang sudah tutup, high tertinggi dan low terendah N hari terakhir lebih tinggi daripada N hari sebelumnya. Parameter `n_days_1d`, default 3.
3. **Level dasar:** ada support di bawah harga dalam jarak 0.5–3×ATR14 1h, yaitu level yang **paling dekat** dari:
   - low hari sebelumnya (hari UTC);
   - low sesi Asia atau London hari ini, dengan definisi `SESSIONS` di `bot/market/context.py` (jam UTC: Asia 0–8, London 8–16). Bila spec ini dan `context.py` berbeda, `context.py` yang dipakai;
   - swing low 1h, yaitu low yang lebih rendah dari `swing_k` candle di kiri dan kanannya (default 3);
   - EMA20 1h atau EMA50 1h.

   Bila tidak ada level dalam rentang itu, tidak ada entry.

**Entry, SL, TP:**
- Entry market di harga open candle 5m berikutnya, ditambah slippage sesuai `FeeConfig`.
- SL = level − `sl_buffer_atr` × ATR14 1h (default 0.2). Bila angka bulat kelipatan 1.000 berada di antara SL dan level, SL ditaruh di bawah angka bulat itu dengan buffer yang sama. Jarak akhir harus 0.5–3×ATR. Bila tidak, entry dibatalkan.
- TP = entry + `tp_r` × jarak SL (default 2.0, tidak boleh di bawah `min_rr`).
- Ukuran posisi dari `position_sizer.size_order`. Sinyal juga harus lolos `risk_guard` seperti entry AI.

**Batas harian:** Daily Brake dengan setting default bot (maksimal 5 entry per hari, 3 kali rugi berturut-turut, rugi harian 5%, hari WIB). Sasaran prompt "1–2 trade per hari" tidak dijadikan aturan keras. Jumlah trade dilaporkan saja.

**Re-entry stop hunt:** tidak dipakai di versi pertama, supaya aturannya sederhana. Bisa jadi varian nanti.

### 5.2 Pengelolaan posisi R1 (pengganti Position Manager)

Diperiksa setiap candle 1h tutup (R1-NY: setiap candle 15m tutup). Ambang +1.0R dan +1.5R diukur dari **close** candle pemeriksaan itu, bukan high/low di dalam candle, sama seperti Position Manager yang melihat harga saat HOUR_CLOSE. SL dan TP sendiri tetap bisa kena di setiap tick 5m di antara pemeriksaan. Aturannya memakai guardrail yang sudah ada di kode:
1. **Kunci untung:** bila posisi sudah ≥ +1.0R, SL dipindah ke fill ± 0.51R dan minimal 0.31×ATR dari harga, yaitu batas bawah `routine_tighten_sl_range` entry-tighten. Risk Guard menolak kunci ≤ 0.5R. Hanya sekali dan tidak pernah melebar.
2. **Lepas TP:** bila posisi sudah ≥ +1.5R, TP dilepas, SL dikunci minimal +1R, lalu Trailing Stop 1.5×ATR 1h jalan di setiap candle 1h tutup (`bot/trailing.py`). Parameter on/off `release_tp`, default on.
3. **Batas waktu:** ditutup di harga pasar setelah `max_hold_hours` dihitung dari waktu fill (R1: 24), diperiksa setiap tick seperti Paper Broker.

Tidak ada tutup 50%, tidak ada tutup karena "rasa", dan tidak ada balik arah.

### 5.3 R1-NY

Sama seperti R1, dengan perbedaan:
- **Entry hanya di jam sesi NY**, dihitung dalam zona waktu `America/New_York` supaya pergantian musim panas dan musim dingin AS ikut terhitung. Default 08:00–12:00 NY (sinyal dicek di candle 1h yang tutup dalam rentang itu). Di WIB ini sekitar 19:00/20:00 sampai 23:00/24:00.
- `max_hold_hours` = 5.
- Maksimal 1 entry per sesi NY. Daily Brake tetap memakai hari WIB seperti bot. Jendela NY yang melewati tengah malam WIB disengaja: begitulah bot live akan berperilaku.
- **Pengecekan sinyal per candle 15m**, bukan 1h, supaya entry bisa terjadi di dalam jam sibuk NY. Tren 4h dan 1D tetap dari candle 4h dan 1D yang sudah tutup. Level dan ATR tetap 1h.

### 5.4 T1

Tidak diubah: `t1_arm` (Donchian 55 candle 4h, SL 2×ATR14 4h, TP 5R, maksimal 7 hari), tanpa Daily Brake.

Cek kebenaran simulator lewat T1, dalam dua lapis:
- **Sinyal (keras):** level stop beli/jual T1 di simulator sama persis dengan referensi project lama (`tests/reference/legacy_btc_breakout.py`), seperti `tests/test_t1_parity.py`.
- **Hasil (petunjuk):** angka acuan `T1_EXPECTED` di `bot/performance.py` (PF 1.24, win 32.2%, 4.6 trade per bulan, rata-rata +0.165R) berasal dari project lama dengan model biaya yang mungkin berbeda. Jumlah trade per bulan harus dalam ±10% dan PF dalam ±0.15. Selisih di luar itu harus dijelaskan di laporan (misalnya fee atau funding) sebelum hasil dipercaya, tetapi tidak menghentikan pekerjaan.

## 6. Simulasi dan kriteria lolos

**Eksekusi di simulator A:**
- Harga bergerak di dalam candle 5m mengikuti `tick_path` replay (open → ekstrem yang lebih dekat → ekstrem lain → close), supaya urutan SL dan TP sama dengan replay.
- Bila SL dan TP sama-sama tersentuh di satu candle 5m, urutan mengikuti jalur itu.
- SL, TP, dan Trailing kena dengan fee taker dan slippage. Funding dibayar atau diterima di setiap jam settlement historis selama posisi terbuka.
- Likuidasi tidak dimodelkan terpisah. Leverage mengikuti `position_sizer`, yang sudah membatasi leverage agar likuidasi lebih jauh dari SL.

**Periode:**
- **In-sample (IS):** 2020-01-01 sampai 2023-12-31. Hanya di sini parameter dicari.
- **Out-of-sample (OOS):** 2024-01-01 sampai 2025-12-31 (sampai data terakhir). Dijalankan **sekali** dengan parameter terpilih.

**Pencarian parameter (IS saja):** grid kecil, maksimal ±200 kombinasi per strategi:
- `n_days_1d` {2, 3, 5}
- `sl_buffer_atr` {0.1, 0.2, 0.3}
- `tp_r` {1.5, 2, 2.5, 3}
- `release_tp` {on, off}
- R1-NY saja: jendela sesi {08–11, 08–12, 09–13 NY}

R1: 3×3×4×2 = 72 kombinasi. R1-NY memakai `release_tp` hasil pilihan R1, sehingga 3×3×4×3 = 108 kombinasi. (Koreksi saat menulis plan: `lock_r` dihapus dari grid karena nilai 0.3 melanggar Risk Guard.)

Pilihan parameter **bukan yang PF tertinggi**, tetapi yang tetangganya di grid juga bagus. Tetangga adalah kombinasi yang berbeda satu langkah di satu parameter (nilai sebelah di daftar; untuk on/off, nilai lainnya). Skor = median PF kombinasi itu dan semua tetangganya. Kombinasi dengan kurang dari 200 trade di IS tidak dipilih. Tujuannya menghindari puncak sempit.

**Kriteria lolos** (semua harus terpenuhi):
1. PF > 1.2 di IS **dan** di OOS.
2. Minimal 100 trade di OOS.
3. Max drawdown OOS ≤ 15R.
4. R per trade OOS lebih baik dari T1 di periode yang sama.
5. Hasil tidak hanya dari satu tahun: R total positif di minimal 4 dari 6 tahun kalender.

Kriteria dinilai **per strategi, masing-masing**. T1 dibandingkan apa adanya, tanpa syarat jumlah trade minimal. Bila R1 dan R1-NY sama-sama lolos, keduanya dilaporkan dan dicek paritas. Pilihan mana yang masuk bot diputuskan pemilik dari laporan.

Bila tidak ada yang lolos, itu hasil yang sah: laporan tetap dibuat, bot tidak diubah.

**Perhitungan R dan penolakan:**
- 1R = `risk_usdt` dari `size_order` (1% ekuitas saat entry). Karena qty = risk / jarak SL, risiko nyata sama dengan 1R. Fee dan funding mengurangi R.
- Sinyal yang ditolak Risk Guard atau Position Sizer (misalnya leverage tidak cukup untuk menjaga likuidasi di luar SL) tidak menjadi trade. Jumlahnya per alasan dicatat di laporan.

**Cek paritas (pendekatan C):** R1 (dan T1, yang sudah ikut di replay) dijalankan juga lewat replay driver di 4 jendela `windows.json`, dengan aturan dipasang sebagai pengganti LLM. R1-NY tidak bisa dicek dengan cara ini, karena AIRunner memanggil Entry Agent hanya di candle 1h tutup, dan mengubah mesin replay dilarang (§10). R1-NY memakai aturan yang sama dengan R1, kecuali jadwal, jadi paritas R1 ikut memvalidasi aturannya. (Koreksi saat menulis plan.)

Batas dihitung dari gabungan 4 jendela, karena jumlah trade per jendela kecil:
- selisih jumlah trade ≤ 20% atau ≤ 2 trade (yang lebih longgar);
- selisih R total ≤ 1.0R.

Bila gagal, selisihnya dicari dan dijelaskan. Strategi tidak boleh dipasang ke bot sebelum selisih itu terjelaskan. Penilaian lolos/tidak di laporan backtest tetap berdasarkan simulator A.

## 7. Bentuk hasil

- Modul baru `bot/backtest/`, terpisah dari `bot/replay/` tetapi memakai ulang `bot/replay/data.py` untuk memuat data dan `tick_path`.
- CLI:
  - `python -m bot.backtest run --strategy R1|R1-NY|T1 [--params file.json] [--from ... --to ...]`
  - `python -m bot.backtest sweep --strategy R1|R1-NY` (hanya data IS)
  - `python -m bot.backtest report <hasil...>`
- Hasil disimpan di `data/backtest/<waktu>-<strategi>/`: daftar trade (CSV), ringkasan (JSON), laporan HTML. Folder ini tidak masuk git.
- Isi laporan HTML:
  - tabel IS/OOS per strategi: jumlah trade, win%, PF, R per trade, R total, max DD (R), lama pegang rata-rata, trade per minggu, biaya per trade dalam R;
  - R per tahun;
  - kurva R kumulatif ketiga strategi;
  - untuk R1-NY, jam entry dalam WIB.
- Tes pytest: aturan sinyal di data buatan kecil (tren, level, SL, sesi NY saat pergantian musim panas dan musim dingin AS), urutan SL/TP di satu candle, perhitungan fee dan funding, dan paritas T1 terhadap angka yang sudah diketahui.

## 8. Diputuskan di percakapan

- Gaya pemilik: memegang posisi maksimal 4–5 jam dan ingin trading di sesi NY saat tidur → R1-NY.
- Strategi bot sekarang dibuat tanpa AI → R1.
- T1 sebagai patokan, semua dengan fee dan funding, IS 2020–2023 dan OOS 2024–2025, kriteria PF > 1.2 di keduanya dan lebih baik dari T1.
- Hasilnya laporan. Strategi masuk bot hanya setelah lolos dan disetujui. Pilihan menggantikan AI atau menjadi akun paper ketiga diputuskan nanti.

## 9. Keputusan Claude (bisa dikoreksi)

- Pendekatan C (simulator cepat + cek paritas lewat replay).
- Definisi angka untuk syarat yang tadinya "rasa" AI: tren 1D N hari, level terdekat dari daftar §5.1, buffer SL 0.2×ATR dan aturan angka bulat, TP 2R.
- Position Manager diganti tiga aturan tetap (kunci +0.5R, lepas TP di +1.5R lalu trailing, batas waktu). Tidak ada tutup 50% atau balik arah.
- Re-entry stop hunt tidak dipakai di versi pertama.
- R1-NY: jendela default 08:00–12:00 NY, sinyal per 15m, maksimal 1 entry per sesi.
- Kriteria tambahan: ≥ 100 trade OOS, DD ≤ 15R, positif di ≥ 4 dari 6 tahun.
- Pemilihan parameter berdasarkan tetangga di grid, bukan PF tertinggi. R1-NY memakai `release_tp` dari R1.
- Cek T1: sinyal harus sama persis dengan referensi lama; hasil cukup mendekati `T1_EXPECTED` (±10% trade per bulan, ±0.15 PF).
- Cek paritas replay dihitung gabungan 4 jendela (±20% atau ±2 trade, ±1.0R). Bila gagal, tidak menghentikan laporan, tetapi menghalangi pemasangan ke bot sampai terjelaskan.
- Ambang +R pengelolaan posisi diukur dari close candle pemeriksaan; R1-NY diperiksa per 15m.
- Sinyal yang ditolak Risk Guard atau Position Sizer dicatat jumlahnya, tidak menjadi trade.

## 10. Diserahkan ke pembuat

- Struktur kode di dalam `bot/backtest/` dan format CSV/JSON.
- Tampilan laporan HTML, boleh memakai ulang gaya `bot/replay/report.py`.
- Cara memasang aturan R1 ke replay driver untuk cek paritas (misalnya objek pengganti EntryAgent/PositionManager), selama mesin replay tidak diubah perilakunya.

## 11. Hasil (2026-12-19)

Dijalankan dengan `python -m bot.backtest` di data Binance 2020-01-01 sampai 2025-11-30 (OOS = 2024-01-01 sampai 2025-11-30), sudah termasuk fee, slippage, dan funding. Fee mengikuti konfigurasi paper bot: taker 0.02%, maker 0%, slippage 0.02%. Laporan ada di `data/backtest/compare-20261219-122141.html` (tidak masuk git).

**Parameter terpilih** (dari pencarian di data IS, dipilih yang tetangganya stabil):
- R1: `n_days_1d` 3, `sl_buffer_atr` 0.3, `tp_r` 2.0, `release_tp` off. Skor 0.91, PF 0.94.
- R1-NY: `n_days_1d` 5, `sl_buffer_atr` 0.1, `tp_r` 1.5, jendela 08–12 NY. Skor 0.88, PF 0.90.

Tidak ada satu pun dari 72 kombinasi R1 yang PF-nya di atas 1.0 di IS (terbaik 0.96). Untuk R1-NY, terbaik 0.91 dari 108 kombinasi.

| Strategi | Periode | Trade | Win % | PF | R/trade | Total R | Max DD | Pegang (jam) | Biaya R/trade |
|---|---|---|---|---|---|---|---|---|---|
| R1 | IS 2020–2023 | 1538 | 42.5 | 0.94 | −0.038 | −57.7 | 80.2 | 8.9 | 0.042 |
| R1 | OOS 2024–2025 | 793 | 43.3 | 0.93 | −0.040 | −31.8 | 49.6 | 9.4 | 0.047 |
| R1-NY | IS | 725 | 46.8 | 0.90 | −0.052 | −37.9 | 67.5 | 2.5 | 0.056 |
| R1-NY | OOS | 369 | 39.0 | 0.64 | −0.257 | −94.7 | 98.7 | 2.1 | 0.074 |
| T1 | IS | 211 | 30.3 | 1.18 | +0.132 | +27.9 | 17.4 | 77.2 | 0.048 |
| T1 | OOS | 107 | 32.7 | 1.21 | +0.142 | +15.1 | 15.7 | 80.6 | 0.031 |

R per tahun:
- **R1:** 2020 −5.7, 2021 −15.0, 2022 −21.2, 2023 −15.7, 2024 +4.4, 2025 −36.2.
- **R1-NY:** 2020 +9.1, 2021 +13.1, 2022 −21.0, 2023 −39.2, 2024 −35.2, 2025 −59.5.
- **T1:** 2020 +10.2, 2021 −1.2, 2022 −0.2, 2023 +19.1, 2024 +7.5, 2025 +7.7.

**Kriteria lolos:**
- **R1 tidak lolos.** PF IS dan OOS di bawah 1.2, DD OOS 49.6R, lebih buruk dari T1, dan hanya 1 tahun positif.
- **R1-NY tidak lolos.** Gagal di semua kriteria, dan OOS jauh memburuk (−0.26R per trade).

**Cek simulator:**
- Sinyal T1 sama persis dengan referensi project lama: sisi dan candle fill setiap trade di 2024H1 identik.
- T1 seluruh periode: PF 1.19 (acuan 1.24), 4.5 trade per bulan (acuan 4.6), win 31.1% (acuan 32.2%). Masih dalam toleransi §5.4.
- **Paritas R1 lewat replay driver asli** (RuleLLM, parameter R1 terpilih, 4 jendela `windows.json`): 54 trade di replay vs 54 di simulator, total R +0.33 vs +0.34. Setiap jendela lolos. T1 di jendela yang sama identik (9 trade, +3.47R). Jadi simulator mencerminkan mesin bot, dan vonis gagal bukan akibat simulator.

**Kesimpulan:**
- Aturan Entry Agent yang diterjemahkan jadi kode **tidak punya keunggulan** di 6 tahun data. Ini sejalan dengan replay AI 17 Des (sekitar impas) dan temuan project lama (playbook intraday P1–P3 tanpa keunggulan).
- Membatasi ke sesi NY dengan posisi maksimal 5 jam membuat hasilnya lebih buruk. Biaya per trade naik (0.07R di OOS) dan rata-rata per trade turun.
- Satu-satunya strategi tanpa AI yang untung tetap **T1**, dan T1 sudah berjalan di bot sebagai akun pembanding.
- **Sensitivitas fee** (dari review akhir): dengan fee standar Binance USDT-M (taker 0.05%, maker 0.02%), T1 turun menjadi PF 1.15 (IS) / 1.17 (OOS), dengan rata-rata +0.116R per trade. T1 masih untung, tetapi **di bawah batas PF > 1.2**. R1 turun menjadi 0.85 / 0.82. Fee sungguhan di bursa yang dipakai harus dicek dan T1 diuji ulang dengan fee itu sebelum memakai uang sungguhan.
- **SL di simulator sedikit lebih buruk dari level** karena jalur tick, sama seperti replay: rata-rata 0.03–0.08R per trade. Bila SL dianggap kena tepat di level, R1 menjadi PF 0.96 / 0.95. Vonis tidak berubah.
- **Rekomendasi:** R1 dan R1-NY tidak dipasang ke bot. Bila ingin trading malam tanpa AI, kandidat yang realistis adalah T1 (breakout 4h, rata-rata pegang ±3 hari) dengan uang sungguhan setelah paper test T1 cukup panjang. Atau strategi baru dengan dasar berbeda, misalnya funding/premium, yang harus diuji lewat alat yang sama.
