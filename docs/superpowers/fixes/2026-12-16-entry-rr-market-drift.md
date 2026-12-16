# Bug: Entry MARKET tetap ditolak `rr_too_low` saat harga bergeser ke arah TP di dalam band market

Status: Diperbaiki di branch `fix/entry-rr-market-drift` (belum di `main`, belum aktif di bot)
Diperbaiki: 2026-12-16, commit `9705219`
Ditemukan: 2026-12-16, saat meninjau perbaikan 15–16 Des (`824847e`, `787278f`)
Tingkat: sulit (Risk Guard, logika uang)

## Gejala
Fix `787278f` (TP diarahkan ke `target_rr_min = 1.7`) sudah aktif di bot lokal sejak 16 Des 14:31 WIB, tetapi sinyal masih ditolak:

| Keputusan | Waktu (WIB) | Entry AI | SL | TP | R:R dari angka AI | ATR 1h | Band market |
|---|---|---|---|---|---|---|---|
| `#46` | 16 Des 22:00 | 43,439.6 | 43,950.25 | 42,571.5 | 1.700 | 510.65 | 51.07 |

AI sudah memakai 1.7R, tetapi Risk Guard menolak `rr_too_low`.

## Akar masalah
`check_entry` menganggap entry yang ≤ 0.1× ATR dari harga live sebagai MARKET dan **menggeser entry ke harga live**, sementara SL dan TP tetap angka absolut dari AI. Bila harga bergeser ke arah TP selama AI menjawab (~8–12 detik), jarak SL membesar dan jarak TP mengecil sekaligus.

Untuk `#46`, R:R di harga live < 1.49 bila harga < 43,396.5, yaitu turun ≥ 43.1 USDT. Band market 51.07, jadi:

| Pergeseran ke arah TP | Hasil |
|---|---|
| < 43.1 USDT | MARKET, diterima |
| 43.1 – 51.07 USDT | MARKET, **ditolak `rr_too_low`** |
| > 51.07 USDT | LIMIT di entry AI (R:R 1.70), diterima |

Perilakunya tidak konsisten: geser sedikit ditolak, geser lebih jauh diterima.

Buffer di prompt tidak bisa menutup ini. Dengan TP di `k×R`, pergeseran maksimum yang tahan adalah `(k − 1.49)/2.49 × R`; untuk `k = 1.7` itu `0.084 × jarak SL`. Selama jarak SL ≤ ~1.2× ATR, angka itu lebih kecil dari band market `0.1× ATR`. Jadi `787278f` hanya memperkecil peluang, bukan memperbaiki.

## Perbaikan
- `bot/risk_guard.py`: aturan per level dipindah ke `_check_levels(..., market)`. Bila order MARKET gagal **hanya** karena `rr_too_low`, Risk Guard mengecek ulang setup yang sama sebagai LIMIT di entry AI. Semua aturan dijalankan lagi: sisi pullback (`limit_wrong_side`), jarak SL 0.5–3× ATR, min R:R, dan leverage. Bila lolos, order masuk LIMIT; bila tidak, tetap ditolak `rr_too_low`.
- Batas keras tidak berubah: R:R dihitung dari harga entry order yang sebenarnya, tetap ≥ `min_rr − 0.01`.
- `tests/test_risk_guard.py`: 3 test baru (reproduksi `#46` SHORT + kasus LONG, MARKET tetap MARKET bila R:R live cukup, tidak ada fallback bila R:R AI sendiri di bawah batas).

## Dampak ke trading
- Sinyal yang dulu ditolak di zona 0.084R–0.1 ATR kini jadi order LIMIT di entry AI, sama seperti yang sudah terjadi bila geser > 0.1 ATR. Order LIMIT kedaluwarsa setelah 4 jam bila tidak tersentuh (contoh: trade `#4`).
- Harga sudah lewat entry ke arah TP saat order dipasang, jadi order hanya terisi bila harga kembali (pullback). Tidak ada entry di R:R yang lebih buruk dari batas.
- T1 Baseline tidak terpengaruh (tidak memakai `check_entry`).
- `target_rr_min` (1.7) dari `787278f` tetap ada. Setelah fix ini aktif, bisa dipertimbangkan diturunkan agar TP tidak terlalu jauh; itu keputusan terpisah.

## Verifikasi
- `.venv/bin/pytest -q`: 294 test lulus; test `#46` gagal sebelum perbaikan (`rr_too_low`) dan lulus sesudahnya.
- Di bot: pantau `rr_too_low` pada entry MARKET di Audit setelah restart; harusnya hanya muncul bila R:R di angka AI sendiri < 1.49.

## Rollback
`git revert 9705219`, lalu restart bot.

## Pelajaran
- Memperbaiki prompt tidak cukup bila aturan kode sendiri tidak konsisten. Cek batas aturan (band 0.1 ATR) terhadap toleransi yang dijanjikan (0.084R) dengan angka.
