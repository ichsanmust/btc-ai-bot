# Tombol "Mulai versi baru" untuk AI Perencana

Status: Selesai 2027-01-01 (`f9ce59c`), di VPS sejak 1 Jan 11:04 WIB

## Kenapa
Pemilik ingin terus menyetel AI Perencana sampai bagus. Batas berhenti total −10R menghitung sejak akun dibuat dan tidak bisa kembali nol, jadi percobaan berikutnya ikut menanggung rugi percobaan sebelumnya. Per 1 Jan 2027 hasilnya −6,83R dari 14 trade, sisa 3,17R.

## Yang dibuat
- Tombol **Mulai versi baru** di Setting, kartu Versi AI Perencana, dengan konfirmasi. Telegram dan Aktivitas mencatatnya.
- Trade ikut versi yang berjalan saat trade itu dibuat. Posisi yang masih terbuka tetap dijaga, dan hasilnya masuk versi lama.
- Mulai dari nol: berhenti total −10R, pengingat 30 trade, dan Rapor AI Perencana (termasuk pembanding akun AI).
- Tidak berubah: saldo, Daily Brake, Setting, periode paper, skenario yang sedang ditunggu, akun lain, dan semua trade lama.
- Ditolak bila versi yang berjalan belum punya trade, supaya tekan dua kali tidak membuat versi kosong. Halaman yang masih menampilkan versi lama (misalnya di perangkat lain) juga ditolak.
- Performa menampilkan tabel **Hasil per versi** begitu ada lebih dari satu versi.

Rapor keputusan (simulasi) dihitung per versi sejak perubahan pemilik 1 Jan 2027 (awalnya sejak akun dibuat): yang tampil versi sekarang, versi lama bisa dipilih. Skenario ikut versi yang menulisnya. Alasan "berhenti total" pada rally atau crash di rapor itu memakai versi yang berjalan saat geraknya terjadi.

## Cara yang dipertimbangkan
1. **Daftar waktu mulai di `bot_state`** (dipilih): tanpa perubahan tabel, versi sebuah trade dihitung dari waktu dibuatnya.
2. Kolom versi di tabel trade: perlu migrasi dan file update database di VPS, tanpa manfaat tambahan.
3. Ikut periode paper: periode dipakai bersama empat akun dan mengembalikan saldo semuanya.

## Kode
`bot/planner_versions.py`, dipakai `bot/engine/planner.py`, `bot/performance.py`, `bot/decision_report.py`, `bot/web/api.py` (`POST /api/planner/version`), dan `bot/web/status.py`. Test: `tests/test_planner_versions.py`, `tests/test_web.py`.

## Risiko
Batas −10R adalah pengaman. Menekan tombol ini berkali-kali tanpa mengubah cara kerjanya sama dengan menghapus batas itu. Saat memakai uang asli, aturan ini perlu ditinjau lagi.
