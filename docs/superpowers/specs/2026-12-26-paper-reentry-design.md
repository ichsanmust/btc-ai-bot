# Akun paper keempat: Re-entry dengan konfirmasi 15 menit (usulan)

Status: Draft (2026-12-26; cek cepat tidak lolos: −0,48R di 22 kasus replay dan −0,09R di 1.601 kasus 2020–2025; disarankan batal, menunggu keputusan pemilik; belum ada kode)

## 1. Maksud

Skenario pemilik: entry awal sudah bagus, SL digeser lalu kena, tetapi kondisi masih bagus. Bot seharusnya masuk lagi.

Jalur REENTRY yang ada belum pernah menghasilkan trade di live. AI ditanya sekali per SL, begitu harga menyentuh balik level SL, kadang di menit yang sama. Di 2 replay versi aktif, 5 dari 5 jawabannya NO_TRADE.

Pemilik memilih langsung paper tanpa replay, dengan syarat kode yang sekarang tidak tersenggol. Ini pengecualian dari aturan uji di [ringkasan §9.6](../../ringkasan-bot.md).

## 2. Usulan

Akun paper baru yang hanya **mengamati** akun AI. Keputusan masuk dibuat kode, bukan AI.

| Hal | Usulan |
|---|---|
| Kode akun | `RE`, label "Re-entry", modal `paper_start_equity` ($1.000) |
| Pemicu | Trade akun AI keluar karena SL, termasuk SL yang sudah digeser dan untung |
| Konfirmasi | Candle 15 menit yang dibuka setelah SL kena lalu tutup kembali melewati level SL (LONG: di atas, SHORT: di bawah) |
| Batas waktu | 120 menit sejak SL; satu entry per SL |
| Arah | Sama dengan trade awal, dan filter tren 4h+1d masih searah. Bila tidak searah saat konfirmasi, kesempatan itu selesai |
| Entry | Market, segera setelah candle konfirmasi tutup |
| SL | 0,1× ATR 1h di luar harga terjauh sejak SL awal kena. Jarak minimal 0,5× ATR; di atas 3× ATR dilewati |
| TP | 1,7× jarak SL |
| Risiko | 1% per trade, sama dengan T1. Penilaian memakai R |
| Pengelolaan | SL, TP, dan batas waktu posisi yang sama dengan akun AI; tanpa Position Manager |
| Posisi | Maksimal satu. Boleh bersamaan dengan posisi akun AI karena saldonya terpisah |
| Saklar | Toggle di Setting. Bila dimatikan, tidak ada entry baru; posisi terbuka tetap dijaga sampai selesai |
| Token AI | 0 |

**Kenapa kode, bukan AI:** AI hampir selalu menolak re-entry, jadi akun ini kemungkinan tetap kosong. Dengan kode, yang diukur adalah ide konfirmasinya sendiri. Statistik, kuota, dan riwayat keputusan AI juga tidak ikut berubah.

## 3. Supaya kode sekarang tidak tersenggol

- **Tidak diubah:** `ai_runner.py`, prompt, Entry Agent, Position Manager, Risk Guard, Daily Brake, filter tren, dan T1. Jalur REENTRY lama tetap jalan seperti sekarang.
- **File baru:** `bot/engine/reentry_paper.py`. Trade akun AI hanya dibaca dari database.
- **Tambahan kecil** di `runner.py`, `__main__.py`, `db.py`, `notifier.py`, `settings_store.py`, `performance.py`, dan halaman web, mengikuti cara akun T1-LONG dipasang.
- Error di akun RE hanya dicatat di log dan tidak menghentikan akun lain.
- Bot di VPS sudah aktif, jadi baris akun `RE` memakai file di `database/update/`.

## 4. Batas yang perlu diketahui

- **Datanya akan lambat terkumpul.** Di 2 replay versi aktif hanya ada 5 SL dalam total 112 hari, atau 1–2 per bulan. Di live ada 2 SL pada 15–26 Des, keduanya sebelum filter hemat aktif. Tidak semua SL mendapat konfirmasi, jadi 20 trade bisa butuh lebih dari satu tahun.
- Posisi yang ditutup Position Manager di dekat SL tidak memicu akun ini, karena SL-nya tidak kena.
- Angka 0,1× ATR, 1,7×, dan 15 menit adalah pilihan awal, bukan hasil uji.
- 21 trade REENTRY di replay versi lama rata-rata −0,66R. Aturannya berbeda (tanpa konfirmasi, diputuskan AI), tetapi ini tanda untuk berhati-hati.
- Konfirmasi yang terjadi saat bot mati tidak dikejar. SL dan TP posisi terbuka tetap dipulihkan dari candle 1 menit.
- Periode paper baru ikut tertahan bila akun RE punya posisi terbuka.

## 5. Penilaian

- Dinilai setelah 20 trade: lanjut bila rata-rata R di atas 0 dan PF minimal 1,2.
- Dimatikan lebih awal bila total mencapai −6R.
- Hasil bagus di sini tidak otomatis mengubah akun AI; itu keputusan terpisah.

## 6. Uji sebelum aktif

- Semua test lama lolos tanpa diubah aturan tradingnya.
- Test baru: LONG dan SHORT, SL untung, tanpa konfirmasi, lewat 120 menit, tren berubah, satu entry per SL, saklar mati, dan restart.
- Test bahwa trade dan saldo akun AI, T1, dan T1-LONG sama persis dengan akun RE menyala atau mati.

## 7. Rollback

Matikan toggle di Setting. Untuk menghapus kodenya, tunggu posisi RE selesai, lalu `git revert` dan restart bot.

## 8. Hasil cek cepat (2026-12-26)

Skrip sementara dengan aturan §2, tanpa AI dan tanpa token. Biaya sama dengan simulasi bot (taker 0,02%, maker 0%, slippage 0,02%) ditambah funding. Bila SL dan TP tersentuh di candle 5 menit yang sama, dihitung SL.

| Sumber SL | Trade re-entry | Menang | Rata-rata R | PF |
|---|---|---|---|---|
| SL akun AI di semua replay lama (183 SL, kasus kembar dihitung sekali, satu posisi sekaligus) | 22 | 5 | −0,483 | 0,43 |
| SL dari entry tiap jam searah tren, 2020–2025 (SL 1× ATR, TP 1,7×, tanpa AI) | 1.601 | 617 | −0,092 | 0,86 |
| Pembanding: entry pertama di uji 2020–2025 | 4.442 | 1.738 | −0,039 | 0,94 |

- Di sampel 2020–2025 semua tahun rugi, dan re-entry lebih buruk daripada entry pertamanya. LONG −0,052R, SHORT −0,147R.
- Tanpa biaya hasilnya hampir impas (+0,024R), jadi hampir tidak ada edge untuk menutup biaya.
- Rentang 95% untuk 22 kasus replay adalah −0,96 sampai +0,01R; sampelnya kecil, tetapi arahnya sama dengan sampel besar.
- Batas cek: skrip sementara, bukan `bot.backtest` resmi. Entry di sampel besar bukan entry AI. Belum menguji AI yang memilih re-entry.

**Saran:** tidak dibuat sebagai akun paper. Jangan menyetel ulang angka 15 menit, 0,1× ATR, atau 1,7× di data yang sama.

## 9. Yang perlu diputuskan pemilik

Batalkan usulan ini (saran), atau tetap jalankan di paper?
