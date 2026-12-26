# Bug: Entry Agent berulang kali ditolak `rr_too_low` karena menghitung TP pas di `1.5×`

Status: Aktif di lokal sejak 2026-12-16 14:31 WIB (VPS sejak 2026-12-26); belum cukup, lihat [entry-rr-market-drift](2026-12-16-entry-rr-market-drift.md)
Ditemukan: 2026-12-16, dari halaman Audit (Keputusan tanpa trade)
Diperbaiki: 2026-12-16, commit `787278f`
Tingkat: sedang (prompt & konteks `risk_rules`; Risk Guard tidak diubah)

## Gejala
Dua sinyal SHORT dari Entry Agent ditolak Risk Guard (`rr_too_low`) padahal AI menulis di `reason` bahwa R:R mencapai `1.6`:

| Waktu (WIB) | Entry | SL | TP | R:R dari angka AI |
|---|---|---|---|---|
| 16 Des 05:00 | 45,230.9 | 45,786.64 | 44,397.29 | 1.5000 persis (`833.61 / 555.74`) |
| 16 Des 14:00 | 44,386.1 | 44,879.6 | 43,645.85 | 1.5000 persis (`740.25 / 493.5`) |

Karena order masuk `MARKET` (`≤ 0.1× ATR`), pergeseran harga live sekecil 3–5 USDT selama AI menjawab langsung menjatuhkan R:R efektif di bawah batas tolak `1.49`.

## Akar masalah
`risk_rules` hanya mengirim `"min_rr": 1.5`, sedangkan prompt meminta *"targetkan `min_rr + 0.1`"*. LLM terpaku pada angka eksplisit `1.5` di JSON dan menghitung `TP = entry ± 1.5 × jarak_SL`, meski di teks `reason` menuliskan `"1.6"`.

## Perbaikan
- `bot/engine/ai_runner.py`: menambah field eksplisit `"target_rr_min": round(settings.min_rr + 0.2, 2)` (mis. `1.7` saat `min_rr = 1.5`) di `_risk_rules()`.
- `bot/ai/prompts.py`: mengarahkan Entry Agent agar menghitung jarak TP menggunakan `target_rr_min` (bukan `min_rr`) supaya pergeseran harga market tidak menjatuhkan R:R live di bawah batas.
- `bot/risk_guard.py`: **tidak diubah** — batas keras `min_rr` tetap utuh.
- `tests/test_ai_runner.py`: memperbarui `test_status_carries_live_risk_rules` untuk memastikan `target_rr_min` ikut terkirim.

## Dampak ke trading
- Sinyal MARKET yang valid tidak lagi terbuang karena slippage 3–30 USDT saat AI berpikir.
- TP awal dari AI sedikit lebih jauh (~`1.7R`), batas keras Risk Guard tetap `1.5`.

## Verifikasi
- `.venv/bin/pytest -q`: seluruh 291 test lulus.

## Verifikasi di bot lokal
- AI kini menulis TP di 1.7R (keputusan `#41`, `#46`).
- `#46` (16 Des 22:00) tetap ditolak `rr_too_low`: buffer 0.2R hanya menahan geser harga ≤ 0.084× jarak SL, lebih kecil dari band market 0.1× ATR. Akar masalahnya ada di Risk Guard, dicatat di [entry-rr-market-drift](2026-12-16-entry-rr-market-drift.md).

## Rollback
`git revert 787278f`, lalu restart bot.

## Pelajaran
- Jangan minta LLM melakukan penjumlahan seperti `min_rr + 0.1` di kepala — selalu berikan angka target eksplisit (`target_rr_min`) langsung di JSON konteks.
