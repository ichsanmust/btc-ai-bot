# Sinyal swing long/short di halaman Cycle

Status: Selesai (2026-12-19, `0777637..204fc0c`) Dihapus dari kode 2026-12-22 (`d957b60`): fitur pindah ke aplikasi BTC Trade and Investment.

Tanggal: 2026-12-19. Lanjutan dari [menu Cycle](2026-12-19-menu-cycle-design.md).

## Tujuan

Pemilik repo ingin memakai DCL untuk **swing** ("spot plus": futures dengan leverage kecil). Di chart Cycle:

- muncul **sinyal long dengan kotak posisi** setiap kali DCL terkonfirmasi;
- muncul **sinyal short** saat siklus gagal;
- ada **zona waspada** saat siklus mendekati DCL atau WCL berikutnya;
- ada **alert Telegram** yang bisa dimatikan, karena pemilik repo kadang cukup mengecek chart setiap hari.

**Bukan tujuan:**
- Bot tidak membuka posisi dari sinyal ini. Semuanya info, dan trading bot tidak berubah. Ini sesuai fokus paper test: tidak ada mode trading baru.
- Ini bukan saran investasi.

## Aturan (diuji 19 Des 2026 di data harian Binance 2017–sekarang, tanpa melihat data masa depan, fee 0.1%)

Deteksi diulang hari demi hari. Jadi konfirmasi DCL yang belakangan pindah (jebol sebelum hari ke-40) tetap dihitung sebagai sinyal yang kena stop.

**Long**
- **Entry:** close hari DCL terkonfirmasi (close menembus SMA10 ke atas).
- **Stop:** low DCL. Kena kalau low harian ≤ stop.
- **Keluar:** close hari ke-40 sejak low DCL, atau saat stop kena.
- **Hasil:** 102 sinyal, win 33%, rata-rata +0.66R, PF 2.10. Per periode: 2017–2021 PF 2.58, 2022–2026 PF 1.77. Median jarak stop 8.1% (p90 17%). Median lama tahan 19 hari.
- **Peringatan:** median hasil −1R, dan untung bergantung pada beberapa tren besar (+10 sampai +14R).

**Short**
- **Entry:** close pertama di bawah low DCL aktif, mulai hari ke-40 (DCL gagal).
- **Stop:** low DCL × 1.05. Kena kalau high harian ≥ stop.
- **Keluar:** close hari DCL berikutnya terkonfirmasi (yang juga sinyal long berikutnya), atau saat stop kena.
- **Hasil:** 17 sinyal, win 47%, rata-rata +0.42R, PF 2.10. Median jarak stop 7.3%.
- **Peringatan:** sampelnya kecil, dan angka 5% dipilih dari 3 percobaan (3%, 5%, high 3 hari), jadi mudah terlalu pas dengan data lama.
- **Aturan short berbasis waktu ditolak.** Short saat close turun di bawah SMA10 sejak hari ke-35 atau ke-45 menghasilkan PF 0.45–0.64.

**Short, aturan baru (disetujui 19 Des 2026, menggantikan aturan short di atas)**
- **Hanya di fase bear** siklus 4-year menurut teori: bulan 36 sampai sebelum bulan 51 sejak 4-year low terakhir di `FOUR_YEAR_LOWS` (`phase_at`). Setelah bulan 51, fase dianggap belum diketahui dan tidak ada short sampai 4-year low baru dimasukkan.
- **Entry:** close harian pertama di bawah low DCL yang berlaku kemarin, di hari ke berapa pun (sebelum hari ke-40 DCL lalu pindah, mulai hari ke-40 DCL gagal). Satu kali per DCL, yaitu jebol pertama; kalau jebol pertama terjadi saat fase belum bear, DCL itu tidak dapat short.
- **Stop dan keluar:** sama seperti sebelumnya (low DCL × 1.05; close saat DCL berikutnya terkonfirmasi).
- **Hasil 2017–2026:** 33 sinyal, win 57%, rata-rata +0.69R, PF 3.52, max DD 3.0R. Per periode bear: 2018 PF 2.26, 2021–22 PF 2.26, 2025–26 PF 7.78 (masing-masing 11).
- **Kenapa:** aturan yang sama di fase bull hanya PF 0.29 (31 sinyal, win 19%). Short dekat jadwal WCL tidak lebih bagus (PF 2.32 vs 2.33), dan semua breakdown tanpa filter fase PF 1.37.
- **Peringatan:** hanya 3 periode bear, dan filter fase dipilih setelah melihat data. Fase ditentukan dari waktu, bukan harga.
- **Setelah bulan 51 tanpa 4-year low baru:** kartu menulis "fase belum diketahui" dan sinyal short mati. Saat 4-year low baru dimasukkan ke `FOUR_YEAR_LOWS` (dengan tanggal lampau), short sesudah tanggal itu hilang karena fasenya jadi bull, dan ringkasan ikut berubah.
- Setelah DCL pindah, DCL yang berlaku kembali ke DCL sebelumnya, jadi short berikutnya bisa memakai low DCL yang lebih lama.
- **Long tidak berubah** (dicek: long di bear PF 0.94, long "pantulan WCL" di bear PF 0.90; pemilik repo memilih long tetap di semua fase).

**Zona waspada** (tanpa sinyal, hanya arsir dan alert)
- Mulai hari ke-40 sejak low DCL terakhir sampai DCL berikutnya terkonfirmasi. Di zona ini tidak ada long baru, dan data menunjukkan peluang turun lebih besar.
- Mulai tanggal awal jendela WCL berikutnya.

## Tampilan

- **Kotak long:** dari candle entry sampai candle keluar, atau sampai hari ini kalau masih berjalan.
  - Bagian merah dari entry ke stop, bagian hijau dari entry ke harga tertinggi selama posisi.
  - Garis entry dan garis stop.
  - Label hasil, misalnya `LONG +2.4R`, `LONG −1R`, atau `LONG berjalan +0.8R`.
- **Kotak short:** sama, dibalik arahnya.
- **Tooltip:** entry, stop, jarak stop (%), tanggal dan alasan keluar, hasil (R dan %), serta perkiraan harga likuidasi isolated di 2x, 3x, dan 5x. Rumus kasar: entry × (1 ∓ 1/leverage), maintenance margin diabaikan dan disebut di tooltip. Ada tanda kalau likuidasi lebih dekat dari stop.
- **Zona waspada:** arsir kuning tipis dengan label "zona waspada".
- **Kartu atas:** sinyal yang sedang berjalan (kalau ada) dan ringkasan historis (jumlah, win rate, PF untuk long dan short).
- **Tombol on/off baru** (tersimpan di browser seperti yang lain): "Sinyal long/short" dan "Zona waspada".

## Alert Telegram

- **Kejadian:** sinyal long baru, sinyal short baru, stop kena atau posisi keluar, dan masuk zona waspada (hari ke-40 atau awal jendela WCL).
- **Saklar:** setting baru `cycle_alert_telegram` (bool) di halaman Setting. **Default: mati.** Pemilik repo menyalakannya kalau mau.
- **Waktu cek:** setelah sinkron candle harian baru (siklus sinkron 5 menit yang sudah ada). Hanya candle yang sudah tutup yang dipakai.
- **Tidak terkirim dua kali:** kunci setiap kejadian disimpan lewat `set_state`, jadi restart bot tidak mengirim ulang. Saat saklar baru dinyalakan, kejadian lama tidak dikirim.
- **Hanya kejadian 3 hari terakhir yang dikirim.** Kunci baru untuk kejadian yang lebih lama (misalnya setelah aturan berubah, atau bot mati beberapa hari) hanya ditandai, tidak dikirim.

## Bagian yang ditentukan builder

- Struktur data sinyal di `/api/cycle/state`, misalnya daftar `{side, entry_ts, entry, sl, exit_ts, exit, r, reason, open}`.
- Detail warna dan posisi label, mengikuti gaya halaman Cycle (tanpa gradient dan box-shadow, sesuai `test_ui_style`).
