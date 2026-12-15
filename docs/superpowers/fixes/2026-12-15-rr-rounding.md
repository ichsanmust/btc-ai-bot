# Bug: sinyal SHORT ditolak `rr_too_low` padahal R:R 1.5

Status: Aktif di lokal sejak 2026-12-15 06:49 WIB (VPS down, belum di-deploy)
Ditemukan: 2026-12-15, dari halaman Audit (Keputusan tanpa trade)
Diperbaiki: 2026-12-15, commit `d011732`
Tingkat: sulit (Risk Guard, uang)

## Gejala
Dua sinyal SHORT dari Entry Agent ditolak Risk Guard dengan alasan `rr_too_low`, padahal alasan AI menyebut R:R 1.5 sesuai aturan minimum.

| Waktu (WIB) | Entry | SL | TP | R:R terhitung |
|---|---|---|---|---|
| 15 Des 02:00 | 46719.0 | 47110.0 | 46133.0 | 1.4987 |
| 15 Des 03:00 | 46795.1 | 47184.26 | 46211.36 | 1.4999999999999813 |

Kedua TP kemudian tersentuh (BTC turun ke sekitar 45.6k), jadi dua trade yang seharusnya menang terlewat.

## Akar masalah
Aturan di `bot/risk_guard.py`: sinyal ditolak bila `jarak TP / jarak SL < min_rr` (min_rr = 1.5). Empat hal menumpuk:
1. AI memasang TP pas di batas 1.5, tanpa sisa. Prompt (`bot/ai/prompts.py`) hanya bilang "minimal sesuai batas".
2. Pembulatan float: 583.74 / 389.16 dihitung `1.4999999…`, sedikit di bawah 1.5.
3. AI membulatkan TP (46133.0), sehingga R:R jadi 1.4987.
4. Entry dalam 0.1×ATR dieksekusi market di harga live, bukan di entry AI. Untuk SHORT, harga live sedikit di bawah entry AI langsung menurunkan R:R. Agar lolos, harga live harus ≥ 46795.1 dan ≥ 46719.2, artinya tidak boleh turun sama sekali.

## Perbaikan
- `bot/risk_guard.py`: `RR_TOLERANCE = 0.01`, sinyal ditolak bila R:R `< min_rr - 0.01` (batas tolak efektif 1.49).
- `bot/ai/prompts.py`: AI diminta mengincar R:R minimal `min_rr + 0.1`, karena order market memakai harga live.
- `tests/test_risk_guard.py`: dua sinyal asli di atas harus lolos; sinyal R:R sekitar 1.46 harus tetap ditolak. Sebelum perbaikan, kedua test sinyal asli gagal.

## Dampak ke trading
- Sinyal dengan R:R di antara 1.49 dan 1.5 sekarang diterima.
- TP dari AI akan sedikit lebih jauh (R:R sekitar 1.6), jadi target sedikit lebih jarang tersentuh tapi tiap kemenangan lebih besar.

## Verifikasi
- `.venv/bin/pytest`: 281 test lolos.
- Setelah aktif: di Audit, `rr_too_low` seharusnya hanya muncul untuk R:R yang jelas di bawah 1.49.

## Rollback
`git revert d011732`, lalu restart bot.

## Pelajaran
- Batas angka di Risk Guard perlu toleransi kecil, karena LLM menulis angka bulat dan float tidak presisi.
- Prompt sebaiknya meminta buffer di atas batas keras, bukan pas di batas.
