# Data dan pemicu AI yang keliru: SL untung, awal minggu, EMA200, darurat volume

Status: Diperbaiki di branch `fix/perilaku-ai` (2026-12-28; belum di-merge, belum diuji replay)

- **Gejala:**
  - SL yang sudah digeser ke untung tetap dianggap "kena SL". Contoh uji: exit +0,73R menahan entry satu jam kemudian dan menyiapkan re-entry (L7).
  - `week_open` kosong sepanjang Senin UTC. Pukul 07:00 WIB, high/low hari ini dan semua sesi juga kosong, sehingga AI kehilangan level (L8).
  - EMA200 dihitung dari sekitar 260 candle. Di 4h selisihnya dengan EMA penuh: median 0,82%, terbesar 3,73%, dan di 4,5% sampel harga berada di sisi EMA yang salah (data Binance) (L9).
  - Volume tinggi dianggap darurat walau harga searah posisi, sehingga batas +1R untuk menggeser SL dilewati saat posisi baik-baik saja (L12).
- **Akar masalah:** jenis exit hanya melihat garis mana yang tersentuh, bukan hasilnya; awal minggu diambil dari candle harian yang belum tutup; jendela candle terlalu pendek untuk EMA200; pemicu volume tidak melihat arah.
- **Perbaikan:**
  - [`bot/daily_brake.py`](../../../bot/daily_brake.py), [`bot/engine/ai_runner.py`](../../../bot/engine/ai_runner.py), [`bot/backtest/sim.py`](../../../bot/backtest/sim.py): cooldown hanya setelah SL yang hasil akhirnya rugi; re-entry hanya bila SL belum digeser melewati harga masuk.
  - [`bot/market/context.py`](../../../bot/market/context.py): awal minggu dari candle 1 jam, dan sesi New York kemarin (`ny_yesterday`) selalu disertakan.
  - [`bot/engine/runner.py`](../../../bot/engine/runner.py), [`bot/replay/market.py`](../../../bot/replay/market.py), [`bot/replay/data.py`](../../../bot/replay/data.py): 800 candle 1h dan 4h untuk konteks AI, sama di live dan replay. Level T1 tetap 260 supaya sama dengan backtest-nya.
  - [`bot/engine/trigger_watcher.py`](../../../bot/engine/trigger_watcher.py): darurat volume hanya bila candle 5 menitnya melawan posisi.
- **Dampak ke trading:** AI bisa masuk lagi lebih cepat setelah SL yang untung, melihat angka EMA200 dan level yang berbeda, dan lebih jarang dipanggil darurat. Besar dampaknya ke hasil belum diketahui karena belum diuji replay. Trade sebelum dan sesudah perubahan ini tidak sepenuhnya sebanding.
- **Verifikasi:** test untuk keempat perubahan, paritas backtest tetap lulus, dan data replay cukup untuk 4 jendela. Review terpisah menemukan dua kasus re-entry yang keliru dan kemungkinan cek AI tertunda karena candle lama yang bolong; keduanya sudah ditutup. MEXC mengirim 800 candle dalam 0,6 detik. Jawaban AI dengan data baru belum pernah dicoba.
- **Rollback:** `git revert` commit perbaikan ini, lalu restart bot. Tidak ada perubahan database.
- **Pelajaran:** nilai kosong di data untuk AI harus punya test di pergantian hari dan minggu.
