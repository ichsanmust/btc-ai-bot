# Cek per jam hilang bila bot dimulai ulang di pergantian jam

Status: Selesai (2026-12-28, `ebaae59..3b16f7c`; aktif di VPS sejak 28 Des 18:39 WIB)

## Gejala

Ditemukan dari membaca kode saat pemilik bertanya soal restart akun AI, bukan dari kejadian di VPS. Bila bot mati pukul 17:59:58 dan siap 18:00:10, cek pukul 18:00 tidak dijalankan dan bot menunggu 19:00.

## Akar masalah

Jadwal per jam dihitung dari waktu bot selesai menyala (`next_boundary`), jadi pergantian jam yang jatuh selama restart tidak punya jadwal lagi. Cek yang sedang berjalan saat bot dihentikan juga tidak diulang.

## Perbaikan

- `bot/engine/runner.py`: `_catch_up_hour` dijalankan saat start. Pergantian jam yang terakhir selesai diperiksa disimpan di `bot_state` (`hour_check_ts`), ditulis setelah ceknya selesai.
- `_hour_step` dan `_planner_step` menunggu harga pertama setelah start. Sebelumnya cek dilewati bila harga itu datang beberapa detik setelah jadwalnya.
- Susulan dihentikan bila harga putus sampai lewat 15 menit, dan tidak menilai posisi yang baru dibuka di jam yang sama.
- `_drain_tasks` (`runner.py`) dan `drain` (`ai_runner.py`) memberi giliran ke event loop. Sebelumnya `stop()` bisa berputar tanpa henti bila tugas latar selesai tepat saat bot dihentikan, dan batas 10 detiknya tidak sempat jalan. Ditemukan dari test yang menggantung; belum diketahui pernah terjadi di VPS.
- `bot/engine/trigger_watcher.py`: batas susulan `HOUR_CATCH_UP_S` 15 menit, terdaftar di `bot/rules.py`.

## Dampak ke trading

- Sebelumnya di jam itu Trailing Stop akun AI dan AI Perencana tidak digeser, Position Manager tidak menilai, dan satu kesempatan entry terlewat. SL, TP, dan order tidak terpengaruh.
- Sekarang cek itu memakai harga live saat susulan, dengan filter tren, Daily Brake, dan Risk Guard yang sama. Prompt dan aturan entry tidak berubah. Tidak diuji replay, karena replay tidak menyimulasikan restart.

## Verifikasi

`tests/test_planner_runner.py`: susulan saat start tepat setelah, 20 detik, dan 10 menit setelah jamnya; tidak diulang bila sudah diperiksa; tidak dijalankan bila lebih dari 15 menit; cek yang terputus dianggap terlewat; harga pertama yang terlambat; harga putus saat susulan; posisi yang baru dibuka tidak dinilai. Review terpisah menemukan 4 hal kecil, semuanya diperbaiki.

## Rollback

`git revert` commit perbaikan, lalu restart bot. `hour_check_ts` yang tersisa di `bot_state` tidak dipakai kode lama.

## Pelajaran

Pekerjaan berkala yang penting perlu mencatat jadwal terakhir yang selesai, bukan hanya menghitung jadwal berikutnya dari waktu start.
