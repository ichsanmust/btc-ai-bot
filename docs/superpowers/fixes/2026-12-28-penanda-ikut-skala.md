# Penanda chart tertinggal saat skala harga digeser

Status: Diperbaiki di branch `fix/penanda-ikut-skala`, menunggu merge

Dilaporkan pemilik pada 2026-12-28.

- **Gejala:** saat skala harga di kanan chart digeser, candle berubah tetapi bulatan penanda dan kotak SL/TP tetap di posisi lama, dan baru pas setelah chart digeser atau candle diperbarui. Terulang di Chromium dengan sentuhan tiruan.
- **Akar masalah:** pustaka chart tidak memberi tahu saat skala harga berubah. `onScaleInput` di `chart.js` sudah mengikuti gerak jari, tetapi hanya menggambar ulang bila ada zona AI Perencana.
- **Perbaikan:** [`chart.js`](../../../bot/web/static/chart.js) menggambar ulang bila ada penanda, kotak SL/TP, atau zona. Mouse yang hanya lewat tanpa menekan tidak menggambar ulang.
- **Dampak ke trading:** tidak ada, hanya tampilan.
- **Verifikasi:** test di `tests/test_chart_js.py`, dan sentuhan tiruan di Chromium pada 393x852 dan 800x1280 dengan data contoh. Belum dicoba di perangkat asli.
- **Rollback:** `git revert d1adbf9`, lalu restart bot. Struktur database tidak berubah.
- **Pelajaran:** semua gambar di atas chart memakai jadwal gambar ulang yang sama; syaratnya harus mencakup semua jenis gambar.
