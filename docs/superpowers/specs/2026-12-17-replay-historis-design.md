# Replay historis untuk mengukur keputusan AI — desain

Status: Disetujui (2026-12-17)

## 1. Maksud

Pemilik ingin bot **lebih akurat**: hasil rata-rata per trade (R) naik, bukan sekadar jumlah trade bertambah.

Analisa data paper test 14–17 Des 2026 (8 trade AI terisi, 56 keputusan) memberi arah perbaikan:
- win rate 25%, rata-rata −0.26R per trade (impas di sekitar 35%);
- AI ragu SHORT searah tren (NO_TRADE berulang dengan alasan "oversold", "angka bulat", "stop hunt"). Kalau di 22 momen NO_TRADE dipasang SHORT sederhana (SL 1 ATR, TP 1.5R), hasilnya 16 TP dan 6 SL;
- entry market tepat di penutupan candle setelah harga sudah bergerak jauh (T7 dan T9 tidak pernah untung, MFE 0.0R);
- TP dihitung mekanis (sekitar 1.7× jarak SL), bukan diletakkan di level harga.

Tapi datanya baru 2 hari, dalam satu kondisi pasar (turun 47.000 → 43.000). Kalau prompt diubah lalu dinilai dari trade live, butuh berminggu-minggu sampai jumlah trade cukup, dan perubahannya rawan cuma cocok untuk kondisi 2 hari itu.

Karena itu, sebelum mengubah prompt atau aturan trading, dibuat **alat replay**. Alat ini menjalankan bot AI (Entry Agent dan Position Manager) di data candle historis, dengan mesin bot yang sama persis seperti live, lalu mengukur hasilnya. Setiap usulan perbaikan berikutnya dinilai dulu dengan alat ini, di beberapa kondisi pasar, dibandingkan dengan versi sebelumnya dan dengan T1 Baseline.

## 2. Sasaran, bukan sasaran, anti-sasaran

**Sasaran**
- Satu perintah CLI menjalankan satu *percobaan*: satu versi kode/prompt, satu model, di satu atau beberapa *jendela* data historis.
- Simulasi trade lengkap: Entry Agent, Position Manager (HOUR_CLOSE dan pemicu darurat), Risk Guard, Position Sizer, Daily Brake, Trailing Stop, re-entry setelah stop hunt, Paper Broker (fee, slippage, funding).
- Hasil berupa laporan HTML per percobaan, plus laporan perbandingan dua percobaan berdampingan.
- T1 Baseline dijalankan di jendela yang sama sebagai pembanding.

**Bukan sasaran**
- Mengubah prompt, aturan Risk Guard, atau logika trading. Itu pekerjaan sesudahnya, yang diukur dengan alat ini.
- Halaman di web app, atau menjalankan replay dari web.
- Optimasi otomatis (mencoba banyak variasi prompt sendiri).
- Uji signifikansi statistik yang canggih. Laporan cukup menampilkan jumlah trade dan peringatan bila sampelnya kecil.

**Anti-sasaran** (gagal walaupun "jalan")
- Replay memakai logika trading tiruan yang berbeda dari bot live, sehingga hasil bagus di replay tidak terulang di live.
- Replay mengganggu bot live: menulis ke database MySQL live, mengirim Telegram, atau memakai port web.
- AI bisa "mengintip" masa depan: melihat candle yang belum tutup, atau mengenali tanggal dan harga historis lalu memakai ingatan dari data latihannya.
- Biaya token tak terkendali: percobaan jalan tanpa perkiraan biaya dan tanpa batas.

## 3. Batasan

- Bot live sedang paper test (catatan pemilik 16 Des: fokus paper test, tidak ada mode trading baru). Replay bukan mode trading dan tidak menyentuh bot live. Proses replay terpisah dan memakai database SQLite sendiri.
- LLM yang sama dengan live (NanoGPT, model dari setting `llm_model`, kunci dari `.env`). Biaya sekitar 7.500 token input dan ±8 detik per panggilan. Satu jendela 14 hari ≈ 336 jam ≈ 350–450 panggilan (termasuk pemicu darurat), ±3 juta token, ±1 jam.
- Data historis: cache Binance di `data/binance/` (candle 5m, 1h, 4h, 1d, funding, dan `BTC_USDT_regime_series` untuk label kondisi pasar), Jan 2020 – Des 2025. Tidak ada data per tick dan tidak ada open interest historis. Live memakai MEXC. Selisih harga antar bursa diabaikan.
- LLM tidak deterministik (temperature 0.2). Menjalankan percobaan yang sama dua kali bisa memberi hasil sedikit berbeda.

## 4. Pendekatan yang dipertimbangkan

1. **Mesin bot asli dengan jam buatan (dipilih pemilik).** `AIRunner`, `PaperBroker`, Risk Guard, Daily Brake, dan Trailing Stop dijalankan apa adanya. Yang diganti hanya sumber waktu, sumber data pasar (`MarketView` dari candle historis), database (SQLite per percobaan), Notifier, dan EventHub (dimatikan). Perilakunya sama dengan live, dan setiap perbaikan kode otomatis ikut teruji. Harganya: urutan asyncio harus dibuat deterministik.
2. **Simulator terpisah.** Loop sendiri dengan model fill/exit sederhana. Lebih cepat dibuat, tapi lama-lama perilakunya menyimpang dari live. Ditolak karena bertentangan dengan anti-sasaran pertama.
3. **Hanya Entry Agent, exit tetap SL/TP.** Separuh biaya, tapi tidak mengukur Position Manager. Pemilik memilih simulasi trade lengkap.

Cara menjalankan dan membaca hasil: **CLI + laporan HTML** (dipilih pemilik). Halaman web app ditolak karena kerjanya dua kali lipat, dan percobaan yang jalan sampai satu jam akan berbagi proses dengan bot live.

## 5. Desain

### 5.1 Perintah

```bash
.venv/bin/python -m bot.replay run --windows turun-1,naik-1,sideways-1,volatil-1 --label prompt-v1
.venv/bin/python -m bot.replay compare <run_a> <run_b>
.venv/bin/python -m bot.replay windows          # daftar jendela yang tersedia
```

- `run` mencetak perkiraan jumlah panggilan dan token, lalu meminta konfirmasi (`--yes` untuk melewati). `--max-calls N` menghentikan percobaan bila jumlah panggilan LLM melewati N, dan hasil sejauh itu tetap dilaporkan.
- Opsi lain: `--model` (default: setting `llm_model` live), `--no-mask` (matikan penyamaran tanggal/harga, untuk mengukur efek penyamaran), `--seed` (penyamaran dan urutan yang bisa diulang).
- Setiap percobaan disimpan di `data/replay/<run_id>/`: `replay.db` (SQLite, skema sama dengan bot), `meta.json`, `report.html`. Folder `data/replay/` tidak masuk git.

### 5.2 Jendela data

- Jendela adalah rentang 14 hari dengan nama dan label kondisi pasar. Daftarnya tetap di kode atau file konfigurasi, supaya setiap percobaan diuji di jendela yang sama.
- Set awal: 4 jendela (naik, turun, sideways, volatil), dipilih dari `BTC_USDT_regime_series` dan diambil dari 2024–2025. Jendela boleh ditambah nanti, tapi jendela yang sudah ada tidak diubah.
- Setiap jendela punya *pemanasan*: candle sebelum awal jendela secukupnya untuk indikator (EMA200 4h butuh ±250 candle 4h, sekitar 42 hari). AI mulai ditanya pada jam pertama jendela.

### 5.3 Jalannya simulasi

- Jam buatan bergerak per candle 5m. Jalur harga setiap candle 5m: buka → (high atau low, mana yang lebih dekat ke harga buka lebih dulu) → yang lain → tutup. Jalur ini **diinterpolasi jadi tick rapat**, satu tick setiap 10 detik (30 tick per candle 5m). *Keputusan saya:* tick yang rapat membuat exit SL di `PaperBroker.on_tick` terjadi dekat harga SL, seperti live, bukan di ujung high/low candle. Pemicu berbasis tick (`adverse_move`, `near_sl`, `stop_hunt`) juga mendapat jendela 15 menit yang terisi penuh. Jadi `broker.py` dan `trigger_watcher` tidak perlu diubah. Waktu pemicu tetap bisa sedikit berbeda dari live karena pergerakan di dalam candle hanya tiruan, dan ini dicatat di laporan.
- Setiap tick memanggil `AIRunner.on_tick` lalu T1 `on_tick`, sesuai urutan di `BotRunner.on_price`. T1 terisi di harga tick, sama seperti live.
- Di batas jam: `on_hour_close`. Di batas 5m: `on_5m_close`. Di batas 4h: T1 `on_4h_close`. `BotRunner` tidak bisa dipakai langsung karena memakai `time.time()`, `asyncio.sleep`, dan `FeedStream` live. Replay punya *driver* sendiri yang meniru `_hour_step`, `_five_min_step`, `_four_hour_step`, dan `_funding_step` (urutan dan isi yang sama), dengan sumber waktu dan data dari replay.
- Funding: rate yang terlihat AI adalah rate settle terakhir dari data historis (8 jam sekali). `next_settle_ts` adalah jam settle berikutnya. Funding diterapkan ke posisi terbuka di setiap jam settle, seperti `_funding_step`.
- Database replay dibuat dengan `init_db` / migrasi yang sama, memakai waktu replay (`PaperPeriod.started_ts` = awal jendela). Setting ditulis ke tabel `settings` di database replay, termasuk `llm_model`. Nilai `env` yang dipakai `AIRunner` (`liq_buffer_pct`, `mmr_fallback`, fee) diambil dari default `Env`. `market.mmr` diisi `mmr_fallback`.
- Setiap jendela dijalankan dengan database dan saldo baru (1000 USDT), jadi Daily Brake dan saldo tidak terbawa antar jendela.
- **Deterministik:** setiap keputusan AI (termasuk yang dijalankan `AIRunner` di background, seperti pemicu darurat dan re-entry) ditunggu selesai (`drain()`) sebelum tick berikutnya. Waktu berpikir AI dianggap nol: harga saat eksekusi adalah harga tick saat AI dipanggil. Ini lebih optimis daripada live, dan dicatat di laporan.
- `MarketView` replay menyusun konteks dengan `build_market_context` dari candle yang **sudah tutup** pada jam buatan, harga tick sekarang, funding historis, dan OI kosong.
- Notifier tidak mengirim apa pun. EventHub tidak menyiarkan ke mana pun.
- Setting bot (min R:R, Daily Brake, leverage, cooldown, dll.) diambil dari nilai default, ditimpa oleh file opsional `--settings file.json`. Nilai akhirnya dicatat di `meta.json`.

### 5.4 Penyamaran (anti-mengintip)

*Keputusan saya:* penyamaran dilakukan **di data masukan**, bukan dengan menambal prompt. Seluruh mesin replay (jam, candle, tick, broker, database) berjalan di ruang waktu dan harga tersamar. Dengan begitu, semua angka yang sampai ke AI ikut tersamar dengan sendirinya: konteks pasar, `status`, `position` (mis. `deadline_ts`), `sl_event`, `risk_rules`, funding, dan riwayat trade. Tidak ada field yang terlewat.

- **Tanggal:** jam replay dan semua timestamp candle/funding digeser sejumlah minggu utuh ke tahun palsu. Jam dan hari dalam seminggu tetap sama, supaya sesi Asia/London/NY, week open, dan batas hari WIB (Daily Brake) tetap benar.
- **Harga:** semua harga candle dikalikan satu faktor acak per jendela, antara 0.85 dan 1.15. Rate funding dan volume tidak diubah. Karena seluruh mesin memakai harga tersamar, R, persentase fee, dan slippage tidak berubah. Akibatnya, angka bulat (`round_above` / `round_below`, kelipatan 1000) tidak lagi sama dengan level psikologis yang asli. Ini dicatat di laporan, dan `--no-mask` tersedia untuk membandingkan.
- Faktor harga dan pergeseran minggu disimpan di `meta.json`. Laporan mengembalikan tanggal dan harga ke nilai **asli**. Penyamaran hanya untuk apa yang dilihat AI.

### 5.5 Laporan HTML

Satu file mandiri (tanpa server). Tampilan sederhana mengikuti gaya web app (hitam pekat, angka mudah dibaca).

- **Kepala:** label, git commit (dan tanda kalau ada perubahan belum di-commit), model, jendela, setting, total panggilan dan token, durasi, catatan keterbatasan (waktu berpikir nol, tick tiruan dari 5m, OI kosong, angka bulat tersamar).
- **Ringkasan per jendela dan total, AI vs T1:** jumlah trade, win rate, **rata-rata R per trade (metrik utama)**, total R, drawdown terbesar (R), rata-rata MFE/MAE, sebaran alasan exit (SL, TP, TRAIL, TIME, AI_CLOSE), jumlah keputusan per aksi (LONG/SHORT/NO_TRADE), dan jumlah penolakan Risk Guard per alasan. Peringatan bila jumlah trade < 30.
- MFE/MAE belum dihitung di mana pun di bot. *Keputusan saya:* laporan menghitungnya sendiri dari candle 5m replay, antara `filled_ts` dan `closed_ts`, dalam R. Tidak ada kolom baru di tabel `trades`.
- **Position Manager:** dari counterfactual (dihitung di candle 5m, karena tidak ada data 1m, dan dicatat di laporan), total R aktual dibanding total R kalau ditahan sampai SL/TP, dirinci per aksi (CLOSE_NOW, TIGHTEN_SL, TUTUP 50%, RELEASE_TP).
- **Audit NO_TRADE:** untuk setiap NO_TRADE, ke mana harga bergerak 6 jam berikutnya (dalam ATR), dan hasil trade sederhana LONG/SHORT (SL 1 ATR, TP 1.5R). Tujuannya melihat apakah AI melewatkan peluang secara sistematis.
- **Daftar trade:** waktu, arah, entry/SL/TP, exit, R, MFE/MAE, alasan AI saat entry, dan keputusan Position Manager.
- **Daftar keputusan:** semua keputusan AI dengan alasan, bisa difilter per aksi dan status.
- **Laporan `compare`:** dua percobaan berdampingan per jendela, dengan selisih metrik utama, plus daftar jam ketika keputusannya berbeda (A trade, B NO_TRADE, atau sebaliknya) dan hasil masing-masing.

### 5.6 Perubahan pada kode bot yang ada

Seminimal mungkin dan tanpa mengubah perilaku live:
- Bagian yang memanggil `time.time()` di jalur keputusan (misalnya default `ts` di `_Agent._log`) sudah menerima waktu dari luar. Replay selalu mengirim waktu buatan.
- Bila butuh hook (misalnya untuk menyamarkan konteks sebelum prompt dibuat), tambahkan sebagai parameter opsional yang default-nya sama dengan perilaku sekarang, lengkap dengan test.

## 6. Yang diserahkan ke pembuat

- Struktur modul (`bot/replay/…`), format `meta.json`, dan cara menyimpan definisi jendela.
- Cara memilih 4 jendela awal dari `regime_series` (asal setiap jendela jelas kondisi pasarnya dan tidak saling tumpang tindih).
- Detail pemecahan candle 5m jadi tick, selama urutannya pesimis dan konsisten dengan `PaperBroker.replay_candle`.
- Tampilan laporan HTML, mengikuti batas di 5.5.
- Test: minimal satu replay pendek dengan LLM palsu (jawaban skrip) yang memeriksa bahwa entry, SL/TP, Position Manager, Daily Brake, dan laporan berjalan; dan test bahwa AI tidak pernah menerima candle yang belum tutup.

## 7. Langkah sesudahnya (di luar spec ini)

1. Jalankan replay dengan prompt sekarang sebagai patokan (`prompt-v1`).
2. Susun perbaikan berdasarkan temuan analisa: filter searah tren 4h, larangan entry setelah harga lari jauh dari EMA20, pullback dengan limit, TP di level struktur, breakeven/partial di sekitar +1R. Ukur masing-masing dengan `compare`.
3. Hanya perubahan yang lebih baik di sebagian besar jendela (bukan cuma di jendela turun) yang dibawa ke bot live, lewat branch dan persetujuan seperti biasa.
