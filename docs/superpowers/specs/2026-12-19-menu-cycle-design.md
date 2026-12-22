# Menu Cycle (DCL, WCL, 4-year cycle) — desain

Status: Selesai (2026-12-19; `9452e6a..` lihat tabel README) Dihapus dari kode 2026-12-22 (`d957b60`): fitur pindah ke aplikasi BTC Trade and Investment.

## 1. Maksud

Pemilik memantau BTC memakai teori siklus koko.crypto, dengan tiga lapis:
- **DCL** (daily cycle low), setiap 55–75 hari;
- **WCL** (weekly cycle low), setiap 28–32 minggu, terdiri dari 3–4 DCL;
- **4-year cycle low**, yang menjadi acuan utama.

Teori ini dipakai untuk dua hal: tahu kapan waktunya harga mencari low (fokus turun), dan tahu kapan low sudah "in" (fokus naik). Pemilik ingin melihat semua itu di web bot. Yang dibutuhkan: chart BTC 5 tahun lebih di timeframe W, D, 4H, dan 1H, tanda DCL/WCL yang sudah terjadi, dan perkiraan kapan DCL/WCL/4-year low berikutnya.

Uji data tanggal 19 Des menunjukkan jadwal siklus tidak presisi: hanya 7 dari 26 jarak DCL yang jatuh di 55–75 hari. Karena itu halaman ini **hanya untuk info**. Halaman ini tidak memengaruhi trading bot, dan perkiraan ditampilkan sebagai jendela teori, bukan prediksi.

## 2. Tujuan

- Menu baru **Cycle** di navigasi web, setelah Performa.
- Chart BTC dengan tombol **W / D / 4H / 1H**. Data spot Binance BTCUSDT tersedia sejak Agustus 2017, jadi bisa digeser mundur sampai 2017 di semua timeframe.
- Tanda DCL, WCL, dan 4-year cycle low yang sudah terjadi tampil di setiap timeframe.
- Jendela perkiraan berupa area arsir di masa depan:
  - DCL berikutnya: 55–75 hari dari DCL terakhir;
  - WCL berikutnya: 28–32 minggu dari WCL terakhir;
  - 4-year low berikutnya: 4 tahun ± 3 bulan dari 4-year low terakhir.
- Kartu ringkasan posisi siklus sekarang.

## 3. Bukan tujuan

- Tidak ada sinyal trading, filter entry, atau notifikasi Telegram.
- Parameter deteksi tidak bisa diubah dari UI. Semuanya konstanta di kode.
- Simbol lain selain BTC tidak didukung.

## 4. Sumber data

- **Spot Binance BTCUSDT**, lewat endpoint data publik `https://data-api.binance.vision/api/v3/klines`. Tidak butuh API key, maksimal 1000 candle per permintaan.
- **Alasan tidak memakai MEXC:**
  - Data mingguan dan harian MEXC baru mulai pertengahan 2020, sehingga low 2018 tidak ada.
  - Untuk 4H dan 1H, MEXC hanya menyimpan sekitar 2.000 candle terakhir.
  - Chart cycle yang biasa dipakai orang juga chart spot.
- Interval yang disimpan: `1w`, `1d`, `4h`, `1h`. Minggu di Binance dimulai hari Senin 00:00 UTC.
- **Penyimpanan:** candle disimpan di database bot, di tabel baru `market_candles` (interval, time, open, high, low, close, volume, dengan kunci unik interval+time). Tabel ini dibuat lewat migrasi Alembic `0003`.
  - Saat pertama kali jalan, data diisi mundur sampai 2017. Untuk 1h itu sekitar 82 ribu candle, atau sekitar 85 permintaan.
  - Setelah itu hanya candle baru yang ditambahkan.
  - Pengisian berjalan di latar belakang dan tidak memblokir web. Selama belum selesai, halaman menampilkan "data sedang dimuat".
- **Kalau Binance tidak bisa dihubungi**, data yang sudah tersimpan tetap ditampilkan, dengan keterangan "data terakhir: <tanggal>".
- Hanya candle yang sudah tutup yang dipakai untuk deteksi. Candle yang sedang berjalan hanya ditampilkan di chart.

## 5. Aturan deteksi

Deteksi dihitung dari candle **harian** yang sudah tutup, memakai aturan yang sama dengan uji 19 Des.

**DCL**
- Pencarian low berikutnya dimulai paling cepat **40 hari** setelah DCL sebelumnya (`DCL_MIN_DAYS = 40`).
- Kandidat DCL = low harian terendah sejak hari ke-40 itu sampai hari ini.
- DCL **terkonfirmasi** saat close harian naik melewati SMA 10 hari (close kemarin ≤ SMA, close hari ini > SMA), dan kandidatnya bukan hari ini.
- DCL pertama di data = low terendah di 75 hari pertama.
- Tanda di chart hanya muncul setelah terkonfirmasi. Tanda yang sudah muncul tidak berpindah.
- **Fase bull/bear 4-year (ditambah 19 Des 2026 atas permintaan pemilik repo):** teori siklus 4 tahun = ± 3 tahun naik dari 4-year low ke top, lalu ± 1 tahun turun ke low berikutnya.
  - Top siklus = high harian tertinggi dari satu 4-year low sampai 4-year low berikutnya (final), atau sampai sekarang untuk siklus terakhir (top sejauh ini, bisa berubah).
  - Jendela top = 4-year low terakhir + 36 bulan ± 3 bulan, dengan ikon ≈ TOP di tengahnya.
  - Fase sekarang: bull kalau kurang dari 36 bulan sejak 4-year low, selain itu bear.
  - Di chart: pita bull (hijau) dan bear (merah, pudar bergaris tepi kalau masih perkiraan sampai tengah jendela 4-year) di atas chart, garis top, jendela top. Semua di bawah satu tombol on/off "Bull/bear 3+1". Siklus terakhir: saat fase bull, pita bull berjalan sampai hari ini; saat fase bear, pita bear padat dari top sampai hari ini ("Bear berjalan"), lalu pita perkiraan sampai akhir jendela 4-year.
  - Tanda WCL selalu juga DCL: keduanya digambar bertumpuk di candle yang sama, DCL di atas, WCL di bawah.
- **DCL pindah vs gagal (diubah 19 Des 2026 atas permintaan pemilik repo):** close harian di bawah low DCL **sebelum hari ke-40** dari low itu berarti low siklus belum terbentuk: DCL dihapus dan dicari ulang dari jendela yang sama (low baru, konfirmasi SMA10 lagi). Close di bawah low **dari hari ke-40** ke atas = DCL gagal.
  - Akibatnya DCL terkonfirmasi bisa bergeser selama 40 hari pertama. DCL yang lebih dari 40 hari tidak bisa bergeser lagi.
  - Hanya DCL yang sudah lewat 40 hari yang boleh mengonfirmasi WCL, supaya WCL terkonfirmasi tetap tidak pernah pindah.
  - Data 2017–sekarang: DCL 76 → 55, DCL gagal 33 → 17, median jarak 54 hari; 2020–2025: 9 dari 36 jarak di 55–75 hari (catatan halaman diperbarui).
- **Failed cycle (diubah 19 Des 2026 atas permintaan pemilik repo):** dinilai dari harga penutupan, bukan wick.
  - DCL gagal: dari hari ke-40 setelah low DCL sampai DCL berikutnya terkonfirmasi, ada **close harian** di bawah low DCL itu.
  - WCL gagal: sejak DCL-nya terkonfirmasi sampai low WCL berikutnya (plus satu minggu), ada **close mingguan** (minggu Senin–Minggu UTC yang sudah tutup, seperti candle 1w Binance) di bawah low WCL itu.
  - Wick yang menembus low lalu close kembali di atasnya (retest) tidak dihitung gagal.
- **Translation per siklus DCL yang sudah selesai:** hari puncak (high tertinggi antara dua DCL) dihitung dari DCL awal. Puncak sebelum hari ke-30 disebut *kiri*, sesudahnya *kanan*.

**WCL**
- WCL = DCL dengan low terendah di antara DCL yang terjadi **22–40 minggu** setelah WCL sebelumnya.
- WCL terkonfirmasi saat ada DCL berikutnya yang low-nya lebih tinggi, atau saat sudah ada DCL terkonfirmasi di luar jendela 40 minggu.
- *Catatan implementasi (review akhir):* "40 minggu lewat" saja tidak cukup, karena DCL yang low-nya di dalam jendela bisa baru terkonfirmasi sesudahnya. Akibatnya WCL bisa berpindah. Karena WCL dikunci di DCL pertama yang diikuti DCL lebih tinggi, low yang lebih rendah sesudahnya dalam jendela yang sama tidak menggantikannya (misalnya low 100, 110, 90 memberi WCL 100). Ini harga supaya WCL yang sudah terkonfirmasi tidak pernah berpindah.
- WCL pertama = DCL terendah di 40 minggu pertama data.
- Batas 22–40 minggu ini pilihan saya, karena tabel hanya memberi 28–32 minggu tanpa batas toleransi. Batasnya dibuat sebagai konstanta supaya mudah disetel.

**4-year cycle low**
- Low yang sudah terjadi disimpan sebagai konstanta tanggal dan harga:
  - 2015-01-14 (tidak ada di data Binance, hanya ditampilkan di kartu);
  - 2018-12-15;
  - 2022-11-21.
- Kalau low baru sudah jelas, konstanta ditambah manual. Tidak ada deteksi otomatis, karena hanya ada 2 contoh di data.

## 6. Perkiraan

| Jendela | Rumus |
|---|---|
| DCL berikutnya | DCL terakhir + 55 sampai + 75 hari |
| WCL berikutnya | WCL terakhir + 28 sampai + 32 minggu |
| 4-year low berikutnya | 4-year low terakhir + 4 tahun ± 3 bulan (sekarang: 21 Agu 2026 – 21 Feb 2027) |

Kalau jendela sudah lewat dan DCL/WCL baru belum terkonfirmasi, jendela tetap tampil dengan label "terlambat N hari". Untuk DCL, kondisi ini menurut teori berarti siklus sedang memanjang.

## 7. Tampilan

**Halaman `/cycle`**, di belakang login seperti halaman lain, dengan gaya hitam yang sama.

**Kartu ringkasan** di atas chart, satu baris per lapis:
- `DCL hari ke-38 · jendela 55–75 hari (11 Feb – 3 Mar) · translation kanan · tidak gagal`
- `WCL minggu ke-21 · jendela minggu 28–32 (…)`
- `4-year bulan ke-49 · jendela Agu 2026 – Feb 2027`
- Satu baris pengingat: "Jadwal siklus tidak presisi: uji 2020–2025 hanya 7 dari 26 jarak DCL di 55–75 hari. Info saja, bukan sinyal."

**Chart**
- Tombol W / D / 4H / 1H. Saat dibuka, chart memuat 1000 candle terakhir. Candle yang lebih lama dimuat bertahap (per 1000) saat chart digeser ke kiri.
- Chart diperpanjang ke masa depan secukupnya, supaya jendela 4-year terlihat di W dan D.
- Tanda:
  - DCL: segitiga kecil di bawah candle low, dengan warna peringatan kalau failed.
  - WCL: segitiga lebih besar, dengan label "WCL".
  - 4-year low: garis vertikal dengan label tahun.
- Di 4H dan 1H, tanda diletakkan di candle dengan low terendah pada hari DCL itu.
- Jendela perkiraan berupa area arsir vertikal dengan tiga warna berbeda untuk DCL, WCL, dan 4Y. Ada keterangan warnanya.
- Arahkan kursor ke tanda untuk melihat tanggal, harga low, jarak dari low sebelumnya (hari/minggu), dan tanggal konfirmasi.

## 8. API

- `GET /api/cycle/candles?tf=1w|1d|4h|1h&before=<unix>&limit=<≤1500>` mengambil candle dari database, dengan waktu dalam unix detik UTC.
- `GET /api/cycle/state` mengembalikan:
  - daftar DCL (low, tanggal, konfirmasi, gap, failed, translation);
  - daftar WCL;
  - daftar 4-year low;
  - jendela perkiraan;
  - ringkasan kondisi sekarang;
  - status data (sedang diisi atau tidak, candle terakhir).

  Hasil dihitung ulang setiap ada candle harian baru, lalu disimpan sementara.

## 9. Batasan

- Bot yang sedang trading tidak boleh terganggu.
  - Pengambilan data Binance berjalan sebagai task tersendiri.
  - Kalau gagal, hanya halaman Cycle yang terdampak.
  - Engine, Risk Guard, dan Paper Broker tidak menyentuh tabel ini.
- Tidak ada data pengguna yang dikirim ke Binance. Permintaannya hanya simbol, interval, dan waktu.
- VPS harus bisa menghubungi `data-api.binance.vision`. Ini perlu dicek saat deploy.

## 10. Pendekatan yang dipertimbangkan

| Pendekatan | Untung | Rugi | Keputusan |
|---|---|---|---|
| Data MEXC futures (sudah ada di bot) | tidak ada sumber baru | tidak ada data 2018, 4H/1H < 1 tahun | ditolak |
| Data spot Binance, disimpan di database bot | 2017 sampai sekarang, semua timeframe, cepat dimuat | satu sumber data luar baru | **dipilih** |
| Embed TradingView | chart lengkap | tanda DCL/WCL tidak bisa digambar dari data kita, butuh lisensi atau widget luar | ditolak |

## 11. Yang diserahkan ke pembuat

- Cara menggambar area arsir dan garis vertikal di Lightweight Charts (overlay DOM atau series tambahan). Pola overlay yang sudah ada di `chart.js` boleh dipakai ulang.
- Kapan task pengisian data mulai: saat bot start atau saat halaman pertama kali dibuka. Syaratnya: tidak memblokir start bot.
- Warna tanda, selama mengikuti `PALETTE` di `shell.js`.
