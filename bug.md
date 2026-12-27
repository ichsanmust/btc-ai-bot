# Temuan bug dan rencana peningkatan

Status: semua temuan sudah ditangani. L1 sampai L6, B1, dan B2 aktif di VPS sejak 28 Des 05:46. Sisanya di branch `feat/tutup-manual` (memuat semua branch lain) dan `fix/perilaku-ai`, sudah di-push, belum di-merge. L15 dan masa simpan prompt (B7) sengaja tidak diubah.
Tanggal: 2026-12-28, diperiksa di commit `1715225`

Pemeriksaan ini tidak mengubah kode bot. Tanda bukti di setiap temuan:

- **Terbukti**: dijalankan ulang dengan skrip atau dilihat di tampilan asli, memakai data contoh.
- **Dari kode**: terbaca jelas di kode, belum dijalankan ulang.

Seluruh 786 test lolos, jadi temuan di bawah belum tertangkap oleh test yang ada.

## Ringkasan: kerjakan dulu

| Urutan | ID | Masalah | Akibat | Status |
|---|---|---|---|---|
| 1 | L1, L2 | Harga yang terlewat saat feed putus tidak diperiksa ulang | SL atau TP bisa terlewat | Aktif di VPS |
| 2 | L3 | Telegram lambat menahan pemrosesan harga | Cek SL dan TP terlambat | Aktif di VPS |
| 3 | L4 | Perintah tutup dari AI batal karena isian `reverse` | Posisi yang mau ditutup tetap terbuka | Aktif di VPS |
| 4 | L5, L6 | Cek AI yang gagal hilang tanpa kabar, umur candle tidak dicek | Bot diam atau memutuskan dari data lama | Aktif di VPS |
| 5 | L7 | SL yang sudah untung dihitung sebagai kena SL | Cooldown dan re-entry salah pemicu | Diperbaiki di `fix/perilaku-ai`, menunggu keputusan pemilik |
| 6 | U1 | Aktivitas di Dashboard tidak menyebut akunnya | Exit T1 terlihat seperti exit posisi AI | Diperbaiki di `fix/tampilan-temuan` |
| 7 | B1, B2 | Akun bisa dikunci orang lain, WebSocket tetap hidup setelah logout | Keamanan login | Aktif di VPS |

## Status per temuan

| ID | Status | Branch |
|---|---|---|
| L1 sampai L6, B1, B2 | Aktif di VPS sejak 28 Des 05:46 | `main` |
| U1 sampai U11, L18 | Selesai | `fix/tampilan-temuan` |
| L10, L11, L13, L14, L16, L17 | Selesai | `fix/hitungan-temuan` |
| B3, B4, B5, B6, B8, B9 | Selesai | `fix/backend-temuan` |
| L7, L8, L9, L12 | Selesai, mengubah perilaku AI dan belum diuji replay | `fix/perilaku-ai` |
| L15 | Tidak diubah: Setting sudah menulis bahwa limit yang tidak terisi ikut dihitung, dan melonggarkannya melemahkan aturan risiko | |
| B7 | Snapshot saldo kini dipakai grafik Performa. Masa simpan prompt belum dibatasi, karena menghapus data permanen perlu keputusan pemilik | `fix/tampilan-temuan` |
| Peningkatan logika 1 (test keadaan gagal) | Selesai, ada di test tiap perbaikan | |
| Peningkatan logika 2 (kabar bot mati) | Selesai, perlu dipasang sekali di VPS | `feat/tutup-manual` |
| Peningkatan logika 3 (tutup manual) | Selesai, hanya akun AI | `feat/tutup-manual` |
| Peningkatan logika 4 (syarat uang asli) | Tetap tercatat di `docs/ringkasan-bot.md` §8, dikerjakan sebelum uang asli | |
| Peningkatan tampilan 1 sampai 3 | Selesai | `fix/tampilan-temuan` |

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

**L7. SL yang sudah digeser ke untung tetap dianggap "kena SL"** (Terbukti) Diperbaiki di `fix/perilaku-ai`: tanpa cooldown dan tanpa re-entry.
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
