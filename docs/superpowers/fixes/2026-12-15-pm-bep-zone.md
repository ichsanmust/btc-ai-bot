# Bug: Position Manager berulang kali ditolak `bep_zone` saat `TIGHTEN_SL`

Status: Aktif di lokal sejak 2026-12-16 14:31 WIB (VPS sejak 2026-12-26)
Ditemukan: 2026-12-15, dari halaman Audit pada posisi LONG `#3`
Diperbaiki: 2026-12-15, commit `824847e`
Tingkat: sedang (prompt & konteks Position Manager; Risk Guard tidak diubah)

## Gejala
Pada posisi LONG `#3` (`entry = 45,311.6`, `SL awal = 44,682.0`, `1R = 629.6`), saat harga sudah naik ke `45,816.6` (+0.80R) dan `45,663.5` (+0.56R), Position Manager dua kali berturut-turut memilih `TIGHTEN_SL` pada cek rutin `HOUR_CLOSE` namun ditolak Risk Guard (`bep_zone`):

| Waktu (WIB) | Harga saat itu | Usulan `new_stop_loss` | R usulan | Batas lolos (`> +0.25R`) |
|---|---|---|---|---|
| 15 Des 20:00 | 45,816.6 | 45,281.0 | −0.05R | > 45,469.0 |
| 15 Des 21:00 | 45,663.5 | 45,237.9 | −0.12R | > 45,469.0 |

Di field `reason`, LLM menulis *"mengunci profit sebagian di atas entry"*, padahal angka yang ditulis masih di bawah harga entry.

## Akar masalah
`bot/ai/prompts.py` hanya menyebut aturan teks *"SL yang mengunci <= +0.25R ditolak"*, tanpa memberikan angka harga pasti batas `+0.25R` dan batas `0.3× ATR` dari harga live di payload `position`. LLM mencoba menghitung sendiri lalu meleset ke area di bawah entry.

## Perbaikan
- `bot/engine/ai_runner.py`: menambah `_routine_tighten_range(t, price)` dan mengirim field `routine_tighten_sl_range` (`[min, max]` atau `null`) di `_position()`, dengan buffer aman `+0.26R` dan `0.31× ATR` agar angka di dalam rentang tersebut dijamin lolos `check_tighten_sl`.
- `bot/ai/prompts.py`: memperjelas `MANAGE_SYSTEM` agar pada pemicu rutin `HOUR_CLOSE`, `new_stop_loss` wajib berada di dalam `routine_tighten_sl_range`, dan bila `null` AI tidak memilih `TIGHTEN_SL`.
- `bot/risk_guard.py`: **tidak diubah** — pagar keras `bep_zone` tetap aktif penuh.
- `tests/test_ai_runner.py`: menambah `test_position_carries_routine_tighten_sl_range` untuk LONG dan SHORT.

## Dampak ke trading
- Position Manager tidak lagi salah hitung dan membuang keputusan `TIGHTEN_SL` yang ditolak `bep_zone` saat posisi sebenarnya sudah cukup profit.
- Jika belum ada ruang valid untuk memperketat SL secara rutin (`null`), AI langsung memilih `HOLD` atau aksi lain.

## Verifikasi
- `.venv/bin/pytest -q`: seluruh test lulus termasuk `test_position_carries_routine_tighten_sl_range`.

## Verifikasi di bot lokal
- 16 Des 16:00, trade `#5` SHORT: `TIGHTEN_SL` ke 44,394.8 diterima (di dalam `routine_tighten_sl_range`), trade lalu kena TP +1.66R.
- 16 Des 19:00, trade `#7`: rentang `null`, Position Manager memilih `HOLD` sesuai prompt.
- Sejak aktif tidak ada lagi penolakan `bep_zone`.

## Rollback
`git revert 824847e`, lalu restart bot.

## Pelajaran
- Sama seperti `risk_rules` untuk Entry Agent, batas harga presisi untuk Position Manager sebaiknya dihitung oleh Python dan diberikan langsung di konteks JSON, jangan menyerahkan aritmetika batas ke LLM.
