# Folder database

| Folder | Isi | Masuk git? |
|---|---|---|
| `init/` `<waktu>_schema.sql` | struktur tabel saja, tanpa data | ya |
| `init/` `<waktu>_full.sql.gz` | struktur dan isi database lokal, untuk pemasangan pertama di VPS | **tidak pernah** |
| `update/` `<waktu>_<nama>.sql` | perubahan setelah init: tabel, kolom, atau data | ya |

`<waktu>` adalah `YYYY-MM-DD_HHMM` (WIB), misalnya `2026-12-25_0918`. Urutan nama file sama dengan urutan waktunya, jadi yang paling bawah selalu yang terbaru.

**Repo ini publik.** File `_full` berisi token Telegram, hash password login, API key AI terenkripsi, dan histori trade, jadi di-ignore oleh git. Kirim ke VPS lewat `scp`. Sesi login tidak ikut di-dump. Kunci pembuka API key ada di `data/llm.key`, tidak pernah ikut di-dump. Bila tidak dikirim ke VPS, API key AI diisi ulang di Setting.

## Backup awal dari Mac

```bash
.venv/bin/python scripts/db.py backup
```

Untuk deploy pertama, matikan bot di Mac dulu baru jalankan perintah ini, supaya tidak ada trade yang tertinggal. Setelah VPS dipakai, data VPS yang utama: jangan mengimpor `_full` lagi ke sana, karena file itu menghapus tabel yang ada.

## Mengembalikan backup

```bash
.venv/bin/python scripts/db.py restore data/backups/<file>_full.sql.gz         # hanya menampilkan rencana
.venv/bin/python scripts/db.py restore data/backups/<file>_full.sql.gz --yes   # aplikasi harus mati
```

Isi database sekarang disimpan dulu di `data/backups/`. Detail: [deploy-local.md](../docs/deploy-local.md), Tahap 11.

## Mencatat perubahan

Wajib setelah bot berjalan di VPS. Selama masih di lokal, file di `update/` tidak perlu dibuat: hasil perubahannya sudah ikut di backup penuh yang dipakai untuk pemasangan pertama. Perubahan struktur tetap butuh migrasi Alembic.

**Struktur (tabel, kolom, indeks):** buat migrasi Alembic di `migrations/versions/` seperti biasa, lalu buat catatannya. SQL-nya diambil dari migrasi itu:

```bash
.venv/bin/python scripts/db.py new tambah_kolom_x --revision 0006
```

**Data (koreksi atau isi baru):** buat file, lalu tulis `INSERT`, `UPDATE`, atau `DELETE` di dalamnya. Jangan menulis rahasia, karena file ini masuk git.

```bash
.venv/bin/python scripts/db.py new koreksi_fee
```

File yang sudah di-push tidak diubah lagi. Bila ada yang salah, buat file baru.

## Menjalankan perubahan (lokal dan VPS)

```bash
.venv/bin/python scripts/db.py status   # yang TERTUNDA
.venv/bin/python scripts/db.py apply    # jalankan dari yang terlama
```

- Setiap file dijalankan sekali dan dicatat di tabel `db_updates`.
- File struktur dijalankan lewat Alembic, jadi aman walau bot sudah menjalankan migrasinya saat start. Jangan mengimpor file itu langsung dengan `mysql`.
- File data berjalan dalam satu transaksi: bila satu baris gagal, seluruh file dibatalkan dan proses berhenti. Perintah struktur (`ALTER`, `CREATE`, `DROP`, ...) di file data ditolak.
