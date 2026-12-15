# Aturan kerja di repo ini

## Branch dulu, merge setelah disetujui
- Setiap perbaikan atau penambahan dikerjakan di branch baru (`fix/...`, `feat/...`, `docs/...`), dibuat sebelum edit pertama. Jangan commit langsung ke `main`.
- Commit dan push di branch itu, tunjukkan hasilnya, lalu tunggu persetujuan pemilik repo.
- Merge ke `main` dan push `main` hanya setelah pemilik repo bilang oke. Permintaan "commit dan push" berarti di branch, bukan merge ke `main`.

## Changelog di setiap perubahan
- Setiap perubahan yang memengaruhi perilaku bot dicatat di [`docs/CHANGELOG.md`](docs/CHANGELOG.md), terbaru di atas, dalam Bahasa Indonesia, mengikuti template di bagian atas file itu (gejala, penyebab, perubahan, dampak ke trading, verifikasi, status deploy, rollback).
- Perubahan dokumen saja cukup satu baris.
- Entri ditulis di branch yang sama dengan perubahannya. Perbarui "Status deploy" setelah perubahan aktif di lokal atau VPS.

## Status spec dan plan
- Setiap file di `docs/superpowers/specs/` dan `docs/superpowers/plans/` punya baris `Status:` di bagian atas: Draft, Disetujui, Sedang dikerjakan, Selesai, atau Dibatalkan (arti dan format di [`docs/superpowers/README.md`](docs/superpowers/README.md)).
- Setiap kali status berubah (spec disetujui, eksekusi plan mulai, selesai, atau batal), perbarui baris `Status:` di file itu dan baris yang sama di tabel `docs/superpowers/README.md`. Spec atau plan baru langsung ditambahkan ke tabel.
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
