# Aturan kerja di repo ini

## Branch dulu, merge setelah disetujui
- Setiap perbaikan atau penambahan dikerjakan di branch baru (`fix/...`, `feat/...`, `docs/...`), dibuat sebelum edit pertama. Jangan commit langsung ke `main`.
- Commit dan push di branch itu, tunjukkan hasilnya, lalu tunggu persetujuan pemilik repo.
- Merge ke `main` dan push `main` hanya setelah pemilik repo bilang oke. Permintaan "commit dan push" berarti di branch, bukan merge ke `main`.

## Changelog di setiap perubahan
- Setiap perubahan yang memengaruhi perilaku bot dicatat di [`docs/CHANGELOG.md`](docs/CHANGELOG.md), terbaru di atas, dalam Bahasa Indonesia, mengikuti template di bagian atas file itu (gejala, penyebab, perubahan, dampak ke trading, verifikasi, status deploy, rollback).
- Perubahan dokumen saja cukup satu baris.
- Entri ditulis di branch yang sama dengan perubahannya. Perbarui "Status deploy" setelah perubahan aktif di lokal atau VPS.

## Test
- Jalankan `.venv/bin/pytest` sebelum minta persetujuan merge.
