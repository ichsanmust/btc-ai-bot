# TP dan SL terlewat saat harga hanya menyentuh sebentar

Status: Selesai (2026-12-29, `8a3c4ae..8ef99f2`; aktif di VPS sejak 29 Des 16:05 WIB)

## Gejala

Trade #24 (AI Perencana, SHORT dari 49.145, TP 48.270) tidak ditutup saat TP tersentuh. Candle 1 menit MEXC pukul 15:07 WIB mencatat low 48.258. Posisi baru keluar lewat tutup separuh 15:21 dan SL terkunci 15:28.

## Akar masalah

Bot memeriksa SL dan TP hanya pada harga `push.ticker` MEXC. Diukur 29 Des: datang rata-rata tiap 2,5 detik, paling lama 4,2 detik, dan melewatkan puncak harga sampai 25 USDT dalam 100 detik. Harga di antara dua ticker tidak pernah sampai ke broker. Candle 1 menit hanya dipakai setelah bot mati atau harga putus.

Bot tidak menyimpan setiap ticker, jadi penyebab untuk #24 disimpulkan dari pola ini. Log tidak menunjukkan harga putus saat itu.

## Perbaikan

- `bot/market/feed.py`: berlangganan `push.deal`, dan setiap transaksi diteruskan ke semua akun, diurutkan dari yang terlama (MEXC sering mengirim yang terbaru di depan).
- Harga ticker hanya dipakai bila tidak ada transaksi lebih dari 5 detik (`DEAL_SILENT_S`). Cadangan REST tetap sama.
- `bot/engine/trigger_watcher.py`: re-entry akun AI paling cepat 3 detik setelah SL (`STOP_HUNT_MIN_S`). Tanpa ini pantulan sepersekian detik menghabiskan kesempatan yang hanya sekali; dulu tertahan sendiri oleh jeda ticker.
- `bot/rules.py`: aturan "Harga untuk SL dan TP" di menu Proses.

## Dampak ke trading

- Trade #24 tercatat +1,54R (+15,06 USDT). Bila TP tercatat, hasilnya sekitar +2,67R (+26,04 USDT). Data lama tidak diubah.
- Berlaku untuk keempat akun. SL juga lebih sering kena, jadi hasil lama bisa terlalu buruk atau terlalu bagus.
- Zona dan harga batal skenario, level entry T1, serta pemicu darurat juga melihat sentuhan singkat, jadi AI bisa sedikit lebih sering dipanggil. Selain jeda re-entry di atas, angka aturannya tidak berubah.
- Trade sebelum dan sesudah perbaikan ini diukur dengan cara berbeda; perhatikan saat menilai paper test.

## Verifikasi

- `tests/test_feed.py`: tiruan trade #24 untuk TP dan SL, urutan transaksi, transaksi terlambat, dan ticker sebagai cadangan. Test itu gagal sebelum perbaikan.
- Uji langsung ke MEXC selama satu menit penuh: high dan low yang diterima bot sama persis dengan candle 1 menit (48.655,0 dan 48.618,3).

- Review terpisah: tidak ada yang menghalangi merge. Tiga catatan diperbaiki (jeda re-entry, urutan transaksi di milidetik yang sama, harga setelah cadangan REST). Transaksi telat antar pesan diukur: 0 dari 233.

## Belum tertutup

Saat WebSocket putus, harga datang dari REST tiap 5 detik. Selama REST jalan, candle 1 menit tidak diperiksa ulang, jadi sentuhan singkat di masa itu masih bisa terlewat. Celah ini sudah ada sebelum perbaikan ini dan dikerjakan di [celah-websocket-putus](2026-12-29-celah-websocket-putus.md).

## Rollback

`git revert` commit perbaikan, lalu restart bot. Tidak ada perubahan database.

## Pelajaran

Harga ticker adalah potret berkala, bukan semua harga yang terjadi. Pengecekan SL dan TP perlu memakai aliran transaksi.
