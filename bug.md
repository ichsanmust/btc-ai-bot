# Temuan bug dan rencana peningkatan

Status: dari pemeriksaan kedua (2 Jan 2027), L19 dan L20 aktif di VPS sejak 2 Jan 07:38, 15 temuan lain belum dikerjakan. Temuan pertama (28 Des 2026) aktif di VPS, kecuali tiga yang sengaja belum dikerjakan.

Tanda bukti di setiap temuan:

- **Terbukti**: dijalankan ulang dengan skrip atau dilihat di tampilan asli, memakai data contoh.
- **Dari kode**: terbaca jelas di kode, belum dijalankan ulang.

# Pemeriksaan kedua, 2 Jan 2027

Diperiksa di commit `d1ed5d3`. Seluruh 1.498 test lolos, jadi temuan di bawah belum tertangkap test. Pemeriksaannya tidak mengubah kode bot. Di VPS hanya log dan beban CPU 07.10-07.20 yang dibaca; database asli tidak dibuka.

## Resume per 2 Jan 2027, 08:15 WIB

**Aktif di VPS sejak 2 Jan 07:38 (2)**

| ID | Isi | Hasil |
|---|---|---|
| L19 | Proses tiap transaksi MEXC berat | CPU bot di VPS turun dari rata-rata 27% ke 1,1% satu inti, pada sekitar 5 transaksi per detik |
| L20 | Harga yang telat dianggap segar | Di atas 15 detik keputusan menunggu, SL dan TP tetap jalan. Telegram membedakan telat dan putus |

Belum teruji di VPS saat volume melonjak. Detail: [harga-telat-saat-ramai](docs/superpowers/fixes/2027-01-02-harga-telat-saat-ramai.md).

**Diperbaiki di branch `fix/temuan-bug-2`, belum di-deploy (15 dan halaman Proses)**

| ID | Isi | Hasil |
|---|---|---|
| L21 | SL atau TP terlewat saat database gagal sebentar | Diperiksa ulang dari candle 1 menit. SL akun itu tidak digeser sebelum pemeriksaannya selesai, paling lama 2 menit |
| L22 | T1 masuk lagi setelah restart | Candle 4 jam yang sudah dipakai diingat |
| L23, L24 | "R jika ditahan" terlalu bagus atau gagal tersimpan | Keluar di harga pembukaan bila melompati SL, disimpan per trade, berhenti meminta setelah 14 hari |
| L25, L26, L27, L28 | Ukuran 0, pemulihan terlalu optimistis, lonjakan tanpa coba ulang, status Jadwal | Diperbaiki |
| B10 | Pesan Telegram yang gagal dibuang | Dicoba lagi sampai 24 jam |
| B11 | Halaman web menahan proses harga | Query besar di thread lain, paling banyak 5 bersamaan |
| B12 | Indeks database kurang | Empat indeks lewat migrasi 0009. Data contoh: query Proses 8,0 menjadi 4,6 ms, Performa 43,8 menjadi 30,7 ms |
| B13, B14, B15 | Query dan permintaan berulang, kode tidak terpakai | Hanya rencana yang diperlukan dibaca, candle dipakai bersama 60 detik, `/api/markers` dihapus |
| B16 | Test lambat | `scripts/test.py`: 53 detik, dulu sekitar 5 menit |
| Baru | Halaman Proses lambat saat pertama dibuka | Tiga permintaan hampir kembar jadi satu, gambar 3D diunduh bersamaan. Simulasi laptop: 588 menjadi 423 ms. Belum diukur di VPS |

Detail dan batasnya: [harga-gagal-diproses](docs/superpowers/fixes/2027-01-02-harga-gagal-diproses.md). Nomor baris di rincian bawah adalah posisi saat ditemukan.

**Sengaja tidak dikerjakan**

Dari pemeriksaan kedua tidak ada yang dilewati. Yang masih berlaku dari pemeriksaan pertama:

| ID | Isi | Alasan |
|---|---|---|
| L15 | Limit yang tidak terisi tetap memakai kuota entry harian | Setting sudah menuliskannya, dan melonggarkannya melemahkan aturan risiko |
| B7, masa simpan prompt | Prompt AI disimpan selamanya | Menghapus data permanen, perlu keputusan pemilik |
| Syarat uang asli | Biaya masuk hitungan risiko, batas penurunan total, batas margin | Tercatat di `docs/ringkasan-bot.md` §8, dikerjakan sebelum uang asli |

## Urutan saat ditemukan

| Urutan | ID | Masalah | Akibat |
|---|---|---|---|
| 1 | L19, L20 | Bot bisa ketinggalan harga saat pasar ramai, dan tidak sadar harganya sudah lama | SL, TP, dan keputusan AI diproses terlambat |
| 2 | L21 | Database gagal sebentar saat harga bergerak | SL atau TP bisa terlewat tanpa kabar |
| 3 | L22 | T1 masuk lagi setelah restart | Pembanding T1 tidak murni |
| 4 | B10 | Pesan Telegram yang gagal terkirim dibuang | Kabar kena SL bisa hilang |
| 5 | L23, L24 | "R jika ditahan" terlalu bagus saat celah harga, dan hasilnya bisa gagal tersimpan | Rapor menyesatkan |

## Kejadian "data harga putus" 2 Jan 07.14

Pesan Telegram dari VPS: putus 07.14, pulih 07.14, putus 07.14, pulih 07.16.

**Yang pasti**
- Umur harga dihitung dari jam transaksi di MEXC, bukan dari kapan datanya sampai (`bot/engine/runner.py:1034`, `bot/market/feed.py:183`).
- Koneksi yang benar-benar putus dua kali menghasilkan pesan berjarak minimal 60 detik. Tiga pesan dalam satu menit cocok dengan harga yang tetap mengalir tetapi telat sekitar 60 detik, naik turun di batas itu. Pola pesannya berhasil ditiru dengan data telat 55-66 detik (Terbukti).
- Volume MEXC menit 07.13 adalah 6,8 juta kontrak, biasanya 0,3-0,7 juta. Rentang harganya 375 USDT. Volume kembali normal 07.15.

**Penyebab: bot kalah cepat dari banjir transaksi (L19).** Log dan beban CPU VPS 07.10-07.20 dibaca 2 Jan dengan izin pemilik:
- Urutan di log: putus 07.14.15, pulih 07.14.20, putus 07.14.26, pulih 07.16.15.
- Tidak ada catatan WebSocket MEXC terputus. Bila 30 detik tidak ada data, bot pasti mencatatnya dan menyambung ulang. Jadi koneksinya tetap hidup.
- CPU seluruh VPS naik dari 14,7% ke 29,1% dari dua inti dibanding 10 menit sebelumnya. Tambahannya sekitar 170 detik kerja satu inti, setara satu inti penuh selama hampir 3 menit. Bot memproses harga di satu inti saja.
- Perkiraan kasar: bot rata-rata memakai 24% satu inti pada sekitar 5 transaksi per detik, jadi batasnya kira-kira 20 transaksi per detik. Laju 5 per detik diukur dari laptop, dan CPU bot juga mencakup pekerjaan lain.
- Simulasi dengan biaya dari laptop: kalau VPS 6x lebih lambat, hasilnya putus 07.14.50 dan pulih 07.16.05.
- Pengamatan pemilik: setiap pasar ramai dengan lonjakan volume besar, notifikasi putus-nyambung muncul dan halaman web ikut lambat. Halaman web berjalan di proses yang sama dengan pemrosesan harga (B11).

**Yang belum bisa dipisahkan:** MEXC bisa saja ikut telat mengirim transaksi. Log tidak mencatat selisih jam transaksi dan jam terima. Untuk memastikannya lain kali, catat selisih itu (bagian dari L20).

**Ikut ditemukan:** pukul 07.14.04 satu pesan Telegram gagal terkirim (`ConnectTimeout`) dan hilang, sesuai B10. Log tidak menyimpan isinya.

## Logika trading

**L19. Proses tiap transaksi berat, makin ramai makin lambat** (Terbukti di laptop, didukung log dan CPU VPS) Prioritas tinggi. Sudah diperbaiki, detail: [harga-telat-saat-ramai](docs/superpowers/fixes/2027-01-02-harga-telat-saat-ramai.md)
- Di mana: `bot/engine/ai_runner.py:147-153`, `bot/broker.py:150-154`, `bot/engine/runner.py:568`
- Salahnya: tiap transaksi MEXC membuka 10 sesi database (10 query) untuk lima akun, walau tidak ada posisi. Tiga akun juga menyusun ulang daftar harga 15 menit setiap kali; Lonjakan tidak memakainya.
- Bukti: 2,4 ms per transaksi bila 15 menit terakhir berisi 1 transaksi per detik, 8,7 ms bila 10, dan 21,7 ms bila 30. Diukur di SQLite di memori; MySQL di VPS belum diukur. Pada 20 ms per transaksi, arus 80 transaksi per detik membuat harga telat 73 detik setelah dua menit.
- Sebaiknya: simpan posisi aktif di memori dan baca database hanya saat berubah, pakai `deque` yang membuang dari depan, dan hapus daftar itu di Lonjakan. SL dan TP tetap harus memeriksa setiap transaksi. Di simulasi, menghapus biaya daftar saja sudah menghilangkan telatnya, termasuk pada VPS 8x lebih lambat.

**L20. Bot menganggap harga segar walau sudah telat** (Dari kode) Prioritas tinggi sebelum uang asli. Sudah diperbaiki bersama L19
- Di mana: `bot/engine/runner.py:568`, `:591`, `:1034`
- Salahnya: `synced()` memakai jam saat harga diproses, sehingga harga berumur 60 detik tetap dianggap siap. Keputusan AI bisa dijalankan pada harga lama. Pesannya juga menyebut "putus", padahal datanya telat.
- Sebaiknya: cek juga umur transaksinya, bedakan pesan "telat" dan "putus", dan beri jarak antara batas putus dan pulih supaya pesannya tidak bolak-balik.

**L21. SL yang tersentuh saat database gagal tidak diperiksa ulang** (Terbukti) Prioritas tinggi
- Di mana: `bot/engine/runner.py:568-587`
- Salahnya: error hanya masuk log, tetapi harga tetap ditandai sudah diproses. Celahnya tidak pernah diputar ulang.
- Bukti: database dibuat gagal 30 detik saat harga 500 di bawah SL, lalu harga kembali. Posisi tetap OPEN dan tidak ada pemeriksaan ulang.
- Sebaiknya: saat proses satu akun gagal, catat awal celahnya dan jalankan pemulihan candle 1 menit yang sudah ada.

**L22. T1 dan T1-LONG dipasang lagi setelah restart** (Terbukti) Prioritas sedang
- Di mana: `bot/engine/runner.py:358`, `bot/engine/t1_baseline.py:82`
- Salahnya: tanpa restart, T1 yang sudah selesai menunggu candle 4 jam berikutnya. Restart di tengah candle memasang level yang sama lagi.
- Bukti: T1 kena TP, bot di-restart, lalu langsung LONG lagi di 102.103, padahal level masuknya 100.100.
- Sebaiknya: simpan candle yang sudah dipakai, dan jangan pasang ulang untuk candle itu. Trade T1 yang dibuka tepat setelah deploy perlu dicek saat membandingkan hasil.

**L23. "R jika ditahan" memakai harga SL walau pasar melompatinya** (Terbukti) Prioritas sedang
- Di mana: `bot/performance.py:123`
- Bukti: candle dibuka 1.500 di bawah SL. Broker mencatat −4,16R, "R jika ditahan" mencatat −1,12R.
- Sebaiknya: pakai harga open bila lebih buruk, sama seperti broker (L16).

**L24. Satu gagal ambil candle membatalkan semua hasil "R jika ditahan"** (Terbukti) Prioritas sedang
- Di mana: `bot/performance.py:169`, `bot/engine/runner.py:1064`
- Bukti: trade pertama berhasil dan kedua gagal, yang tersimpan 0. Trade yang candle-nya sudah tidak ada tetap diminta lagi setiap jam, bahkan setelah 90 hari.
- Sebaiknya: simpan per trade, lanjut ke trade berikutnya saat gagal, dan berhenti setelah batas umur. Sesi database juga jangan dibuka selama menunggu MEXC.

| ID | Prioritas | Temuan | Di mana | Sebaiknya | Bukti |
|---|---|---|---|---|---|
| L25 | Rendah | Limit yang terisi lalu langsung kena SL di harga yang sama dikabarkan dengan ukuran 0,0000 BTC dan margin 0 | `bot/notifier.py:190`, `bot/engine/ai_runner.py:497` | Pakai ukuran awal | Terbukti |
| L26 | Rendah | Saat pemulihan, limit dan TP bisa dianggap kena di candle yang sama walau harga tinggi terjadi sebelum limit terisi. Hasil terlalu bagus, hanya saat ada celah | `bot/broker.py:298` | Di candle pengisian, periksa SL saja | Terbukti |
| L27 | Rendah | Kalau candle 15 menit dari MEXC terlambat, cek lonjakan tidak dicoba ulang dan tidak ada kabar | `bot/engine/runner.py:984` | Coba ulang seperti data AI | Dari kode |
| L28 | Rendah | Level T1 yang gagal dipasang saat start tetap tertulis selesai di Jadwal | `bot/engine/runner.py:429` | Hasil `False` dicatat gagal | Dari kode |

## Backend dan optimalisasi

| ID | Prioritas | Temuan | Di mana | Sebaiknya | Bukti |
|---|---|---|---|---|---|
| B10 | Tinggi | Pesan Telegram yang gagal, misalnya 429, langsung dibuang. Dua pesan dikirim dan yang pertama ditolak: hanya pesan kedua sampai. Terjadi juga di VPS 2 Jan 07.14.04 | `bot/notifier.py:96` | Coba ulang dengan jeda, ikuti `retry_after` | Terbukti |
| B11 | Sedang | Halaman web membaca database di jalur yang sama dengan pemrosesan harga. Performa menahan harga 39 ms pada 3.000 keputusan dan 125 ms pada 10.000, di SQLite di memori | `bot/web/api.py` | Jalankan query berat di thread terpisah | Terbukti, MySQL belum diukur |
| B12 | Sedang | Tidak ada indeks untuk `ai_decisions.trade_id`, `ai_decisions.account`, `trade_events.ts`, dan `plan_scenarios.state`, jadi tabel dibaca penuh | `bot/models.py` | Tambah indeks lewat migrasi Alembic dan file `database/update/` | Terbukti di SQLite |
| B13 | Rendah | Halaman Audit memuat semua rencana AI yang diterima sebelum baris terakhir, tanpa batas | `bot/web/api.py:114` | Ambil rencana terakhir yang diperlukan saja | Dari kode |
| B14 | Rendah | Candle yang sama diminta beberapa kali ke MEXC di pergantian jam dan 15 menit | `bot/engine/runner.py:175`, `:194`, `:984` | Simpan sebentar per candle | Dari kode |
| B15 | Rendah | `/api/markers` hanya dipakai test, tidak ditemukan di halaman web | `bot/web/api.py` | Hapus bila memang tidak dipakai | Dari kode |
| B16 | Rendah | Seluruh test berjalan sekitar 5 menit bila berurutan | `tests/` | Jalankan paralel | Terbukti |

**Dicek dan bukan masalah sekarang:** kolom prompt di MySQL muat 64 KB. Prompt AI Perencana dengan data contoh 13-17 KB.

## Temuan lama diperiksa lagi

- Perbaikan L1-L14, L16-L18, B1-B6, dan B8 masih terlihat di kode.
- L15 dan masa simpan prompt (B7) masih berlaku dan tetap sengaja belum dikerjakan.
- U2 dan U3 masih terlihat di kode. B9 dan U lainnya belum diperiksa ulang satu per satu, dan tampilan tidak dibuka lagi.
- Nomor baris di catatan lama di bawah sudah bergeser.

## Batas pemeriksaan kedua

- Belum dibaca: `bot/rules.py`, `bot/ai/prompts.py`, `bot/market/trend.py`, `bot/secret_box.py`, sebagian JavaScript, CSS, replay, dan backtest.
- Dampak ke trade yang sudah terjadi di VPS belum diketahui.

# Pemeriksaan pertama, 28 Des 2026

L1 sampai L6, B1, dan B2 aktif di VPS sejak 28 Des 05:46. Temuan lain aktif sejak 28 Des 06:47. Diperiksa di commit `1715225`; saat itu seluruh 786 test lolos.

## Ringkasan: kerjakan dulu

| Urutan | ID | Masalah | Akibat | Status |
|---|---|---|---|---|
| 1 | L1, L2 | Harga yang terlewat saat feed putus tidak diperiksa ulang | SL atau TP bisa terlewat | Aktif di VPS |
| 2 | L3 | Telegram lambat menahan pemrosesan harga | Cek SL dan TP terlambat | Aktif di VPS |
| 3 | L4 | Perintah tutup dari AI batal karena isian `reverse` | Posisi yang mau ditutup tetap terbuka | Aktif di VPS |
| 4 | L5, L6 | Cek AI yang gagal hilang tanpa kabar, umur candle tidak dicek | Bot diam atau memutuskan dari data lama | Aktif di VPS |
| 5 | L7 | SL yang sudah untung dihitung sebagai kena SL | Cooldown dan re-entry salah pemicu | Aktif di VPS |
| 6 | U1 | Aktivitas di Dashboard tidak menyebut akunnya | Exit T1 terlihat seperti exit posisi AI | Aktif di VPS |
| 7 | B1, B2 | Akun bisa dikunci orang lain, WebSocket tetap hidup setelah logout | Keamanan login | Aktif di VPS |

## Status per temuan

**Aktif di VPS sejak 28 Des 05:46:** L1, L2, L3, L4, L5, L6, B1, B2.

**Aktif di VPS sejak 28 Des 06:47**

| ID | Isi | Catatan |
|---|---|---|
| U1 sampai U11, L18 | Tampilan | |
| L10, L11, L13, L14, L16, L17 | Hitungan paper dan pemanggilan AI | |
| B3, B4, B5, B6, B8, B9 | Keamanan dan backend | |
| B7 (sebagian) | Snapshot saldo dipakai grafik Performa | Masa simpan prompt belum, lihat di bawah |
| L7, L8, L9, L12 | Perilaku AI | Belum diuji replay |
| Peningkatan logika 1 | Test keadaan gagal | |
| Peningkatan logika 2 | Kabar Telegram saat bot mati | Layanan terpasang di VPS sejak 28 Des 15:04 |
| Peningkatan logika 3 | Tutup posisi dan batalkan order manual | Hanya akun AI |
| Peningkatan tampilan 1 sampai 3 | Grafik saldo, peringatan jumlah trade, tautan ke Audit | |

**Sengaja belum dikerjakan**

| ID | Alasan |
|---|---|
| L15 | Setting sudah menulis bahwa limit yang tidak terisi ikut dihitung, dan melonggarkannya melemahkan aturan risiko |
| B7, masa simpan prompt | Menghapus data permanen, perlu keputusan pemilik |
| Peningkatan logika 4, syarat uang asli | Tercatat di `docs/ringkasan-bot.md` §8, dikerjakan sebelum uang asli |

## 1. Logika trading

### Prioritas tinggi

**L1. Celah harga saat feed putus tidak diperiksa ulang** (Terbukti) Sudah diperbaiki dan aktif di VPS.
- Di mana: `bot/engine/runner.py:188`, `:305`, `:413`
- Salahnya: `recover()` hanya dipanggil saat bot start. Kalau WebSocket dan REST putus lalu pulih tanpa restart, harga di antaranya tidak pernah dicek.
- Bukti: tidak ada harga selama 15 menit, lalu harga kembali di atas SL. Posisi tetap OPEN dan celahnya tidak diperiksa.
- Sebaiknya: saat harga masuk lagi setelah jeda lebih dari 60 detik, jalankan pemulihan candle 1 menit sebelum memproses harga baru.
- Belum diketahui: seberapa sering feed putus selama itu di VPS.

**L2. Pemulihan yang gagal saat start tidak diulang** (Dari kode) Sudah diperbaiki dan aktif di VPS.
- Di mana: `bot/engine/runner.py:187-191`, `:289`
- Salahnya: bot hanya mengirim Telegram, lalu harga pertama menimpa `last_tick_ts`. Celahnya hilang permanen.
- Sebaiknya: simpan awal celah sampai pemulihan berhasil, dan coba ulang berkala.

**L3. Telegram dikirim di tengah pemrosesan harga** (Terbukti) Sudah diperbaiki dan aktif di VPS.
- Di mana: `bot/engine/ai_runner.py:432`, juga `bot/engine/t1_baseline.py` dan `bot/engine/runner.py`
- Salahnya: bot menunggu Telegram selesai, maksimal 10 detik per pesan, sebelum lanjut ke akun dan harga berikutnya.
- Bukti: Telegram dibuat lambat 0,5 detik, pemrosesan harga ikut tertahan 0,5 detik.
- Sebaiknya: masukkan pesan ke antrean yang dikirim oleh satu tugas terpisah.

**L4. `CLOSE_NOW` yang benar bisa ditolak karena `reverse`** (Terbukti) Sudah diperbaiki dan aktif di VPS.
- Di mana: `bot/ai/schemas.py:98`, `:111-119`; `bot/ai/prompts.py:58`, `:68-72`
- Salahnya: FLIP sudah mati sejak 26 Des, tetapi prompt masih meminta `reverse` dan isinya masih divalidasi. Kalau dua kali tidak valid, jawaban menjadi HOLD.
- Bukti: `CLOSE_NOW` dengan `reverse` tanpa harga, atau berisi `{}`, ditolak.
- Sebaiknya: abaikan `reverse` sebelum validasi. Prompt tidak diubah, karena pemilik sengaja mempertahankannya supaya jawaban Position Manager tetap sebanding.

**L5. Cek AI per jam hilang tanpa kabar saat data gagal diambil** (Terbukti) Sudah diperbaiki dan aktif di VPS.
- Di mana: `bot/engine/runner.py:255`, `:351`
- Salahnya: error hanya masuk log dan tidak dicoba ulang sampai jadwal berikutnya. Level T1 dan T1-LONG juga memakai nilai lama sampai 4 jam.
- Bukti: data pasar dibuat gagal. Hasilnya 0 pesan Telegram dan 0 baris di `ai_decisions`.
- Sebaiknya: coba ulang 2-3 kali dengan jeda, catat sebagai keputusan gagal, lalu kirim satu Telegram.

**L6. Umur candle 1h, 4h, dan 1d tidak dicek** (Dari kode) Sudah diperbaiki dan aktif di VPS.
- Di mana: `bot/engine/runner.py:101-125`, `:358`
- Salahnya: candle diambil 5 detik setelah tutup. Kalau MEXC belum memuat candle terbaru, AI dan T1 memakai data satu candle lebih lama. Cek lonjakan harga sudah punya pemeriksaan ini.
- Sebaiknya: pastikan candle terakhir sesuai jam yang diharapkan dan tidak ada yang bolong. Kalau tidak, ambil ulang.

**L7. SL yang sudah digeser ke untung tetap dianggap "kena SL"** (Terbukti) Aktif di VPS: tanpa cooldown dan tanpa re-entry.
- Di mana: `bot/broker.py:96`, `bot/daily_brake.py:52`, `bot/engine/ai_runner.py:425`
- Salahnya: setelah Position Manager menggeser SL ke atas entry, exit untung tetap memicu cooldown 120 menit dan menyiapkan REENTRY.
- Bukti: exit +0,73R tercatat `SL`, entry satu jam kemudian ditahan Daily Brake.
- Sebaiknya: pisahkan jenis exit, misalnya `SL_PROFIT`. Pemilik perlu memutuskan apakah cooldown dan REENTRY tetap berlaku.

### Prioritas sedang

| ID | Temuan | Di mana | Sebaiknya | Bukti |
|---|---|---|---|---|
| L8 (diperbaiki) | `week_open` kosong sepanjang hari Senin UTC. Pukul 07:00 WIB, high/low hari ini dan semua sesi juga kosong | `bot/market/context.py:63-78` | Ambil open minggu dari candle 1h, dan sertakan sesi NY kemarin | Terbukti |
| L9 (diperbaiki) | EMA200 dihitung dari jendela sekitar 260 candle. Selisih dengan EMA penuh di 4h: median 0,82%, terbesar 3,73%. Di 4,5% sampel, harga ada di sisi EMA yang berbeda | `bot/engine/runner.py:33`, `bot/market/indicators.py:5` | Ambil 600-1.000 candle | Terbukti, data Binance |
| L10 (diperbaiki) | Position Manager bisa dipanggil darurat tepat saat limit terisi, karena harga sebelum posisi ada ikut dihitung | `bot/engine/ai_runner.py:119-125` | Hitung hanya harga sejak posisi terisi | Terbukti |
| L11 (diperbaiki) | Position Manager bisa dipanggil dua kali berurutan di pergantian jam: volume 5 menit dan cek per jam | `bot/engine/ai_runner.py:137` | Gabungkan menjadi satu panggilan | Terbukti |
| L12 (diperbaiki) | Volume tinggi dianggap darurat walau harga bergerak searah posisi, sehingga batas +1R untuk menggeser SL dilewati | `bot/engine/ai_runner.py:379` | Darurat hanya bila arahnya melawan posisi | Dari kode |
| L13 (diperbaiki) | Funding yang jatuh saat bot mati tidak dicatat, dan rate yang dipakai bisa berumur 8 jam | `bot/engine/runner.py:393` | Ambil riwayat funding saat pemulihan | Dari kode |
| L14 (diperbaiki) | "R jika ditahan" tidak menghitung funding, sedangkan hasil aktual menghitungnya | `bot/performance.py:66` | Samakan komponen biayanya | Dari kode |
| L15 | Limit yang kedaluwarsa tanpa terisi tetap memakai kuota entry harian | `bot/daily_brake.py:35` | Hitung hanya yang terisi, atau tulis jelas di Setting | Dari kode |
| L16 (diperbaiki) | Saat pemulihan, exit memakai harga SL walau candle dibuka melewatinya | `bot/broker.py:230` | Pakai harga open bila lebih buruk | Dari kode |
| L17 (diperbaiki) | AI dicoba ulang langsung saat 429 atau 5xx. Telegram hanya terkirim di kegagalan ketiga, tanpa kabar saat pulih | `bot/engine/ai_runner.py:533` | Beri jeda sebelum mencoba ulang, dan kirim kabar pulih | Dari kode |
| L18 (diperbaiki) | "Mengalahkan T1" hanya membandingkan PF, walau jumlah trade masih sedikit | `bot/performance.py:176` | Tampilkan "data belum cukup" di bawah batas jumlah trade | Dari kode |

L7, L8, L9, dan L12 mengubah perilaku atau data yang dilihat AI. Ukur dampaknya dengan replay sebelum dipakai, atau putuskan secara sadar untuk langsung ke paper.

## 2. Backend, keamanan, dan data

| ID | Prioritas | Temuan | Di mana | Sebaiknya | Bukti |
|---|---|---|---|---|---|
| B1 (diperbaiki) | Tinggi | Lima password salah mengunci akun 5 menit, termasuk untuk pemilik. Siapa pun yang tahu username bisa mengulanginya. Kode 429 juga membocorkan bahwa username itu ada | `bot/auth.py:21-22`, `:105-128` | Batasi per IP dengan jeda bertahap, dan samakan jawaban | Terbukti |
| B2 (diperbaiki) | Tinggi | WebSocket tetap menerima data setelah logout | `bot/web/ws.py:22` | Putuskan soket saat logout atau ganti password, dan cek sesi berkala | Terbukti |
| B3 (diperbaiki) | Sedang | Tidak ada header CSP, X-Frame-Options, nosniff, dan HSTS dari aplikasi | `bot/web/app.py`, `deploy/` | Tambahkan di aplikasi atau Caddy | Terbukti lokal, VPS belum dicek |
| B4 (diperbaiki) | Sedang | `COOKIE_SECURE` bawaan `false`. Panduan VPS sudah mengaktifkannya, tetapi lupa mengisi tidak memberi peringatan | `bot/config.py:25` | Bawaan `true`, matikan hanya di lokal | Dari kode |
| B5 (diperbaiki) | Sedang | Versi library tidak dikunci, library test tercampur, dan tidak ada CI | `requirements.txt` | Kunci versi, pisahkan library test, jalankan pytest di GitHub | Dari kode |
| B6 (diperbaiki) | Sedang | Halaman Performa memuat semua keputusan AI lengkap dengan prompt, di proses yang sama dengan trading. Dengan 5.000 keputusan contoh, 83 MB teks dimuat; waktunya masih 0,05 detik di SQLite | `bot/performance.py:141` | Ambil kolom yang dipakai saja | Terbukti, MySQL belum diukur |
| B7 | Rendah | Prompt disimpan selamanya, dan `equity_snapshots` ditulis tiap jam tetapi tidak pernah dibaca | `bot/engine/runner.py:438` | Tentukan masa simpan. Pakai snapshot untuk grafik saldo atau berhenti menulisnya | Dari kode |
| B8 (diperbaiki) | Rendah | Bila antrean 500 pesan penuh, pesan terlama dibuang diam-diam, termasuk perubahan posisi | `bot/events.py:8-25` | Buang harga saja, lalu minta browser memuat ulang | Dari kode |
| B9 (diperbaiki) | Rendah | Label dan daftar jenis exit ditulis dua kali, di Python dan JavaScript | `bot/engine/ai_runner.py:38`, `bot/web/static/labels.js` | Kirim daftarnya dari API | Dari kode |

## 3. Tampilan

Halaman dibuka dengan data contoh. Tidak ada halaman yang melebar ke samping atau teks di bawah 12px pada kombinasi yang diukur (lihat bagian 6).

| ID | Prioritas | Temuan | Di mana | Sebaiknya | Bukti |
|---|---|---|---|---|---|
| U1 (diperbaiki) | Tinggi | Aktivitas terbaru mencampur ketiga akun tanpa namanya. "Keluar, kena SL" milik T1 muncul saat posisi AI masih terbuka | `bot/web/api.py:86`, `:288` | Tulis akun dan nomor trade, atau tampilkan akun AI saja | Terbukti |
| U2 (diperbaiki) | Tinggi | Gagal memuat posisi, aktivitas, dan performa hanya masuk console. Layar tetap menampilkan data lama seolah normal | `bot/web/static/dashboard.js:482`, `:525`, `:533` | Tampilkan "Gagal memuat, data terakhir pukul ..." dan tombol coba lagi | Dari kode |
| U3 (diperbaiki) | Sedang | Audit berhenti di 500 baris tanpa halaman berikutnya. Filter peran bekerja setelah batas itu, jadi hasilnya bisa kurang | `bot/web/static/audit.js:394`, `bot/web/api.py:351` | Tambah "Muat lebih lama" dan pindahkan filter ke server | Dari kode |
| U4 (diperbaiki) | Sedang | "Keputusan tanpa trade" mudah penuh dengan baris filter tren yang tidak memanggil AI | Audit | Sembunyikan secara bawaan atau ringkas per hari | Terbukti |
| U5 (diperbaiki) | Sedang | Jawaban mentah AI dipotong di 500 karakter dan prompt tidak tersedia, padahal `docs/ringkasan-bot.md:83` menyebut Audit menampilkan prompt | `bot/web/api.py:39`, `:72` | Tambah tombol "Lihat lengkap", atau betulkan dokumennya | Dari kode |
| U6 (diperbaiki) | Sedang | Kode mentah dan bahasa Inggris masih tampil: `HOUR_CLOSE`, `ENTRY`, `FIRST`, `OPEN`, `CLOSED`, `Max DD R`, `(r_too_low)` | Dashboard, Audit, Performa | Satu daftar label: "Cek per jam", "Entry pertama", "Terbuka", "Penurunan terbesar" | Terbukti |
| U7 (diperbaiki) | Sedang | Saat feed mati, pesannya bertentangan: "harga diambil lewat REST" tetapi "tidak diperbarui sejak 8m" | Status Dashboard | Bila harga sudah basi, cukup "Data harga berhenti sejak ..." | Terbukti |
| U8 (diperbaiki) | Sedang | Audit dan Performa tanpa data menampilkan grafik kosong yang besar | Audit, Performa | Sembunyikan grafik dan beri satu kalimat penjelasan. Di Audit, buka trade terbaru otomatis | Terbukti |
| U9 (diperbaiki) | Rendah | Reset Daily Brake memakai dialog bawaan browser, sedangkan Setting memakai dialog aplikasi | `bot/web/static/dashboard.js:449` | Pakai dialog yang sama | Dari kode |
| U10 (diperbaiki) | Rendah | Format angka campur: `88,301.5` di harga, koma desimal di aturan Proses | Semua halaman | Pilih satu format | Dari kode |
| U11 (diperbaiki) | Rendah | Di Proses, isi utama menulis "Menjaga posisi", tetapi Aktivitas live menulis "Menunggu" | Proses | Samakan kalimatnya | Terbukti |

## 4. Peningkatan yang disarankan

**Logika**
1. Test untuk keadaan gagal: feed putus, Telegram lambat, candle terlambat, dan jawaban AI rusak.
2. Kabar Telegram saat bot berhenti total, dari pemantau di luar bot yang membaca `/api/health`.
3. Tombol manual "Tutup posisi" dan "Batalkan order" di Dashboard, dengan konfirmasi.
4. Lengkapi syarat sebelum uang asli di `docs/ringkasan-bot.md` §8: biaya masuk hitungan risiko, batas penurunan total, dan batas margin. Ini sudah tercatat, bukan temuan baru.

**Tampilan**
1. Grafik saldo per akun di Performa, memakai `equity_snapshots` yang sudah tersimpan.
2. Peringatan jumlah trade di Performa, supaya PF dari sedikit trade tidak terbaca sebagai hasil pasti.
3. Tautan dari baris aktivitas ke trade yang sama di Audit.

## 5. Yang sudah baik, jangan dirusak

- Risk Guard memeriksa keputusan AI dengan aturan di kode, dan daftar aturannya dijaga test.
- Password di-hash, API key dienkripsi, token sesi disimpan sebagai hash, dan asal permintaan dicek.
- Info terpenting ada di atas, satu warna aksen, dan susunannya berubah sesuai ukuran layar.
- Area sentuh 44px sudah disiapkan di CSS untuk layar sentuh, walau tombolnya digambar lebih kecil.

## 6. Batas pemeriksaan

- VPS, database asli, dan log produksi tidak dibuka. Seberapa sering masalah ini terjadi di sana belum diketahui.
- Ukuran yang dibuka: 1440x900 (Dashboard, Audit, Setting, Proses), 1280x800 (Dashboard, Audit, Proses, Performa kosong), 393x852 (semua halaman), 852x393 (Dashboard, Setting), 800x1280 (Dashboard, Audit, Performa). Kombinasi lain belum dilihat.
- Ukuran layar disimulasikan di browser laptop. Safari iPhone dan tablet asli belum dicoba.
- Kode replay, backtest, dan grafik tidak diperiksa mendalam.
