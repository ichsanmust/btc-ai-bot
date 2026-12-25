# Restore backup lama gagal, dan update VPS tetap lanjut saat backup gagal

Status: Ditemukan (perbaikan di branch `fix/restore-dan-update-aman`, menunggu persetujuan merge)

Ditemukan saat panduan Cashflow dicoba di Ubuntu 24.04, lalu diperiksa di app ini. Belum pernah terjadi di pemakaian nyata.

- **Gejala:**
  - Backup versi lama yang diimpor dengan `gunzip -c ... | mysql` ke database yang sudah lebih baru membuat migrasi berhenti, misalnya `Table 'llm_connections' already exists`. Aplikasi menjalankan migrasi saat start, jadi tidak bisa menyala.
  - Bila backup gagal, blok update di panduan VPS tetap menjalankan `git pull`, migrasi, dan restart.
  - Dua backup dalam menit yang sama gagal dengan `FileExistsError`.
- **Akar masalah:** dump hanya menghapus tabel yang ada di dalamnya, sehingga tabel yang lebih baru tertinggal. Blok update tidak berhenti saat satu perintah gagal. Nama file backup hanya sampai menit.
- **Perbaikan:**
  - `scripts/db.py restore <file>`: tanpa `--yes` hanya menampilkan rencana. Dengan `--yes`, isi sekarang disimpan dulu, semua tabel app diganti, lalu dimigrasikan. Berhenti sebelum mengubah apa pun bila aplikasi masih jalan, file rusak atau bukan backup app ini, backup lebih baru dari kode, atau ada tabel app lain.
  - `scripts/db.py backup` menambahkan detik bila nama filenya sudah dipakai.
  - Blok update di `docs/deploy-vps.md` dan `docs/deploy-vps-existing.md` memakai `set -e`. Cek port SSH juga mengenali port yang dibuka lewat systemd (Ubuntu 24.04).
  - `docs/deploy-local.md` dan `database/README.md` memakai perintah restore baru.
- **Dampak ke trading:** tidak ada. Logika trading, setting, dan struktur database tidak berubah; bot tidak perlu dinyalakan ulang.
- **Verifikasi:** di server MySQL 8.0 sementara dengan data contoh, backup dari revisi 0002, 0003, dan 0004 gagal dipulihkan dengan cara lama dan berhasil dengan perintah baru; kembali ke backup terbaru menghasilkan isi yang sama. Blok update dicoba dengan backup yang sengaja digagalkan dan berhenti sebelum `git pull`. Semua 695 test lulus. Database asli tidak disentuh, dan panduan app ini belum dicoba utuh di VPS.
- **Rollback:** `git revert` commit perbaikan ini.
- **Pelajaran:** backup baru bisa dipercaya setelah restore-nya dicoba dari versi lama, dan blok yang dijalankan agent harus berhenti sendiri saat gagal.
