# SL terlewat saat database gagal, dan temuan lain pemeriksaan kedua

Status: Aktif di VPS sejak 2027-01-02 08:27 WIB (`67f7d91`, `8beb00c`, `3a7e73a`, `0baa5e9`)

## Gejala

Ditemukan lewat pemeriksaan kode, dibuktikan dengan test. Belum diketahui apakah pernah mengubah hasil trade di VPS, karena database-nya tidak dibaca.

- **L21:** database gagal 30 detik saat harga 500 di bawah SL, lalu harga kembali. Posisi tetap terbuka dan tidak ada kabar.
- **L22:** T1 yang sudah selesai masuk lagi di level yang sama setelah bot di-restart.
- **L23, L24:** "R jika ditahan" mencatat −1,12R saat broker mencatat −4,16R. Satu gagal ambil candle membatalkan semua hasil.
- **L25:** limit yang langsung kena SL dikabarkan dengan ukuran 0.
- **L26:** saat pemulihan, TP bisa dianggap kena dari harga sebelum limit terisi.
- **L27:** cek lonjakan tidak dicoba ulang bila candle 15 menit dari MEXC terlambat.
- **L28:** level T1 yang gagal dipasang saat start tertulis selesai di Jadwal.
- **B10:** pesan Telegram yang gagal langsung dibuang. Terjadi di VPS 2 Jan 07.14.04.

## Akar masalah

Kegagalan dicatat di log, tetapi langkahnya dianggap selesai: harga ditandai sudah diproses, pesan dikeluarkan dari antrean, dan level T1 tidak diingat setelah restart.

## Perbaikan

- `bot/engine/runner.py`: harga yang gagal diproses dicatat per akun, lalu diperiksa ulang dari candle 1 menit. Sampai selesai, perubahan SL otomatis, jawaban AI, entry di candle 15 menit, level T1 akun itu, dan periode baru menunggu, paling lama 2 menit (`FAILED_HOLD_S`), atau 4 menit bila gagalnya putus-nyambung. Akun lain tetap jalan, kecuali Lonjakan dan AI Perencana yang bergantian di candle 15 menit. Akun yang pemulihannya gagal dicoba lagi selama 1 jam (`BROKEN_GIVE_UP_S`). Candle tutup dipakai bersama selama 60 detik, dan candle yang terlambat diminta ulang.
- `bot/engine/t1_baseline.py`: candle 4 jam yang levelnya sudah ditangani disimpan (`t1_arm_ts`, `t1_arm_trade`, dan yang sama untuk `t1l` di `bot_state`).
- `bot/performance.py`: keluar di harga pembukaan bila melompati SL. Hasil disimpan per trade, dan candle yang tidak kunjung ada tidak diminta lagi setelah 14 hari.
- `bot/broker.py`: di candle yang mengisi limit, TP dan harga terbaik hanya dari harga penutupan.
- `bot/notifier.py`: pesan yang gagal dicoba lagi setelah 5, 15, 60, lalu tiap 300 detik selama 24 jam, mengikuti `retry_after` dari Telegram.

## Dampak ke trading

- SL dan TP yang tersentuh saat database gagal tetap dijalankan, di harga dari candle 1 menit.
- T1 dan T1-LONG tidak lagi masuk dua kali di level yang sama. Trade T1 yang dibuka tepat setelah restart sebelum perbaikan ini perlu dicek saat membandingkan hasil.
- "R jika ditahan" yang sudah tersimpan tidak dihitung ulang.
- Syarat entry, jarak SL, TP, dan ukuran posisi tidak berubah.

## Verifikasi

- Setiap perbaikan perilaku punya test di `tests/test_second_check.py`.
- Review terpisah menemukan 2 masalah penting, 1 sedang, dan 3 kecil pada perbaikan pertama, antara lain SL yang digeser sebelum pemeriksaan ulang menutupi SL lama yang tersentuh. Semuanya diperbaiki di `3a7e73a`. Review kedua menemukan 2 masalah sedang dan 4 kecil, antara lain pemulihan AI Perencana yang gagal dianggap selesai, dan Lonjakan menutup posisi AI Perencana sebelum SL-nya diperiksa. Semuanya diperbaiki di `0baa5e9`, dengan test, tanpa review ketiga.
- Semua test: 1.579 lolos.
- VPS setelah deploy: migrasi 0009 dan empat indeks terpasang, log tanpa error, langkah 15 menit pertama lewat, posisi T1 yang terbuka dilanjutkan, app lain tetap sehat.
- Belum teruji dengan MySQL yang benar-benar mati.

## Batas

- Setelah koneksi Telegram habis waktu, pesan yang sama bisa sampai dua kali.
- Bila MEXC tidak memberi candle lebih dari 2 menit setelah akun pulih, langkah akun itu jalan lagi dan sentuhan SL di masa itu masih bisa terlewat. Telegram mengabarkan bila pemeriksaannya gagal terus selama 5 menit.
- Masa WebSocket putus dengan harga REST tetap datang memakai aturan lama: perubahan SL dari jawaban AI tidak menunggu pemeriksaannya.

## Rollback

`git revert 0baa5e9 3a7e73a 8beb00c 67f7d91`, lalu restart bot. `8beb00c` membawa migrasi 0009 (empat indeks): jalankan `alembic downgrade 0008` sebelum revert. Data tidak berubah.

## Pelajaran

Langkah yang gagal harus meninggalkan jejak "belum selesai", bukan hanya baris log.
