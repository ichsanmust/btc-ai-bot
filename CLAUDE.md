# Aturan kerja di repo ini

## Branch dulu, merge setelah disetujui
- Setiap perbaikan atau penambahan dikerjakan di branch baru (`fix/...`, `feat/...`, `docs/...`), dibuat sebelum edit pertama. Jangan commit langsung ke `main`.
- Commit dan push di branch itu, tunjukkan hasilnya, lalu tunggu persetujuan pemilik repo.
- Merge ke `main` dan push `main` hanya setelah pemilik repo bilang oke. Permintaan "commit dan push" berarti di branch, bukan merge ke `main`.

## Changelog dan catatan bug fix
- Setiap perubahan dicatat satu baris di [`docs/CHANGELOG.md`](docs/CHANGELOG.md), terbaru di atas, dalam Bahasa Indonesia, di kelompok Perbaikan bug, Fitur, atau Dokumen, mengikuti format di bagian atas file itu.
- Setiap bug yang memengaruhi perilaku bot juga dapat file `docs/superpowers/fixes/YYYY-MM-DD-<topik>.md` (contoh: `2026-12-15-rr-rounding.md`): status, gejala dengan bukti, akar masalah, perbaikan dengan file, dampak ke trading, verifikasi, rollback, pelajaran. Baris changelog menautkan ke file itu, dan bug ditambahkan ke tabel di `docs/superpowers/README.md`.
- Semua ditulis di branch yang sama dengan perubahannya. Setelah perubahan aktif di lokal atau VPS, perbarui status di file `fixes/`, di tabel README, dan kolom Deploy di changelog.

## Status spec, plan, dan bug fix
- Setiap file di `docs/superpowers/specs/`, `plans/`, dan `fixes/` punya baris `Status:` di bagian atas. Pilihan status dan artinya ada di [`docs/superpowers/README.md`](docs/superpowers/README.md).
- Setiap kali status berubah (spec disetujui, eksekusi plan mulai, selesai, atau batal), perbarui baris `Status:` di file itu dan baris yang sama di tabel `docs/superpowers/README.md`. Spec, plan, atau bug fix baru langsung ditambahkan ke tabelnya.
- Saat Selesai, tulis tanggal dan rentang commit-nya.

## Model per task (hemat token)
- Saat menulis plan, setiap task diberi label `Tingkat: gampang|sedang|sulit · Model: haiku|sonnet|opus`. Pemilik repo boleh mengoreksi label sebelum eksekusi.
- Gampang → `haiku`: dokumen, rename, tambah field setting, test sederhana, perubahan tampilan kecil.
- Sedang → `sonnet`: fitur dengan langkah jelas di plan (endpoint API, halaman web, notifikasi).
- Sulit → `opus`: logika trading dan uang (Risk Guard, Position Sizer, Trailing Stop, Paper Broker, Daily Brake), timing atau konkurensi, prompt AI, debugging yang penyebabnya belum jelas. Bagian uang dan risiko selalu `opus`.
- Review hasil task: `sonnet`; untuk task sulit, `opus`.
- Subagent dijalankan dengan model sesuai label. Task yang tidak saling bergantung dan tidak menyentuh file yang sama boleh jalan bersamaan; yang saling bergantung berurutan.
- Task yang sangat kecil (beberapa baris) dikerjakan langsung tanpa subagent, karena subagent membaca ulang konteks dari nol.

## Test
- Jalankan `.venv/bin/pytest` sebelum minta persetujuan merge.
