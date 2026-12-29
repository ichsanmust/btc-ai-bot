# SL dan TP terlewat saat WebSocket MEXC putus

Status: Selesai (2026-12-29, `d29e06e..005aa67`; aktif di VPS sejak 29 Des 16:24 WIB)

## Gejala

Ditemukan saat review perbaikan [tp-sl-sumbu-terlewat](2026-12-29-tp-sl-sumbu-terlewat.md), bukan dari trade yang salah. WebSocket di VPS putus beberapa kali pada 28 Des malam.

## Akar masalah

Saat WebSocket putus, harga datang dari REST tiap 5 detik. Candle 1 menit hanya diperiksa bila tidak ada harga lebih dari 60 detik. Harga REST membuat syarat itu tidak pernah terpenuhi, jadi sentuhan singkat di antara dua harga REST terlewat.

## Perbaikan

- `bot/market/feed.py`: masa tanpa aliran transaksi dilaporkan sebelum setiap harga REST (tiap 5 detik) dan sekali lagi saat tersambung. Kanal transaksi yang diam lebih dari 15 detik sementara ticker jalan juga dilaporkan. Transaksi lama yang menumpuk di sambungan macet tidak dianggap harga sekarang.
- `bot/engine/runner.py`: masa itu diperiksa dari candle 1 menit sebelum harga berikutnya dipakai, jadi SL baru atau entry menunggu hasilnya. Satu percobaan paling lama 10 detik (bila ada funding jatuh tempo, bisa ditambah 15 detik).
- Bila candle gagal diambil, harga live diproses lagi dan pemeriksaan diulang setelah 5, 15, 30, lalu tiap 60 detik. Gagal lebih dari 5 menit mengirim satu pesan Telegram.
- Saat aliran transaksi pulih, pemeriksaan langsung dijalankan tanpa menunggu jeda itu.
- Bila bot dimulai ulang sebelum masa itu selesai diperiksa, pemulihan mulai dari awal masa tersebut.
- Cek darurat volume 5 menit menunggu pemeriksaan ini, tidak dilewati.
- Jawaban AI yang sedang ditunggu tetap berlaku, karena harga tidak benar-benar berhenti.

## Dampak ke trading

- SL, TP, order limit, level T1, dan skenario AI Perencana selama WebSocket putus ikut diperiksa, untuk semua akun.
- Pesan Telegram dari pemeriksaan ini diberi keterangan "Terjadi saat data harga putus".
- Bila SL dan TP tersentuh di candle yang sama, SL yang dihitung (aturan lama, supaya hasil tidak terlalu bagus).
- Aturan strategi, risiko, dan prompt tidak berubah.

## Yang tidak berubah

- SL yang ditemukan dari candle tidak membuka re-entry akun AI, sama seperti pemulihan setelah bot mati.
- Order limit yang terisi dari candle dinilai dengan high dan low seluruh menit itu. TP yang tersentuh sebelum terisi di menit yang sama bisa ikut dihitung; perlu candle 1 menit yang sangat panjang, jadi jarang.
- SL atau entry yang berubah di menit yang sama dengan sentuhan singkat: candle 1 menit tidak bisa menunjukkan mana yang lebih dulu, jadi hanya harga tutup menit itu yang dipakai.
- Pengaman ini hanya untuk pencatatan paper. Untuk live, SL dan TP perlu dipasang sebagai order di MEXC dan posisinya dicocokkan ke MEXC.
- Bila candle MEXC gagal diambil dan SL digeser sebelum pemeriksaan berhasil, sentuhan singkat di masa itu tetap bisa terlewat.

## Verifikasi

- `tests/test_feed.py` dan `tests/test_price_gap.py`: sumbu saat WebSocket putus, candle gagal atau lambat, SL yang digeser di masa itu, restart di tengahnya, transaksi lama dari sambungan macet, dan kanal transaksi yang mati. Test itu gagal sebelum perbaikan.
- Uji langsung ke MEXC dari laptop: sambungan diputus 12 detik, seluruh masa itu dilaporkan tanpa bagian yang hilang.
- Candle 1 menit MEXC diukur telat paling lama sekitar 0,5 detik dari transaksi.
- Dua putaran review terpisah. Semua temuan sedang diperbaiki; sisanya dicatat di bagian "Yang tidak berubah".

## Rollback

`git revert` commit perbaikan, lalu restart bot. Tidak ada perubahan database.

## Pelajaran

Harga cadangan yang jarang tidak boleh dianggap sama lengkapnya dengan aliran utama.
