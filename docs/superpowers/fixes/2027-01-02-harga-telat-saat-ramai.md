# Bot ketinggalan harga saat pasar ramai

Status: Aktif di VPS sejak 2027-01-02 07:38 WIB (`a530517`, `b140840`)

## Gejala

- 2 Jan 2027, Telegram dari VPS: "data harga putus" 07.14.15, pulih 07.14.20, putus 07.14.26, pulih 07.16.15. Halaman web ikut lambat.
- Menurut pemilik, ini berulang setiap kali volume melonjak.
- Volume MEXC 07.13 sekitar 6,8 juta kontrak, biasanya 0,3-0,7 juta.
- Log VPS tidak mencatat WebSocket terputus. CPU seluruh VPS naik dari 14,7% ke 29,1% dari dua inti, sedangkan bot memproses harga di satu inti.

## Akar masalah

1. **Setiap transaksi MEXC terlalu mahal (L19).** Lima akun membuka 10 sesi database per transaksi, walau tidak ada yang berubah. Daftar harga 15 menit juga disusun ulang setiap kali, jadi makin ramai makin lambat: 2,4 ms per transaksi saat sepi, 21,7 ms pada 30 transaksi per detik (laptop, SQLite).
2. **Bot tidak mengenali harga yang telat (L20).** `synced()` hanya melihat kapan harga diproses, bukan umur transaksinya. Keputusan bisa dijalankan pada harga lama. Pesan putus dan pulih memakai batas 60 detik yang sama, sehingga bolak-balik.

Porsi MEXC yang mungkin ikut telat mengirim data tidak bisa dipisahkan dari log lama.

## Perbaikan

- `bot/broker.py`: posisi aktif disimpan di memori, dan dibaca ulang setelah perubahan trade apa pun di proses ini tersimpan. Database hanya dibuka bila harga menyentuh SL, TP, likuidasi, limit, batas waktu, atau titik terbaik baru untuk trailing.
- `bot/engine/trigger_watcher.py` `PriceWindow`: hanya menyimpan harga yang masih bisa menjadi tertinggi atau terendah 15 menit.
- `bot/engine/ai_runner.py`: memakai `PriceWindow`; Setting re-entry dibaca paling sering sekali per detik.
- `bot/engine/runner.py`: umur harga diukur saat tiba, di luar selisih jam server dan MEXC. Di atas 15 detik (`FEED_LATE_S`), keputusan menunggu harga terkini. Bila harga telat lebih dari 1 menit, atau telatnya berlangsung lebih dari 1 menit, jawaban AI yang tertahan dibatalkan seperti saat harga putus. AI tidak ditanya dari harga yang telat. Harga REST memakai jam server, jadi tidak ikut menilai selisih jam.
- Pesan Telegram membedakan "telat" dan "putus". "Pulih" baru dikirim bila umur harga sudah 15 detik atau kurang. Log mencatat umur harga dan CPU bot, supaya kejadian berikutnya bisa dibedakan: CPU mendekati 100% berarti bot, rendah berarti MEXC atau jaringan.
- Halaman Proses, kartu status Dashboard, dan pemantau bot menampilkan "harga telat". Aturannya terdaftar di `bot/rules.py` (`late_price`).

## Dampak ke trading

- Aturan SL, TP, trailing, dan ukuran posisi tidak berubah. Setiap transaksi tetap diperiksa.
- Saat harga telat lebih dari 15 detik: entry, perubahan SL, level T1, dan tombol manual menunggu. Dulu langsung jalan pada harga lama.
- Database tidak berubah.

## Verifikasi

- 9 test gagal sebelum perbaikan pertama dan 6 test lagi sebelum perbaikan kedua, semuanya lolos sesudahnya (`tests/test_busy_market.py`).
- Review terpisah menemukan 2 masalah penting dan 3 kecil di bagian harga telat, semuanya diperbaiki di `b140840`. Uji acak 150 trade: hasil exit sama persis dengan cara lama yang selalu membaca database.
- Semua test: 1.527 lolos.
- Biaya per transaksi setelah perbaikan: 0,06 ms saat sepi, 0,015 ms pada 80 transaksi per detik, dengan lima posisi terbuka (laptop, SQLite).
- Di VPS setelah deploy: CPU bot 1,1% satu inti selama 50 detik, pada sekitar 5 transaksi per detik. Sebelumnya rata-rata 27% selama 82 menit. Log tanpa error.
- Belum teruji di VPS saat volume melonjak.

## Batas

- Trade yang diubah langsung di database selagi bot berjalan tidak terlihat sampai ada perubahan trade lain atau restart. Restart bot setelah mengubah data trade dengan tangan.
- Bila bot dimulai tepat saat pasar ramai, telatnya baru dikenali setelah ada satu harga yang terkini.
- L21 (database gagal saat SL tersentuh), B10 (pesan Telegram hilang), dan B11 (halaman web berbagi jalur dengan harga) belum diperbaiki.

## Rollback

`git revert b140840 a530517`, lalu restart bot.

## Pelajaran

Kode yang jalan di setiap transaksi harus diukur pada kondisi pasar paling ramai, bukan rata-rata.
