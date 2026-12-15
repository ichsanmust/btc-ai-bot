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

## Test
- Jalankan `.venv/bin/pytest` sebelum minta persetujuan merge.
