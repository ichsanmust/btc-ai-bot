# AI Perencana: letak harga di rentang 24 jam dan hasil searah terakhir

Status: Selesai 2026-12-30, di VPS sejak 30 Des 16:29 WIB, commit `3c6a890..3f6fb37`

## 1. Masalah

Dari 10 trade pertama (−3,44R), 9 SHORT, padahal harga bolak-balik di 47.670–49.284. Empat SHORT yang masuk di seperempat terbawah rentang 24 jam (#26–#29) total −2,65R; lima SHORT lain +0,11R.

Yang diterima AI sekarang saat menulis rencana:
- **Trade terakhir:** 5 trade (arah, R, sebab keluar) dan jumlah rugi berturut-turut. Tidak ada waktu, harga masuk, atau letaknya di rentang.
- **Rentang:** high/low kemarin, hari ini, dan per sesi, tetapi tidak ada rentang 24 jam berjalan atau letak harga di dalamnya.

AI sudah tahu sedang rugi beruntun dan tetap SHORT. Jadi menambah data saja belum tentu cukup; AI juga perlu diminta memakainya.

## 2. Tujuan dan batas

- Mengurangi pengulangan entry di ujung rentang yang mudah memantul.
- Tetap bisa menangkap rally dan crash: tidak ada larangan entry baru di kode.
- Tidak menyentuh Position Manager (pengelolaannya menolong), aturan masuk, risiko, akun AI, T1, dan T1-LONG.

## 3. Pilihan cara

| Cara | Untung | Rugi |
|---|---|---|
| A. Tambah data saja | paling kecil | AI bisa mengabaikannya, seperti rugi beruntun sekarang |
| **B. Tambah data dan minta AI menjelaskan (disarankan)** | AI harus menimbang letak harga, crash tetap bisa diikuti | hasilnya bergantung pada kepatuhan AI |
| C. Kode menolak SHORT di dasar dan LONG di puncak | pasti | crash dan rally justru terjadi di ujung rentang, jadi ikut terblokir |

## 4. Data baru (hanya untuk penulisan rencana)

`range_24h`, dari 96 candle 15 menit tertutup dan harga sekarang:

```json
{"high": 49268.1, "low": 47670.3, "position_pct": 14, "edge_low": 48069.8, "edge_high": 48868.7}
```

0 berarti di dasar, 100 di puncak. Saat crash atau rally, candle yang baru tutup ikut menggeser rentangnya, jadi angkanya tetap dekat 0 atau 100. AI diminta membedakannya dari ranging lewat candle. `edge_low` dan `edge_high` adalah batas 25% terbawah dan teratas dalam harga, supaya AI tidak menghitung sendiri. Bila candle kurang dari 24 jam atau bolong, isinya null dan rencana tetap jalan. Candle rentang diambil terpisah, sekali, hanya untuk rencana, jadi Position Manager tidak ikut menunggu.

`recent_by_side` menggantikan `last_trades` di prompt rencana, supaya tidak dobel:

```json
{"LONG": [], "SHORT": [{"closed_minutes_ago": 158, "entry": 48066.4, "r": -0.91, "exit_reason": "AI_CLOSE", "entry_position_pct": 23}]}
```

- Hanya trade yang ditutup dalam 24 jam terakhir, maksimal 3 per arah, terbaru di depan.
- Kosong berarti belum ada trade searah.
- `entry_position_pct` dihitung dari candle 15 menit sebelum trade itu masuk, jadi tidak perlu perubahan database.

## 5. Tambahan instruksi

> `range_24h.position_pct` menunjukkan letak harga di rentang 24 jam: 0 di dasar, 100 di puncak. Itu letak, bukan sinyal arah. SHORT di bawah 25 dan LONG di atas 75 mudah terkena pantulan. Untuk skenario seperti itu, sebutkan di `reason` apa yang mendukung geraknya berlanjut (untuk breakout: apa yang mendukung level itu tembus), atau letakkan zona lebih jauh dari ujung, atau pilih NONE bila tidak ada. Breakout tetap boleh.
>
> `recent_by_side` berisi trade 24 jam terakhir per arah. Daftar kosong berarti belum diketahui, bukan tanda arah itu lebih baik. Bila skenario searah baru saja rugi, sebutkan di `reason` apa yang berbeda sekarang.

Letak dinilai dari `confirm_price`, karena di sekitar situlah kode masuk. Kode tidak menolak skenario yang tidak menjelaskannya.

Pelajaran lama yang dijaga: memberi tahu AI arah tren yang lolos pernah gagal replay (−0,25R) karena dianggap ajakan masuk. Karena itu kalimatnya netral dan NONE disebut sebagai pilihan.

## 6. Cara menilai

- **Dipisah:** trade dari skenario yang ditulis setelah perubahan aktif dinilai terpisah. Halaman Performa menampilkan catatan berapa trade yang memakai instruksi lama.
- **Dilihat setelah 20 trade baru:** rata-rata R dengan fee MEXC, porsi SHORT dan LONG, dan berapa entry di ujung rentang beserta hasilnya.
- **Batas −10R tetap** dan dihitung dari seluruh trade akun, jadi 10 trade pertama tetap ikut.
- **Dianggap gagal** bila porsi entry di ujung rentang tidak berubah atau rata-rata R tidak membaik; perubahan dikembalikan.

## 7. Uji sebelum aktif

1. Test kode: rentang, tembus rentang, data kurang, riwayat kosong, batas 24 jam dan 3 trade, prompt akun lain tidak berubah.
2. Perbandingan kecil (opsional, perlu izin baca VPS dan memakai saldo NanoGPT): 10 rencana lama ditanyakan ulang dengan instruksi lama dan baru, untuk melihat apakah jawaban AI memang berubah. Ini tidak membuktikan untung.

## 8. Batas

- 10 trade dalam 2 hari terlalu sedikit untuk memastikan penyebabnya. Batas 25 dan 75 dipilih setelah melihat trade yang rugi, jadi bisa saja kebetulan.
- Angka 24 jam, 3 trade, dan 25/75 adalah pilihan awal, belum diuji.
- Tidak ada replay, jadi hasilnya hanya terlihat di paper test.

## 9. File yang tersentuh

`bot/market/context.py` dan `bot/engine/runner.py` (rentang), `bot/engine/planner.py` (data rencana), `bot/ai/prompts.py` (instruksi), `bot/rules.py` (menu Proses), `bot/performance.py` dan `performance.js` (catatan trade lama), test, dan dokumen. Tanpa perubahan database.

Tingkat: sulit · Model: opus (prompt AI), dengan review terpisah.
