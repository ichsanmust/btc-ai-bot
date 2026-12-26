# Akun paper keempat: Re-entry dengan konfirmasi 15 menit (usulan)

Status: Draft (2026-12-26; menunggu persetujuan pemilik, belum ada kode)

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

## 8. Yang perlu diputuskan pemilik

1. Entry diputuskan kode (usulan) atau tetap ditanyakan ke AI?
2. Cek cepat dulu memakai data SL dari replay lama? Ini tanpa AI dan tanpa token, dan bisa memberi gambaran jauh lebih cepat daripada menunggu paper.
