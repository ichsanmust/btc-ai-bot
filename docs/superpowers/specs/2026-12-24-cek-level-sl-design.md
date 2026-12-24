# Cek level dasar SL di Entry Agent

Status: Selesai (2026-12-24; tidak lolos replay: −0,348R per trade vs patokan +0,014R; kode hanya di branch `feat/cek-level-sl`, tidak di-merge)

## Maksud

AI sering menulis alasan SL yang tidak benar. Contoh live: trade #14 dan #15 (24 Des) menyebut "SL di bawah low sesi Asia", padahal SL ada di atas low Asia (46.883,6).

Di 4 run replay (entry-tighten dan trend-skip, 2 seed masing-masing):

- 62 dari 82 alasan entry yang menyebut low/high sesi salah (76%).
- 57 trade dengan klaim salah rata-rata −0,20R; 93 trade lainnya +0,13R. Arahnya sama di kedua versi, tetapi sampelnya kecil dan antar-seed saling terkait, jadi belum terbukti.

## Batas

- Bukan tujuan: menambah jumlah trade. Jam yang dilewati AI, bila dimasuki dengan SL 1× ATR dan TP 1,7×, rata-rata −0,11 sampai −0,13R di replay dan −0,95R di live 21–24 Des (19 jam).
- SL tidak dipindah oleh kode. SL di swing 6/12/24 jam sudah disimulasikan dan tidak lebih baik secara konsisten.
- `reverse` dari Position Manager dan prompt-nya tidak berubah, supaya replay hanya menguji satu perubahan.

## Desain

- Jawaban Entry Agent (ENTRY dan REENTRY) mendapat dua field: `sl_level` (nama level) dan `sl_level_price` (harga level).
- Nama yang boleh ada di `LEVEL_NAMES` (`bot/market/levels.py`): high/low hari ini dan kemarin, sesi, pembukaan minggu, angka bulat, EMA 1h/4h, dan `swing_1h`.
- Kode mengecek terhadap Market Context yang sama dengan yang dilihat AI:
  1. level disebut dan ada di data;
  2. harganya cocok, toleransi 0,05× ATR 1h;
  3. LONG: SL < level < entry. SHORT: entry < level < SL.
- Bila gagal: entry ditolak dengan `sl_level_invalid`, tercatat di Audit, Aktivitas, dan Telegram beserta angkanya. Aturan Risk Guard lain tidak berubah.

## Batas kemampuan

- Kode mengecek field, bukan kalimat `reason`. Prompt meminta `reason` menyebut level yang sama, tetapi teksnya tidak dijamin.
- Urutan level dicek terhadap `entry` yang ditulis AI. Order market bisa terisi sampai 0,1× ATR dari angka itu.
- Swing dari candle 4h dan 1d tidak punya nama level; yang tersedia hanya `swing_1h` (48 jam terakhir).
- Dari 41 entry trend-skip, 38 punya paling sedikit satu level sah di antara SL dan entry. Jadi AI bisa lolos dengan menyebut level lain tanpa mengubah SL, dan dampak ke R bisa kecil.
- Trade #15 punya level sah (london_low 47.785,6). Trade #14 (+1,70R) tidak punya, jadi dengan SL yang sama akan ditolak.

## Uji

- Replay 2 seed, 4 jendela yang sama, dibanding trend-skip (`20261221-090933-trend-skip-s1`, `20261221-090936-trend-skip-s2`).
- Lolos bila rata-rata R dua seed tidak lebih rendah dari +0,015R, max drawdown tidak lebih dari 3,8R, dan jumlah trade paling sedikit 10 per seed.
- Replay memakai kuota NanoGPT yang sama dengan bot live, jadi waktunya diputuskan pemilik. Patokan token: ±4 juta per seed.
- Rollback: `git revert` commit fitur, lalu restart bot. Tidak ada perubahan database atau setting.

## Hasil replay (2026-12-24)

Run `20261224-163122-cek-level-s1` dan `20261224-163126-cek-level-s2` (commit `ad85863`), dibanding trend-skip.

| | Patokan s1 | Cek level s1 | Patokan s2 | Cek level s2 |
|---|---|---|---|---|
| Trade | 20 | 8 | 21 | 13 |
| Total R | +2,06 | −2,56 | −1,48 | −4,75 |
| Rata-rata R | +0,103 | −0,320 | −0,070 | −0,365 |
| Max drawdown | 3,0R | 4,9R | 3,1R | 5,5R |
| Ditolak `sl_level_invalid` | — | 9 | — | 4 |

Gabungan: 21 trade, −0,348R per trade (patokan 41 trade, +0,014R). **Tidak lolos** ketiga syarat: rata-rata R, drawdown, dan minimal 10 trade per seed (seed 1 hanya 8). Token hampir sama (±4,0–4,1 juta per seed).

Drawdown di tabel dihitung dari urutan trade gabungan 4 jendela, cara yang sama untuk semua run.

Pelajaran:

- Klaim level yang salah tampak berhubungan dengan trade rugi, tetapi memaksa AI menyebut level yang benar tidak membuat entry-nya lebih baik. Hubungan di data lama bukan bukti sebab-akibat.
- Sampelnya kecil, jadi angka persisnya tidak pasti, tetapi arahnya sama di kedua seed.
- Jangan menyetel ulang prompt atau toleransi level di jendela yang sama.
