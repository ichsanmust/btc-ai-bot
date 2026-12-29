# Rapor keputusan AI Perencana

Status: Selesai (2026-12-29, `6c80004..5f2bd54`, di VPS sejak 29 Des 19:30 WIB)

## 1. Tujuan

Rapor di halaman Performa menjawab "layak diteruskan atau tidak". Rapor keputusan menjawab "kenapa, dan apa yang perlu diperbaiki": apakah skenario yang dipilih AI lebih baik dari yang dibuang, apakah rally dan crash tertangkap, dan apakah AI lebih baik dari aturan tanpa AI.

Tidak mengubah trading, prompt, atau biaya AI. Kalau hitungannya gagal, trading tetap jalan.

## 2. Pilihan cara

| Cara | Hasil |
|---|---|
| **Dihitung bot tiap jam dan disimpan (dipilih)** | halaman cepat, hasil tidak hilang saat candle lama dihapus MEXC |
| Dihitung saat halaman dibuka | lambat, dan candle 1 menit MEXC hanya ada sekitar 30 hari |
| Script di laptop | harus membaca VPS setiap kali |

## 3. Cara ukur

Tiga kelompok diukur dengan cara yang sama: SL dan TP awal, tanpa Position Manager, batas lama posisi dari Setting, funding dihitung, fee API MEXC (maker 0,06%, taker 0,08%) dan slippage dari Setting. SL dihitung lebih dulu bila SL dan TP tersentuh di menit yang sama.

1. **Skenario yang masuk:** mulai dari harga dan waktu isi trade aslinya.
2. **Ditolak atau batal:** ditolak saat konfirmasi berarti masuk di harga tutup candle itu. Selain itu dipantau dengan aturan yang sama sampai 4 jam sejak ditulis atau terakhir diteruskan AI. Yang harga batalnya tertembus atau tidak pernah terkonfirmasi dicatat "tidak jadi", bukan rugi. Risk Guard dan batas harian tidak diperiksa lagi, karena yang dinilai adalah skenarionya.
3. **Pembanding tanpa AI:** tiap jam saat tidak punya posisi dan tidak ada skenario yang menunggu konfirmasi, kode menulis LONG di support terdekat dan SHORT di resistance terdekat. Level diambil dari swing 1 jam (2 candle kiri dan kanan) dalam 48 jam dan high/low kemarin. Zona ±0,25× ATR dari level, konfirmasi 0,5×, batal 0,5×, SL 0,75× ATR di sisi lain level, TP dengan rumus target R:R yang diberikan ke AI. Aturan konfirmasi, umur skenario 2 jam, dan Risk Guard sama. Batas entry harian tidak dipakai.

Skenario yang dibuang sering ditulis ulang tiap jam untuk gerak harga yang sama. Karena itu kelompok 2 dihitung seperti satu akun: skenario yang masuk saat posisi sebelumnya di kelompok itu belum selesai tidak ikut dihitung.

Yang tidak dihitung di kelompok 2:
- jarak SL saat masuk di bawah 0,5× ATR 1 jam, karena R-nya jadi tidak wajar (dicatat "tidak jadi")
- skenario searah yang waktunya bertumpuk dengan trade yang masuk, karena itu gerak yang sama yang ditulis ulang AI

Selama AI Perencana dimatikan, atau bot tidak menghitung 3 jam atau lebih, pembanding tidak membuat rencana dan rally/crash tidak dinilai. Yang terjadi sebelumnya tetap diselesaikan.

Candle yang bolong ditunggu sampai 6 jam sebelum dianggap memang tidak ada, supaya hasil tidak hilang karena MEXC terlambat.

## 4. Rally dan crash

Diperiksa di setiap candle 15 menit tutup:
- **Cepat:** lebih dari 3× ATR dalam 1 jam dan menembus rentang 24 jam (sama dengan notifikasi lonjakan), jeda 4 jam per arah.
- **Panjang:** minimal 4% dari titik terendah atau tertinggi dalam 24 jam, dan harga tutupnya masih yang terjauh sejak titik itu, jeda 24 jam per arah.

Kedua jenis punya jeda sendiri. Gerak cepat yang berlanjut menjadi gerak panjang ditampilkan sebagai satu gerak.

Dinilai 4 jam setelah terdeteksi:

| Hasil | Arti |
|---|---|
| Tertangkap | ada posisi searah saat gerak terdeteksi, atau dibuka sejak gerak mulai sampai 4 jam sesudahnya |
| Salah arah | yang ada hanya posisi berlawanan |
| Ditolak | skenario searah ditolak Risk Guard, atau batas harian maupun batas total sedang aktif sehingga AI tidak ditanya, beserta alasannya |
| Terlewat | selain itu, beserta sebabnya: tidak ada skenario, hanya skenario berlawanan, zona tidak tersentuh, atau tidak terkonfirmasi |

## 5. Penyimpanan

Migrasi `0007`: tabel `report_trades` (satu baris per skenario selesai dan per trade pembanding) dan `report_moves`. Posisi hitungan terakhir ada di `bot_state` kunci `decision_report`. Pekerjaan baru "Rapor keputusan" di `JOBS`, tiap jam, 150 detik setelah jam berganti. Hitungan berat berjalan di thread terpisah dan paling banyak 6 hari candle sekali jalan.

## 6. Tampilan

Bagian "Rapor keputusan" di bawah rincian akun, hanya saat AI Perencana dipilih: satu kalimat kesimpulan, tabel tiga kelompok (jumlah, menang, rata-rata R), dan daftar rally/crash terbaru. Di bawah 20 hasil untuk skenario yang masuk atau pembanding, kesimpulannya "data belum cukup".

## 7. Batas

- Hasilnya simulasi dari candle 1 menit, jadi petunjuk, bukan bukti.
- Pembanding hanya satu aturan sederhana. Kalah darinya berarti AI belum memberi nilai tambah; menang darinya belum berarti untung.
- Batas harian saat gerak lama dihitung ulang dengan Setting yang berlaku sekarang.
- Angka 4 jam, 4%, dan 20 hasil adalah pilihan awal, bukan hasil uji.

## 8. Urutan kerja

1. Hitungan murni dan test (sulit, opus).
2. Tabel, pekerjaan per jam, ringkasan API (sulit, opus).
3. Tampilan (sedang).
4. Uji dengan candle MEXC asli, review terpisah, dokumen.
