# Akun paper ketiga: T1-LONG — desain

Status: Selesai (2026-12-21, `e817515`; review Opus: 0 Critical/Important, 3 Minor diperbaiki; aktif di lokal sejak 21 Des 20:23 WIB)

## 1. Maksud

Backtest resmi 21 Des ([spec](2026-12-21-backtest-t1-long-design.md)) menunjukkan T1 tanpa short memberi PF 1,49 IS / 1,48 OOS dan +0,317R/trade, lebih dari 2× T1, dengan drawdown separuh. Strategi ini gagal satu kriteria (59 trade OOS < 100), dan keputusan membuang short diambil setelah melihat seluruh data. Karena itu pemilik memutuskan T1-LONG dijalankan sebagai **akun paper ketiga**, untuk dilihat di data live sebelum dipercaya.

Keputusan ini mengubah keputusan 16 Des (fokus paper test, tanpa mode baru). Pemilik yang memintanya. Paper test AI vs T1 tidak diubah: penilaian AI tetap dibandingkan dengan T1.

## 2. Keputusan

| Hal | Pilihan |
|---|---|
| Kode akun | `T1L`, label "T1-LONG" |
| Aturan | Sama persis dengan T1 (`t1_arm`: Donchian 55 4h, SL 2× ATR14 4h, TP 5R, maks 168 jam, risiko 1%, tanpa Daily Brake); stop bawah diabaikan, jadi hanya long |
| Kode | Kelas `T1Baseline` yang sama, dengan `long_only=True`. Arm disimpan di `bot_state` kunci `t1l_arm`. Kategori trade `T1L` (sejak 21 Des malam, sebelum ada trade T1-LONG; awalnya `T1`) |
| Modal | `paper_start_equity` ($1.000), dibuat otomatis saat start (`seed_defaults`), di periode paper yang sedang jalan |
| Periode baru | Ikut direset bersama AI dan T1 |
| Telegram | Ya, sama seperti T1, berlabel "T1-LONG" |
| Pemulihan saat start | Candle 1m yang terlewat diputar ulang seperti T1. Candle yang menyentuh kedua stop tetap mengisi long, karena stop bawah tidak dipakai |
| Funding, equity per jam | Sama seperti T1 |
| Web | Kartu Dashboard, baris status, statistik dan kurva di Performa, filter Audit. Penilaian "AI lebih baik dari T1" tidak berubah |
| Replay historis | Tidak diubah (replay tetap AI vs T1) |

## 3. Catatan perilaku

- Akun `T1L` dibuat saat bot start pertama kali setelah update, di tengah periode paper yang sedang jalan. Statistik T1-LONG di periode ini mencakup rentang yang lebih pendek dari AI dan T1.
- Periode baru ditolak bila ada trade PENDING/OPEN di akun mana pun. Posisi T1-LONG bisa terbuka sampai 7 hari, jadi bisa ikut menahan periode baru.
- Gagal di satu mesin T1 saat 4h close atau funding tidak menghentikan mesin lain (dicatat di log).

## 4. Bukan sasaran

- Mengubah T1, AI, Risk Guard, atau prompt.
- Menilai T1-LONG lewat kriteria otomatis di halaman Performa. Penilaian dilakukan manual dari statistik setelah cukup trade (perkiraan ±2,6 trade per bulan, jadi butuh berbulan-bulan).

## 5. File

- `bot/engine/t1_baseline.py`: parameter `long_only`, akun, label, dan kunci state per instance.
- `bot/engine/runner.py`: `t1l` dan `t1l_broker` opsional; tick, pemulihan, 4h close, funding, dan equity berjalan untuk setiap mesin T1.
- `bot/__main__.py`, `bot/db.py`, `bot/notifier.py`, `bot/performance.py`, `bot/web/api.py`, `bot/web/status.py`.
- `bot/web/static/`: dashboard, performa, status, audit, setting.
- Test: `tests/test_t1_baseline.py`, `tests/test_runner.py`, `tests/test_web.py`.

## 6. Rollback

`git revert` merge commit, lalu restart bot. Trade dan saldo akun `T1L` tetap tersimpan di database, tetapi tidak tampil lagi.
