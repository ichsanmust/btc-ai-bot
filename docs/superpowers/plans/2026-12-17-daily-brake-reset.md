# Plan: Reset Daily Brake manual (paper test)

Status: Selesai (2026-12-17, `1bc30b9..2f093b4`; di `main`, aktif di lokal sejak 06:22 WIB; tombol belum dicoba di browser)
Tanggal: 2026-12-17
Disetujui pemilik repo: 2026-12-17 ("lanjut aja")

## Tujuan
Selama paper test, pemilik bisa melepas Daily Brake tanpa menunggu 00:00 WIB atau mengubah Setting. "Mulai periode paper baru" juga melepas Daily Brake: trade periode lama di hari yang sama tidak dihitung lagi (temuan 2 audit setting, [fix](../fixes/2026-12-17-ai-brake-limits-in-status.md)).

## Desain
- `bot_state["brake_reset_ts"]` menyimpan waktu reset terakhir.
- `load_day_state` menghitung entry, rugi berturut, dan rugi harian hanya dari trade sesudah `max(awal hari WIB, brake_reset_ts)`. Cooldown SL hanya melihat SL sesudah `brake_reset_ts`.
- `reset_brakes(session, now)` (di `bot/daily_brake.py`) menyimpan `brake_reset_ts = now` dan mengosongkan `brakes_notified`, supaya bila brake aktif lagi di hari yang sama notifikasinya terkirim lagi.
- `start_new_period` memanggil `reset_brakes`.
- Setting, saldo, dan riwayat trade tidak berubah. Hanya akun AI yang punya Daily Brake (T1 tidak).
- Web: `POST /api/brakes/reset` (perlu login + CSRF seperti endpoint mutasi lain), tombol "Reset Daily Brake" di kartu Daily Brake Dashboard dengan konfirmasi. Reset dicatat di Aktivitas dan Telegram (`[PAPER] Daily Brake di-reset manual …`).

## Task
1. Inti Daily Brake: `reset_brakes`, `load_day_state` memakai `brake_reset_ts`, `start_new_period` memanggil reset, test. Tingkat: sulit · Model: opus (dikerjakan langsung, perubahan kecil).
2. Web: endpoint, tombol, notifikasi Aktivitas + Telegram, test API. Tingkat: sedang · Model: sonnet. Bergantung pada task 1.
3. Dokumen: changelog, README, status plan. Tingkat: gampang · dikerjakan langsung.
