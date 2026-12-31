# AI Perencana: langsung ikut lonjakan harga dengan trailing stop

Status: Selesai 2026-12-31 (`2ee2523`), di VPS sejak 31 Des 09:49 WIB; balik arah (`ee410b6`) selesai di branch, belum aktif

Pemilik ingin AI Perencana lincah menangkap rally dan crash, dan memilih mencobanya langsung di akun paper tanpa uji resmi.

## Aturan

- **Sinyal:** lonjakan dari `bot/engine/spike.py` (> 3× ATR dalam 1 jam dan menembus rentang 24 jam) pada candle 15 menit yang baru tutup. Satu sinyal per arah tiap 4 jam. Sinyal yang datang saat akun punya posisi searah dilewati, tidak dikejar belakangan. Begitu juga bila pemeriksaannya terlambat lebih dari 3 menit, misalnya setelah restart.
- **Masuk:** kode langsung masuk market searah lonjakan di akun AIP, tanpa bertanya ke AI. Skenario yang masih menunggu diganti.
- **Balik arah** (ditambah 2026-12-31, `ee410b6`, belum aktif): posisi yang melawan lonjakan ditutup dulu, lalu bot langsung masuk searah lonjakan. Hanya bila entry baru diizinkan; kalau tidak, posisi lama tetap dikelola. Bila kerugian penutupan itu sendiri mencapai batas harian, posisi tetap tertutup tanpa entry baru. Risikonya, lonjakan palsu merugikan dua kali. Belum diukur di data lama.
- **SL awal:** 2× ATR 1 jam dari harga masuk, dengan ATR sebelum lonjakan.
- **Keluar:** tanpa TP. SL mengikuti harga terbaik dengan jarak 2× risiko awal (sama dengan 4× ATR), digeser tiap 5 menit dan tidak pernah dilonggarkan. Paling lama 72 jam.
- **AI tidak mengelola trade ini:** tidak ada cek 15 menit, cek darurat, atau trailing 1,5× ATR yang biasa.
- **Pengaman yang tetap berlaku:** risiko per trade, batas entry, rugi berturut dan rugi harian dari Setting, berhenti total −10R, batas leverage, satu posisi dalam satu waktu. Mematikan AI Perencana juga mematikan entry ini.
- **Pencatatan:** kategori trade `SPIKE`, hasilnya ditampilkan terpisah. Rapor dan pengingat 30 trade menilai skenario AI saja; batas −10R menghitung keduanya.

Akun AI, T1, dan T1-LONG tidak berubah. Tidak ada perubahan struktur database: kolom `tp_initial` wajib terisi, jadi diisi harga masuk dan tidak ditampilkan untuk kategori ini.

## Dasar dan risikonya

Pengukuran cepat di [spec larangan §6](2026-12-31-larangan-lawan-lonjakan-design.md): +0,06 sampai +0,22R per trade di empat potongan, tetapi bergantung pada sedikit trade besar, dan varian ini yang terbaik dari 7 percobaan. Hanya sekitar 35% trade untung. Lonjakan terjadi sekitar 100 kali per tahun, jadi hasilnya lama terlihat. Selama posisinya terbuka, AI Perencana tidak menulis rencana.

## Cara menilai

Setelah 20 trade `SPIKE` tertutup: dilanjutkan bila rata-rata R dengan fee API MEXC di atas 0.
