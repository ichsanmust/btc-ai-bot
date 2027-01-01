# AI Perencana: ikut tembus dengan volume kuat, ringkasan volume, CVD, dan DSS, serta mulai bersama

Status: Selesai 2027-01-01 (`ec51b18`..`ae72cf3`); di VPS sejak 1 Jan 12:05

## 1. Kenapa

Entry adalah titik lemah AI Perencana (AIP): per 1 Jan 2027 hasilnya −6,83R dari 14 trade, 3 menang. Pemilik ingin AIP lincah menangkap rally dan crash, memakai volume, CVD, dan DSS Bressert, lalu memulai periode paper baru yang sejajar untuk keempat akun.

**Berhasil bila:** tembus bervolume kuat diikuti tanpa menunggu AI, tembus bervolume lemah tidak lagi dimasuki, dan hasil setiap jenis entry bisa dinilai terpisah.

**Tidak termasuk:** perubahan data dan aturan akun AI (prompt-nya hanya berubah di §4.4 dan §4.5), T1 dan T1-LONG, trailing dan SL aturan lonjakan, serta Setting risiko. CVD dan DSS tidak menjadi aturan kode.

## 2. Pilihan yang dipertimbangkan

| Pilihan | Isi | Kenapa dipilih atau tidak |
|---|---|---|
| A | Ringkasan volume, CVD, dan DSS untuk AI saja | Paling kecil, tetapi tidak ada bukti entry membaik |
| **B (dipilih pemilik, 1 Jan 2027)** | A, ditambah dua aturan volume di kode | Aturan volume didukung data |
| C | B, dan ringkasan juga untuk akun AI | Akun AI berisiko memburuk tanpa replay |

## 3. Dasar pengukuran

Skrip sementara di `data/riset/` (tidak masuk git): candle 15 menit Binance spot, rentang 96 candle sebelum candle yang menembus, SL 2× ATR 1 jam, trailing 4× ATR, paling lama 72 jam, satu posisi sekaligus, tanpa funding. Volume = total 1 jam terakhir dibagi rata-rata per jam selama 7 hari. Biaya simulasi 0,04% per sisi, biaya API 0,10% per sisi, keduanya sudah termasuk slippage.

| Sinyal | 2020–2026: trade, R per trade (galat) | 2017–2019: trade, R per trade (galat) |
|---|---|---|
| Volume < 1,5x | −0,15 (0,06) di bawah 1x; −0,10 (0,06) di 1–1,5x | 341, +0,14 (0,10) |
| Volume ≥ 3x | 626, +0,25 (0,08); biaya API +0,15 | 180, +0,36 (0,17); biaya API +0,27 |
| Lonjakan > 3× ATR (aturan sekarang) | 660, +0,24 (0,08) | 219, +0,31 (0,15) |
| Lonjakan atau volume ≥ 3x | 859, +0,21 (0,07); biaya API +0,09 | 269, +0,29 (0,13); biaya API +0,20 |

- Periode 2017–2019 dipakai sekali, setelah ambang 3x dikunci.
- **Delta dan DSS:** tidak memilah dengan jelas, dan arah pengaruh DSS berbalik antar periode. Karena itu keduanya hanya info.
- **Volume MEXC:** korelasi peringkat dengan Binance 0,85 pada 1.186 kejadian selama 400 hari. Jumlah sinyal 3x di Binance sama dengan 2,47x di MEXC, jadi ambang live 2,5x.
- **Penolakan volume lemah:** buktinya lebih lemah. Dengan SL 1,5× ATR dan TP 2R, volume di bawah 2x rugi di 2020–2026 (−0,07 sampai −0,21R), tetapi volume di bawah 1,5x sekitar impas di 2017–2019 (−0,01R).

## 4. Aturan

### 4.1 Masuk langsung saat tembus kuat (kategori `VOLUME`)

- **Sinyal:** candle 15 menit yang baru tutup, tutupnya di luar high atau low 96 candle sebelumnya, dan volume 4 candle terakhir (termasuk candle itu) minimal 2,5x rata-rata per jam dari 672 candle terakhir. Semua candle dari MEXC.
- **Masuk:** market searah tembus, tanpa bertanya ke AI. SL awal, trailing, batas 72 jam, batas terlambat 3 menit, dan pengaman risikonya sama dengan aturan lonjakan. ATR-nya juga sama, yaitu ATR 1 jam yang tidak memuat jam terakhir.
- **Jeda:** satu entry per arah tiap 4 jam, dihitung bersama aturan lonjakan. Sinyal volume yang dilewati hanya menahan sinyal volume berikutnya, supaya lonjakan sesudahnya tetap bisa membalik posisi. Bila keduanya muncul di candle yang sama, trade dicatat sebagai `SPIKE`.
- **Saat sudah ada posisi:** sinyal dilewati dan dianggap terpakai. Balik arah tetap hanya untuk lonjakan, karena balik arah karena volume belum diukur.
- **Larangan melawan 4 jam** hanya dipicu lonjakan, dan berlaku juga untuk entry ini.
- **Data kurang atau berlubang:** tidak ada sinyal.

### 4.2 Skenario AI yang menembus dengan volume lemah ditolak

- Saat candle 15 menit mengonfirmasi skenario, kode memeriksa apakah tutupnya di luar rentang 96 candle sebelumnya ke arah skenario. Bila ya dan volumenya di bawah 2,5x, skenario berakhir dengan kode penolakan `breakout_weak_volume`, beserta angka volume dan batasnya.
- Skenario yang terkonfirmasi di dalam rentang, termasuk pullback, tidak terkena aturan ini.
- Bila candle untuk menghitungnya tidak tersedia, skenario tetap boleh masuk seperti sekarang.
- Setelah penolakan tanpa skenario lain, rencana baru diminta di batas 15 menit yang sama.

Urutan di setiap candle 15 menit: lonjakan, tembus kuat, lalu konfirmasi skenario.

### 4.3 Ringkasan untuk AI

Blok `flow` ditambahkan ke konteks rencana dan Position Manager AIP:

```json
{"volume_vs_7d": {"1h": 2.8, "4h": 1.6},
 "delta_pct": {"1h": 12.0, "4h": 4.1, "24h": -1.9},
 "dss": {"1h": {"value": 78, "direction": "up"}, "4h": {"value": 41, "direction": "down"}}}
```

- **Volume:** rata-rata per jam dalam 1 dan 4 jam terakhir dibanding 7 hari, dari candle 15 menit MEXC.
- **Delta (CVD):** (volume beli taker − volume jual taker) ÷ total volume, dari `data-api.binance.vision`, BTCUSDT spot, candle 15 menit yang sudah tutup. Satu permintaan per konteks, batas tunggu 3 detik, tanpa kunci API dan tanpa data pribadi. Alamatnya bisa diganti di Setting seperti alamat MEXC (tambahan pemilik, 1 Jan 2027), langsung berlaku tanpa restart.
- **DSS Bressert (13, 8):** dari candle 1 dan 4 jam MEXC yang sudah tutup. `direction` membandingkan dengan candle sebelumnya.
- Nilai yang tidak bisa dihitung, basi, atau gagal diambil diisi `null`, dan bot tetap jalan. Delta tidak pernah menahan entry.
- Deret volume dan delta mentah tidak ditambahkan. Candle yang sudah dikirim sekarang tidak berubah.

Perubahan prompt:
- **Rencana:** arti setiap nilai; delta dan DSS adalah latar, bukan sinyal arah; tembus bervolume kuat dimasuki kode sendiri dan tembus bervolume lemah ditolak kode, jadi skenario AI sebaiknya menunggu di dalam rentang. Contoh bentuk Breakout dan kalimat "Breakout tetap boleh" disesuaikan supaya tidak bertentangan.
- **Position Manager AIP:** arti setiap nilai, dan satu nilai saja bukan alasan menutup posisi.

Prompt Entry Agent dan Position Manager akun AI tidak menerima `flow`, dijaga test.

### 4.4 Kalimat pembuka semua prompt (permintaan pemilik, 1 Jan 2027)

Keempat prompt, termasuk milik akun AI, dibuka dengan peran trader atau analis trading profesional berpengalaman yang disiplin menjaga risiko. Kata "paper" dihapus. Di prompt rencana, perannya disebut "Perencana Trade"; nama akun di web dan Telegram tetap AI Perencana. Aturan dan format jawaban tidak berubah. Dikerjakan lebih dulu sebagai commit terpisah, tanpa replay.

### 4.5 Aturan akurasi di semua prompt (disetujui pemilik, 1 Jan 2027)

Dua instruksi ditambahkan ke bagian bersama keempat prompt, termasuk milik akun AI:

1. Angka yang disebut di `reason` dikutip persis dari data yang dikirim. Angka yang tidak ada di data tidak ditebak.
2. Sebelum menjawab, AI mengecek ulang arah dan jarak setiap SL, TP, dan level skenario yang ditulisnya terhadap harga sekarang atau harga masuknya.

Kewajiban menyebut level dasar SL tidak dimasukkan, karena gagal di replay 24 Des 2026 (−0,32R dan −0,37R per trade). Pengaruh dua instruksi ini belum diukur. Salah baca angka dipantau di paper.

## 5. Mulai bersama

Tombol **Mulai periode baru** di Setting diperluas. Konfirmasinya menampilkan semua posisi dan order yang masih ada di keempat akun beserta R berjalan. Setelah disetujui, dalam satu langkah tanpa jeda untuk harga atau entry baru:

1. Tunggu harga live terbaru, juga bila tidak ada posisi, supaya level T1 tidak terisi oleh harga sebelum tombol ditekan (diubah setelah review). Bila harganya tidak ada, atau harga yang terlewat masih diperiksa, ditolak dan tidak ada yang berubah.
2. Batalkan order yang belum terisi dan tutup semua posisi keempat akun di harga itu, dengan fee dan slippage seperti tutup manual. Alasan keluarnya `PERIOD_END`.
3. Hapus skenario AIP yang menunggu dan re-entry akun AI yang tertunda.
4. Mulai periode baru: saldo dan Daily Brake kembali ke awal seperti sekarang.
5. Mulai versi baru AIP bila versi yang berjalan sudah punya trade. Bila belum, versinya tetap.

- Trade yang ditutup masuk periode dan versi lama. `PERIOD_END` tidak dihitung sebagai keputusan Position Manager.
- Semua langkah database dalam satu transaksi: berhasil semua atau tidak ada yang berubah.
- Jawaban AI yang diminta sebelum periode baru dibuang.
- Level T1 dan T1-LONG tidak diubah. Akun yang posisinya ditutup menunggu level baru saat candle 4 jam berikutnya tutup, paling lama 4 jam.
- Halaman yang masih menampilkan periode lama ditolak, supaya tekan dua kali tidak membuat dua periode.
- Saklar bot dan AIP tidak diubah oleh tombol ini. T1 dan T1-LONG tetap tidak mengikuti saklar bot.
- Tombol Mulai versi baru AIP yang sekarang tetap ada.

**Urutan pemakaian:** deploy strategi, nyalakan AI dan AI Perencana, lalu tekan tombol ini sekali. Pemilik yang menekan.

## 6. Kode

| Bagian | File |
|---|---|
| DSS | `bot/market/indicators.py` |
| Volume relatif, blok `flow` | `bot/market/context.py` |
| Sinyal tembus kuat | `bot/engine/breakout.py` (baru) |
| Delta Binance | `bot/market/flow.py` (baru) |
| Pengambilan candle dan urutan langkah | `bot/engine/runner.py` |
| Entry, penolakan skenario, trailing | `bot/engine/planner.py` |
| Prompt | `bot/ai/prompts.py` |
| Mulai bersama | `bot/settings_store.py`, `bot/broker.py`, `bot/engine/runner.py`, `bot/web/api.py`, `bot/web/static/settings.js` |
| Tampilan kategori dan alasan keluar | `bot/exits.py`, `bot/guard_text.py`, `bot/notifier.py`, `bot/performance.py`, `bot/decision_report.py`, `bot/web/` |
| Daftar aturan dan menu Proses | `bot/rules.py` |

- Semua angka menjadi konstanta bernama dan didaftarkan di `bot/rules.py`.
- `VOLUME` memakai jalur yang sama dengan `SPIKE`: tidak dikelola AI, tidak dihitung sebagai skenario, dan punya baris hasil sendiri di Performa.
- Tidak ada perubahan struktur database.

## 7. Pengujian

1. **Test otomatis (TDD)** untuk setiap aturan, termasuk data kosong, candle berlubang, jeda bersama lonjakan, prompt akun AI yang tidak memuat `flow`, dan transaksi mulai bersama yang gagal di tengah.
2. **Uji resmi `bot.backtest`** untuk aturan 4.1 di data Binance 2020–2025 dengan ambang 3x. Ditulis PF dan R per trade IS dan OOS, dengan biaya simulasi dan biaya API. Lolos bila R per trade di atas 0 di IS dan OOS dengan biaya simulasi. Datanya sudah pernah dilihat, jadi uji ini memeriksa kebenaran kode, bukan bukti baru. Bila tidak lolos, pekerjaan berhenti dan pemilik diberi tahu.
   Hasil 2027-01-01: **lolos**. IS 384 trade, PF 1,49, +0,278R; OOS 229 trade, PF 1,36, +0,199R. Dengan fee API MEXC OOS PF 1,16, +0,097R, drawdown 17,3R.
3. **Paper:** aturan 4.2 dan ringkasan langsung diuji di paper, tanpa replay AI.
4. **Akses Binance dari VPS** dicek setelah pemilik memberi izin. Bila tidak bisa, delta kosong dan bagian lain tetap dipakai. Hasil 2027-01-01: bisa dibuka, 96 candle 15 menit terbaca.

**Penilaian di paper:** skenario AI dinilai setelah 30 trade tertutup seperti sekarang. `VOLUME` dinilai setelah 20 trade tertutup: dilanjutkan bila R per trade dengan biaya API di atas 0. Batas berhenti total −10R menghitung semuanya.

## 8. Risiko

- Hasil gabungan lonjakan dan volume melemah di data terbaru: +0,11R di 2025 dan +0,03R di 2026 dengan biaya simulasi, −0,03R dan −0,10R dengan biaya API. Aturan ini belum layak untuk uang asli.
- Sinyal hanya naik dari sekitar 8 menjadi 10 per bulan, jadi 20 trade `VOLUME` bisa butuh lebih dari setengah tahun.
- Volume MEXC baru dibandingkan selama 400 hari. Di data itu volume MEXC ≥ 2x menghasilkan −0,02R dan ≥ 3x +0,25R (64 trade, galat 0,25).
- Selama posisi `SPIKE` atau `VOLUME` terbuka, AIP tidak menulis rencana.
- Kalimat pembuka dan aturan akurasi di prompt akun AI ikut berubah tanpa replay. Pengaruhnya belum diukur, dan AI bisa menjadi lebih percaya diri untuk masuk posisi.
- Dua aturan dan ringkasan aktif bersamaan, jadi perubahan hasil skenario AI tidak bisa dikaitkan ke satu penyebab saja.

## 9. Rollback

`git revert` commit-nya lalu restart. Trade `VOLUME` lama tetap tersimpan. Periode baru tidak bisa dibatalkan; trade periode lama tetap bisa dilihat.
