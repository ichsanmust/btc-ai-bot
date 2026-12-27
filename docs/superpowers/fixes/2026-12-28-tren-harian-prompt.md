# Entry Agent selalu menolak karena menilai tren harian berbeda dari kode

Status: Diperbaiki (2026-12-28; aktif di VPS sejak 28 Des 05:04 WIB; tanpa replay, keputusan pemilik)

- **Gejala:** 27 Des 11:00 sampai 28 Des 04:00 WIB, Claude Haiku 5.5 menjawab NO_TRADE 18 dari 18 kali (#211 sampai #228), semuanya dengan alasan tren 1d tidak searah. Di 18 jam itu filter tren di kode menilai 4h dan 1d naik dan hanya mengizinkan LONG. Angka yang dikutip AI benar semua. Pada 24 sampai 25 Des, Qwen juga menolak 10 dari 12 kali saat kode menilai naik tetapi candle harian terakhir tidak lebih tinggi dari hari sebelumnya, walau alasannya beragam.
- **Akar masalah:** definisi tren 1d berbeda. Kode ([`bot/market/trend.py`](../../../bot/market/trend.py)) membandingkan candle harian terakhir dengan 2 hari sebelumnya (26 Des dengan 24 Des: naik). Prompt hanya menulis "beberapa hari terakhir naik", sehingga AI membandingkan dengan hari sebelumnya (26 Des dengan 25 Des: turun).
- **Perbaikan:** syarat (2) di `ENTRY_SYSTEM` ([`bot/ai/prompts.py`](../../../bot/ai/prompts.py)) menyebut pembanding yang sama dengan kode, dan melarang memakai hari sebelumnya. AI tetap menilai tren sendiri dan tidak diberi tahu hasil filter kode.
- **Yang sengaja tidak dilakukan:** memberi tahu AI bahwa tren sudah dicek kode. Versi itu gagal replay pada 17 Des (−0,254 / −0,232R, DD 24R) karena AI menganggap arah yang diizinkan sebagai ajakan masuk. Detail: [plan filter tren](../plans/2026-12-17-filter-tren-kode.md).
- **Dampak ke trading:** AI kemungkinan lebih sering masuk, dan besarnya belum diketahui karena tidak diuji replay. Syarat tren kini hampir selalu terpenuhi saat AI dipanggil, sehingga penyaring yang tersisa adalah level yang jelas, "NO_TRADE adalah jawaban bawaan", Risk Guard, dan Daily Brake. Risikonya mirip versi 17 Des yang gagal. Berlaku juga untuk mode REENTRY.
- **Verifikasi:** test menjaga prompt memakai pembanding yang sama dengan kode, memakai candle 24 sampai 26 Des. Jawaban AI dengan prompt baru belum pernah dicoba.
- **Yang dipantau setelah aktif:** jumlah entry per hari (sasaran 1 sampai 2), entry pada harga pucuk atau tanpa level yang jelas, dan R setelah minimal 20 trade. Tanda untuk rollback: entry AI lebih dari 3 per hari beberapa hari berturut-turut, atau rugi beruntun 5 kali.
- **Rollback:** `git revert` commit perbaikan ini, lalu restart bot.
- **Pelajaran:** aturan yang dinilai kode dan AI sekaligus harus memakai definisi yang sama, dan riwayat replay dicek dulu sebelum mengusulkan perubahan prompt.
