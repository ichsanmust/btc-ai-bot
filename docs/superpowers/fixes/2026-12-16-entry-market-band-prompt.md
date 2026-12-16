# Bug: Entry Agent memilih NO_TRADE karena salah membaca `market_band` sebagai larangan

Status: Diperbaiki di branch `fix/entry-market-band-prompt` (belum di `main`, belum aktif di bot)
Diperbaiki: 2026-12-16, commit `cff1f7f`
Ditemukan: 2026-12-16, saat meninjau semua keputusan AI di database lokal
Tingkat: sulit (prompt AI)

## Gejala
4 dari 22 keputusan NO_TRADE Entry Agent (15–16 Des) memakai aturan yang tidak ada:

| Keputusan | Waktu (WIB) | Kutipan alasan |
|---|---|---|
| `#7` | 15 Des 08:00 | harga di dalam market band (±50.81 dari 45696.7), tidak memenuhi syarat entry limit yang membutuhkan jarak minimal |
| `#8` | 15 Des 09:00 | di dalam market band (50.27 USDT) dari level support hari ini (45456.4) |
| `#26` | 15 Des 23:00 | di dalam market band (62.07 USDT) dari level round number 45000 |
| `#35` | 16 Des 12:00 | di dalam market band (49.85 USDT) dari EMA20 1h, tidak memenuhi syarat entry limit atau market |

Aturan sebenarnya di `check_entry`: entry dalam 0.1× ATR dari **harga sekarang** dieksekusi MARKET. Tidak ada larangan entry di dekat harga, dan band tidak diukur dari support, EMA, atau angka bulat.

## Akar masalah
Di `bot/ai/prompts.py` (`_RULES`), kalimat jenis order dan angka `market_band` ditulis di dalam blok *"Aturan kode yang tidak bisa dilewati (jawaban yang melanggar akan dibuang)"*, sejajar dengan batas keras (jarak SL, min R:R). LLM membacanya sebagai syarat tambahan dan menerapkannya ke level harga lain.

## Perbaikan
- `bot/ai/prompts.py`: `market_band` dikeluarkan dari daftar angka aturan keras. Ditambah bagian terpisah *"Jenis order (bukan syarat atau larangan…)"*: band diukur dari harga sekarang ke `entry`, bukan dari support/resistance/EMA/angka bulat; masuk di harga sekarang selalu boleh; entry lebih jauh jadi limit di sisi pullback (LONG di bawah, SHORT di atas harga). Aturan sisi pullback ini (`limit_wrong_side`) sudah ada di Risk Guard tetapi belum disebut di prompt.
- Angka `market_band` tetap dikirim di `risk_rules`. Risk Guard tidak diubah. Berlaku juga untuk prompt Position Manager (blok `_RULES` dipakai bersama).
- `tests/test_prompts.py`: test baru memastikan `market_band` tidak ada di blok aturan keras dan penjelasannya ada.

## Dampak ke trading
- Entry Agent tidak lagi menolak setup dengan alasan band. Keputusan masuk atau tidak tetap di tangan AI (tren, struktur), dan semua batas keras Risk Guard tetap berlaku.
- Keempat keputusan di atas juga menyebut alasan lain (tren, RSI, konsolidasi), jadi tidak bisa dipastikan ada setup yang hilang. Perbaikan ini menghapus satu alasan yang salah.

## Verifikasi
- `.venv/bin/pytest -q`: 295 test lulus; test baru gagal sebelum perbaikan.
- Di bot: setelah restart, cari kata "market band" di alasan NO_TRADE di Audit; harusnya tidak muncul lagi sebagai alasan menolak.

## Rollback
`git revert cff1f7f`, lalu restart bot.

## Pelajaran
- Jangan taruh aturan penjelas (jenis order) di blok yang sama dengan aturan yang "membuang jawaban". LLM menyamakan semua yang ada di blok itu sebagai larangan.
