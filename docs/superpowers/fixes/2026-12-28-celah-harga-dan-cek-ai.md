# Harga yang terlewat saat feed putus, Telegram yang menahan harga, dan cek AI yang hilang

Status: Diperbaiki (2026-12-28; aktif di VPS sejak 28 Des 05:46 WIB)

Ditemukan lewat pemeriksaan kode, bukan dari kerugian yang sudah terjadi. Semua gejala di bawah ditiru dengan test, kecuali yang ditandai "dari kode".

## Gejala dan akar masalah

- **Harga saat feed putus tidak diperiksa.** Candle 1 menit hanya diputar ulang saat bot start. Bila harga putus sementara bot tetap jalan, SL dan TP yang tersentuh di jeda itu terlewat. Bila pemeriksaan saat start gagal, ia tidak diulang (dari kode).
- **Telegram menahan harga.** Pesan dikirim di jalur yang sama dengan pemrosesan harga, sehingga Telegram yang lambat menunda cek SL dan TP.
- **`CLOSE_NOW` bisa gugur.** Isian `reverse` yang tidak lengkap membuat seluruh jawaban Position Manager ditolak, padahal balik arah sudah dimatikan.
- **Cek AI hilang tanpa kabar.** Candle yang gagal diambil melewatkan cek per jam tanpa catatan dan tanpa Telegram. Umur candle 1h, 4h, dan 1d juga tidak dicek (dari kode).

## Perbaikan

- **Celah harga** ([`bot/engine/runner.py`](../../../bot/engine/runner.py)): bila harga diam lebih dari 60 detik, candle 1 menit di jeda itu diputar ulang dulu, dan harga baru ditahan sampai selesai. Gagal: dicoba lagi tiap 5 detik. Setelah harga kembali 5 menit dan candle tetap tidak didapat, harga diproses lagi dan Telegram memberi tahu bahwa SL dan TP di jeda itu mungkin terlewat.
- **Perubahan tidak diadu dengan harga lama:** jawaban AI, trailing, dan level T1 baru dijalankan pada harga live berikutnya. Entry yang ditanyakan sebelum harga putus dibatalkan (`price_gap`), dan untuk posisi yang masih terbuka AI ditanya ulang dengan data baru. Cek per jam yang tertahan selama gangguan memakai jam, candle, dan ATR setelah harga kembali. Candle dari sebelum SL, order, atau level T1 berubah tidak dipakai; bila perubahan terjadi di tengah candle, hanya harga tutupnya yang dipakai.
- **Funding** yang jatuh di dalam celah dibebankan pada waktunya, sebelum posisi keluar.
- **Telegram** ([`bot/notifier.py`](../../../bot/notifier.py)): dikirim lewat antrean terpisah, urut, maksimal 200 pesan, dan dihabiskan paling lama 5 detik saat bot berhenti.
- **`reverse`** ([`bot/ai/schemas.py`](../../../bot/ai/schemas.py)): diabaikan sepenuhnya. Prompt sengaja tidak diubah.
- **Data pasar** ([`bot/market/feed.py`](../../../bot/market/feed.py), [`bot/engine/ai_runner.py`](../../../bot/engine/ai_runner.py)): candle yang gagal, bolong, atau basi diminta ulang 3 kali untuk AI dan 20 kali untuk level T1. Bila tetap gagal, cek AI tercatat gagal di Audit (tidak dihitung sebagai panggilan AI) dan Telegram memberi tahu sekali per gangguan, lalu sekali saat pulih.

## Dampak ke trading

- Dalam keadaan normal strategi, aturan risiko, dan prompt tidak berubah. Order dari AI terisi pada harga live berikutnya, biasanya sekitar satu detik lebih lambat.
- Setelah gangguan, SL dan TP yang terlewat tercatat pada harga dan waktu candle-nya. Hasil paper test pada jam gangguan bisa berbeda dari versi lama.
- Bila SL digeser di tengah satu menit lalu harga putus di menit itu, sentuhan SL di sisa menit yang sama hanya terlihat dari harga tutup menitnya. Ini dipilih supaya posisi tidak ditutup oleh harga dari sebelum SL digeser.

## Verifikasi

- Test: [`tests/test_price_gap.py`](../../../tests/test_price_gap.py) dan tambahan di `test_runner.py`, `test_ai_runner.py`, `test_notifier.py`, `test_schemas.py`, `test_agents.py`. Seluruh test lulus.
- Diperiksa terpisah dua kali. Putaran pertama menemukan perubahan di tengah celah yang bisa menutup posisi secara salah, putaran kedua menemukan cek per jam yang memakai jam lama setelah gangguan panjang. Keduanya sudah diperbaiki dengan test; perbaikan terakhir tidak diperiksa ulang oleh pemeriksa terpisah.
- Belum pernah dicoba dengan gangguan MEXC yang sebenarnya.

## Yang belum ditangani

- Funding yang jatuh saat bot mati tidak dibebankan, dan celah yang melewati dua waktu funding hanya membebankan yang pertama.

## Yang dipantau setelah aktif

Pesan "Terjadi saat data harga putus", "celah harga tidak bisa diperiksa", dan "data pasar gagal diambil".

## Rollback

`git revert` rentang commit perbaikan ini, lalu restart bot. Database tidak berubah.

## Pelajaran

Memutar ulang harga lama hanya aman bila keadaan posisi pada waktu itu juga diketahui. Setiap perubahan SL, order, atau level perlu waktu, dan harga dari sebelum waktu itu tidak boleh menyentuhnya.
