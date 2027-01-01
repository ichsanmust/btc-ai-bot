# AI mengira SL yang berakhir untung sebagai rugi

Status: Aktif di VPS sejak 2027-01-02 05:06 WIB (`778b910`)

## Gejala

- Trade #42 (AI Perencana, SHORT dari 49.430,1) ditutup 1 Jan 2027 22:00 WIB lewat SL yang sudah digeser, hasilnya +1,47R.
- Pukul 03:00 WIB AI Perencana menghapus skenario SHORT dengan alasan "Trade SHORT terakhir rugi di sekitar 49430.1 dengan SL".

## Akar masalah

Data trade terakhir untuk AI berisi `r` dan `exit_reason`. SL yang sudah digeser ke wilayah untung tetap ditulis `SL`, sama dengan SL yang rugi. Dugaan: AI membaca kata `SL` sebagai rugi dan melewatkan `r` yang positif.

## Perbaikan

- `bot/engine/ai_runner.py` `exit_text`: SL dengan hasil bersih di atas 0R ditulis `SL untung`. Hasil 0R atau rugi tetap `SL`.
- Dipakai di `last_trades` (Entry Agent dan Position Manager kedua akun) dan `recent_by_side` (rencana AI Perencana, `bot/engine/planner.py`).
- `bot/rules.py`: penjelasan di menu Proses.

## Dampak ke trading

- Hanya teks yang dibaca AI. Instruksi prompt, Risk Guard, Daily Brake, database, dan tampilan web tidak berubah.
- Keputusan AI bisa sedikit berbeda setelah SL untung, juga di akun AI. Belum diuji replay.
- Pada kejadian ini tidak ada trade yang hilang: harga tidak masuk ke zona skenario yang dihapus.

## Verifikasi

- Dua test gagal sebelum perbaikan dan lolos sesudahnya.
- Semua test: 1.401 lolos.

## Rollback

`git revert 778b910`, lalu restart bot.

## Pelajaran

Kode internal yang ambigu sebaiknya diterjemahkan sebelum dikirim ke AI, walau angkanya ada di sebelahnya.
