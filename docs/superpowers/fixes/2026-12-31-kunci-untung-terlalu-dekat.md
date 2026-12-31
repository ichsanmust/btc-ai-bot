# Kunci untung ditolak karena SL sedikit terlalu dekat

Status: Selesai di branch `fix/kunci-untung-terlalu-dekat` (`3b628f5`, `970877d`), belum aktif

## Gejala

- Trade #31 (AI Perencana, LONG dari 48.686,6, SL 48.380), 30 Des 2026 22:00 WIB: untung +1,36R saat AI dipanggil. AI meminta SL ke 48.974,4, yang mengunci +0,94R sebelum biaya.
- Risk Guard menolak dengan `too_close_to_price`: jaraknya 114,7 dari harga, minimal 123,68 (0,3× ATR 1 jam). Kurang 9 USDT.
- Harga lalu turun ke 48.597 dan trade kena SL awal pukul 00:51, −1,15R.

## Akar masalah

AI menghitung jarak dari harga saat dipanggil (49.102 sampai 49.115). Jawabannya datang 12 detik kemudian saat harga 49.089, dan Risk Guard memeriksa terhadap harga itu. Jarak yang tadinya cukup menjadi kurang sedikit, lalu seluruh permintaan dibuang.

## Perbaikan

- `bot/risk_guard.py` `fit_tighten_sl`: SL yang hanya terlalu dekat digeser ke jarak minimal (dibulatkan 0,1 menjauhi harga), lalu diperiksa ulang dengan semua aturan yang sama. Bila di sana SL melonggar, tidak mengunci untung atau belum cukup, atau untung belum cukup, permintaan tetap ditolak dengan alasan aslinya.
- `bot/engine/ai_runner.py`: memakai SL hasil geseran. Berlaku untuk akun AI dan AI Perencana.
- `bot/broker.py`, `bot/notifier.py`, `audit.js`: SL yang diminta AI ikut tercatat, dan tampil di Telegram dan Audit.
- `bot/rules.py`: penjelasan aturan di menu Proses.

## Dampak ke trading

- SL hasil geseran tidak pernah lebih longgar dari SL sekarang dan tidak pernah lebih dekat ke harga daripada permintaan AI. Batas 0,3× ATR tidak berubah.
- Lebih banyak untung terkunci. Risikonya, sebagian posisi keluar lebih cepat saat harga hanya pullback sebentar.
- Saat posisi sedang rugi (hanya mungkin di pemicu darurat), SL yang terlalu dekat tetap ditolak seperti sebelumnya.
- SL yang sudah dilewati harga selama AI menjawab (`wrong_side`) tetap ditolak.
- Prompt, entry, dan data lama tidak berubah. Belum diuji replay; hasil replay baru tidak sebanding langsung dengan yang lama bila ada kunci untung yang dulu ditolak.

## Verifikasi

- Test dengan angka asli #31: gagal sebelum perbaikan, sesudahnya SL menjadi 48.965,4 (mengunci +0,91R sebelum biaya).
- Semua test: 1.276 lolos. Test acak 3.000 kasus: setiap SL hasil geseran lolos aturan yang sama dan tidak lebih dekat dari permintaan.

## Rollback

`git revert 970877d 3b628f5`, lalu restart bot.

## Pelajaran

Angka dari AI selalu beberapa detik lebih tua dari harga. Batas yang dihitung ulang terhadap harga terbaru perlu cara menyesuaikan, bukan hanya menolak.
