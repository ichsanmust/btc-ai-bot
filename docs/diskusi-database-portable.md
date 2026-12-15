# Diskusi: database portable (MySQL → SQLite)

Status: Diputuskan 2026-12-15: tetap MySQL (tidak ada perubahan kode)
Tanggal: 2026-12-15

## Keadaan sekarang
- Bot memakai SQLAlchemy 2 + Alembic, `DATABASE_URL` default `mysql+pymysql://...` (`.env.example`).
- Kode sudah jalan di SQLite: semua test memakai SQLite, `scripts/seed_demo.py` memakai `data/demo.db`, `bot/db.py` sudah membedakan `sqlite`.
- Bot dan web jalan dalam satu proses (`python -m bot`), jadi hanya satu penulis ke database.

## Usulan: SQLite satu file
`DATABASE_URL=sqlite:////opt/btc-ai-bot/data/bot.db` (VPS) atau `sqlite:///data/bot.db` (lokal).

Kelebihan:
- Pindah server = salin satu file. Tidak perlu install MySQL, user, password root.
- Backup: `sqlite3 data/bot.db ".backup backup.db"` (aman saat bot jalan).
- Export/import: `.dump` ke SQL, atau `.mode csv` per tabel; file bisa dibuka di DB Browser for SQLite / DBeaver.

Risiko dan yang perlu disiapkan:
- Konkurensi: aktifkan `PRAGMA journal_mode=WAL` dan `busy_timeout` di `make_engine` supaya web membaca tanpa mengunci loop bot.
- Jangan salin file `.db` saat bot jalan tanpa `.backup` (file `-wal` bisa tertinggal).
- Migrasi Alembic di SQLite: `ALTER TABLE` terbatas, migrasi berikutnya perlu `batch_alter_table`.
- Pindah data MySQL yang sudah ada: skrip sekali jalan (baca semua tabel lewat SQLAlchemy, tulis ke SQLite), lalu cek jumlah baris dan saldo akun AI/T1 sama.

## Alternatif
- Tetap MySQL, tambah skrip export/import (`mysqldump`) — tetap butuh server MySQL.
- PostgreSQL — sama berat dengan MySQL untuk kebutuhan portabilitas.
- DuckDB — bagus untuk analisis, bukan untuk penulisan transaksi bot.

## Langkah bila disetujui
1. Pragma WAL + busy_timeout di `bot/db.py`, test.
2. Skrip migrasi data MySQL → SQLite + verifikasi.
3. Ubah `.env.example`, `docs/deploy-local.md`, `docs/deploy-vps*.md`, skrip backup.
