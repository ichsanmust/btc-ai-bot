# Aturan kerja di repo ini

## Branch dulu, merge setelah disetujui
- Setiap perbaikan atau penambahan dikerjakan di branch baru (`fix/...`, `feat/...`, `docs/...`), dibuat sebelum edit pertama. Jangan commit langsung ke `main`.
- Commit dan push di branch itu, tunjukkan hasilnya, lalu tunggu persetujuan pemilik repo.
- Merge ke `main` dan push `main` hanya setelah pemilik repo bilang oke. Permintaan "commit dan push" berarti di branch, bukan merge ke `main`.

## Changelog dan catatan bug fix
- Setiap perubahan dicatat satu baris di [`docs/CHANGELOG.md`](docs/CHANGELOG.md), terbaru di atas, dalam Bahasa Indonesia, di kelompok Perbaikan bug, Fitur, atau Dokumen, mengikuti format di bagian atas file itu.
- Setiap bug yang memengaruhi perilaku bot juga dapat file `docs/superpowers/fixes/YYYY-MM-DD-<topik>.md` (contoh: `2026-12-15-rr-rounding.md`): status, gejala dengan bukti, akar masalah, perbaikan dengan file, dampak ke trading, verifikasi, rollback, pelajaran. Baris changelog menautkan ke file itu, dan bug ditambahkan ke tabel di `docs/superpowers/README.md`.
- Perubahan yang mengubah strategi, aturan risiko, setting live, fitur, atau status/hasil paper test juga memperbarui [`docs/ringkasan-bot.md`](docs/ringkasan-bot.md) (bagian yang terdampak dan tanggal "Terakhir diperbarui").
- Semua ditulis di branch yang sama dengan perubahannya. Setelah perubahan aktif di lokal atau VPS, perbarui status di file `fixes/`, di tabel README, dan kolom Deploy di changelog.

## Aturan bot dan menu Proses
- Setiap aturan, angka trading, atau instruksi AI yang baru atau berubah didaftarkan di [`bot/rules.py`](bot/rules.py) di branch yang sama: nama, nilai, penjelasan singkat, dan cara mengubahnya (Setting atau kode). Angka ditulis sebagai konstanta bernama, supaya perubahannya tercatat otomatis di menu Proses.
- Pekerjaan berkala baru ditambahkan ke `JOBS` di [`bot/engine/runner.py`](bot/engine/runner.py), dan tahap keputusan baru ke `STAGES` di [`bot/process_log.py`](bot/process_log.py).
- Aturan berupa logika tanpa angka dan tanpa kode penolakan tidak bisa dideteksi test, jadi penjelasannya di `bot/rules.py` diperiksa sendiri setiap kali logikanya berubah.

## Status spec, plan, dan bug fix
- Setiap file di `docs/superpowers/specs/`, `plans/`, dan `fixes/` punya baris `Status:` di bagian atas. Pilihan status dan artinya ada di [`docs/superpowers/README.md`](docs/superpowers/README.md).
- Setiap kali status berubah (spec disetujui, eksekusi plan mulai, selesai, atau batal), perbarui baris `Status:` di file itu dan baris yang sama di tabel `docs/superpowers/README.md`. Spec, plan, atau bug fix baru langsung ditambahkan ke tabelnya.
- Saat Selesai, tulis tanggal dan rentang commit-nya.

## Model per task (hemat token)
- Saat menulis plan, setiap task diberi label `Tingkat: gampang|sedang|sulit · Model: haiku|sonnet|opus`. Pemilik repo boleh mengoreksi label sebelum eksekusi.
- Gampang → `haiku`: dokumen, rename, tambah field setting, test sederhana, perubahan tampilan kecil.
- Sedang → `sonnet`: fitur dengan langkah jelas di plan (endpoint API, halaman web, notifikasi).
- Sulit → `opus`: logika trading dan uang (Risk Guard, Position Sizer, Trailing Stop, Paper Broker, Daily Brake), timing atau konkurensi, prompt AI, debugging yang penyebabnya belum jelas. Bagian uang dan risiko selalu `opus`.
- Review hasil task: `sonnet`; untuk task sulit, `opus`. Task gampang tidak perlu subagent reviewer: sesi utama cukup memeriksa diff dan menjalankan pytest.
- Subagent dijalankan dengan model sesuai label. Task yang tidak saling bergantung dan tidak menyentuh file yang sama boleh jalan bersamaan; yang saling bergantung berurutan.
- Task yang sangat kecil (beberapa baris) dikerjakan langsung tanpa subagent, karena subagent membaca ulang konteks dari nol.
- Task yang labelnya sama dengan model sesi utama (misalnya task `opus` saat sesi utama memakai Opus) dikerjakan langsung di sesi utama, bukan dikirim ke subagent model yang sama: modelnya sama, tetapi subagent membaca ulang konteks tanpa cache. Review terpisah untuk task sulit tetap dijalankan.
- Beberapa task gampang berurutan yang kecil (misalnya changelog, status plan, README) digabung ke satu subagent `haiku`, supaya biaya membaca ulang konteks dibayar sekali.
- Brief subagent harus padat dan lengkap supaya subagent tidak menjelajah repo sendiri: teks task dari plan (bukan seluruh plan), file dan baris yang relevan, keputusan yang sudah diambil, perintah test, dan apa yang harus dilaporkan balik.
- Task berikutnya dengan model yang sama dan file yang berkaitan dikirim ke subagent yang sudah ada lewat SendMessage, bukan subagent baru, supaya konteksnya terpakai ulang. Subagent baru hanya untuk model yang berbeda, area kode yang lain, atau saat konteks subagent lama sudah terlalu panjang.

## Lokal atau VPS, dan perubahan database
- Setiap kali minta persetujuan merge atau push ke `main`, tanyakan ke pemilik repo: bot sudah di VPS atau masih di lokal?
- **Masih di lokal:** tidak perlu file di `database/update/`. Kalau perubahannya menyentuh database, backup dulu (`.venv/bin/python scripts/db.py backup --full-only --out data/backups`). Pemasangan pertama di VPS memakai backup penuh. Perubahan struktur tetap lewat migrasi Alembic.
- **Sudah di VPS:** setiap perubahan tabel, kolom, atau data wajib punya file bertanggal sampai menit di `database/update/`, dibuat dengan `.venv/bin/python scripts/db.py new <nama>` (struktur: buat migrasi Alembic dulu, lalu tambah `--revision <revisi>`). Aturan lengkap: [`database/README.md`](database/README.md). Update di VPS memakai Prompt 2 di [`docs/prompt-agent-vps.md`](docs/prompt-agent-vps.md).
- **Deploy:** setiap kali ada yang siap di-deploy, tanya pemilik repo dulu: pemilik menjalankan Prompt 2 sendiri, atau Claude yang deploy dari laptop dengan langkah Prompt 2 yang sama. Izin satu deploy tidak berlaku untuk deploy berikutnya.
- **Membaca data di VPS** (database, log, status): tanya pemilik repo dulu setiap kali, walau hanya membaca.
- Repo ini publik: file `database/init/*_full.sql.gz`, `data/llm.key`, dan rahasia lain tidak boleh di-commit.

## Test
- Jalankan `.venv/bin/pytest` sebelum minta persetujuan merge.
