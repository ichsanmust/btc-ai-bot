# Bug: Entry Agent memilih NO_TRADE "Daily Brake aktif" padahal batas belum tercapai

Status: Diperbaiki (branch `fix/ai-brake-limits-in-status`, belum di `main`, belum aktif di bot)
Diperbaiki: 2026-12-17, commit `ee6d9a7`, lanjutan `63b03b0`
Ditemukan: 2026-12-17, dari Aktivitas Dashboard (laporan pemilik repo)
Tingkat: sulit (prompt AI)

## Gejala
Tiga keputusan Entry Agent pada 17 Des menolak entry dengan alasan Daily Brake:

| Keputusan | Waktu (WIB) | Kutipan alasan |
|---|---|---|
| `#54` | 17 Des 04:00 | Daily Brake aktif karena sudah mencapai 2 kerugian berturut-turut |
| `#55` | 17 Des 05:00 | Daily Brake aktif karena sudah mencapai 2 kerugian berturut-turut |
| `#56` | 17 Des 06:00 | Daily Brake aktif ... (losing_streak: 2) |

Fakta saat itu:
- `max_losing_streak` tidak diubah di tabel `settings`, jadi berlaku default **3**.
- Rugi beruntun hari WIB itu **2** (trade #8 −0.73R dan #9 −0.94R). Trade #7 ditutup hari sebelumnya.
- Kode Daily Brake tidak memblokir. Entry Agent hanya ditanya setelah `brakes_block` lolos, dan `brakes_notified` hari itu hanya berisi `sl_cooldown`.

## Akar masalah
`AIRunner._status()` mengirim `losing_streak` dan `entries_today` ke AI tanpa batasnya. Prompt (`_RULES`) hanya menyebut "Daily Brake memblokir entry bila … rugi berturut-turut … tercapai". AI tidak tahu batasnya 3, lalu menebak 2 sudah mencapai batas dan menolak entry sendiri.

## Perbaikan
- `bot/engine/ai_runner.py`: `_status(now, category)` menambahkan `daily_brake`: `active`, `max_entries_per_day`, `max_losing_streak`, `max_daily_loss_pct`, dan `reason` bila aktif. `active` dihitung dengan `brakes_block` untuk kategori entry yang mungkin dibuka (FIRST/REENTRY untuk Entry Agent, FLIP untuk reverse Position Manager). Untuk Entry Agent nilainya selalu false karena brake sudah dicek sebelum AI ditanya.
- `bot/ai/prompts.py`: ditambah kalimat bahwa Daily Brake sudah dicek kode, `daily_brake.active` false berarti jangan NO_TRADE karena Daily Brake, dan streak/entry di bawah batas bukan alasan menolak.
- Logika Daily Brake dan Risk Guard tidak berubah.
- Test: `test_hour_close_opens_first_entry` (isi `daily_brake`), `test_brakes_block_after_three_losses` (`active` true + `reason` untuk FLIP), `test_daily_brake_is_code_checked_not_judged_by_ai` (prompt).

### Lanjutan dari audit semua setting (`63b03b0`)
Audit ke-12 setting menemukan semua ditegakkan kode sesuai spec. Ada dua celah kecil di sekitar fix ini:
- `bot/ai/prompts.py` (Position Manager): `daily_brake.active` dihitung sebelum CLOSE_NOW. Bila penutupan itu rugi, `losing_streak` atau rugi harian bisa mencapai batas dan reverse ditolak. Prompt kini menjelaskan hal ini. Test: `test_manage_prompt_explains_reverse_checked_by_daily_brake_after_close`.
- `bot/engine/ai_runner.py` `_risk_rules` mengambil `SL_MIN_ATR`, `SL_MAX_ATR`, `MARKET_BAND_ATR` (baru), dan `TIGHTEN_MIN_ATR` dari `bot/risk_guard.py`, tidak lagi menulis ulang 0.5/3/0.1/0.3. Angka yang dikirim ke AI tidak bisa lagi berbeda dari aturan Risk Guard. Tanpa perubahan perilaku.
- Trade periode lama di hari yang sama yang tetap dihitung Daily Brake setelah "Mulai periode baru" diselesaikan oleh fitur [Reset Daily Brake](../plans/2026-12-17-daily-brake-reset.md) (`1bc30b9`).

## Dampak ke trading
- Entry Agent tidak lagi melewatkan entry yang diizinkan karena salah mengira brake aktif. Batas tetap ditegakkan kode.
- Keputusan #54–#56 juga menyebut alasan pasar (sideways, dekat EMA), jadi belum pasti ada setup bagus yang hilang. Perbaikan ini menghapus satu alasan yang salah.
- Position Manager kini tahu apakah reverse akan ditolak Daily Brake.

## Verifikasi
- `.venv/bin/pytest -q`: 332 test lulus; dua test baru/diperbarui gagal sebelum perbaikan. Setelah `63b03b0`: 333 test lulus.
- Di bot: setelah restart, alasan NO_TRADE yang menyebut "Daily Brake" tidak boleh muncul lagi selama `losing_streak`/`entries_today` di bawah batas.

## Rollback
`git revert 63b03b0 ee6d9a7`, lalu restart bot.

## Pelajaran
- Kalau AI diberi angka yang dibandingkan dengan batas, kirim batasnya juga. Kalau tidak, AI akan menebak batasnya.
- Untuk aturan yang sudah ditegakkan kode, beri tahu AI hasil pengecekannya (`active`), bukan cuma aturannya.
