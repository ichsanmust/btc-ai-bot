# Menu Proses: apa yang sedang dikerjakan bot, dan aturan yang berlaku

Status: Sedang dikerjakan (2026-12-27; pemilik memilih ruang kontrol 3D; task 1-6 selesai di branch `feat/menu-proses`, review akhir selesai, menunggu persetujuan merge)

## 1. Maksud

Pemilik ingin tahu apa yang sedang terjadi di belakang layar tanpa membaca kode atau log: bot sedang apa, aturan mana yang menahan, dan apa yang terjadi berikutnya. Setiap aturan punya keterangan, termasuk apakah bisa diubah di Setting atau hanya lewat kode. Kalau aturan atau app diperbarui, halaman ini ikut dan perubahannya terlihat.

**Tujuan**
- Satu halaman yang menjawab "bot sedang apa" dalam satu kalimat.
- Semua aturan trading tampil dengan nilai yang benar-benar dipakai bot.
- Perubahan nilai, aturan baru, dan aturan yang dihapus tercatat otomatis.

**Bukan tujuan**
- Tidak ada tombol yang mengubah bot. Mengubah nilai tetap di Setting.
- Tidak mengubah logika trading, prompt, atau jumlah panggilan AI. Token AI: 0.
- Tidak menggantikan Audit (riwayat keputusan lengkap) dan Dashboard (harga dan posisi).

## 2. Cara yang dipertimbangkan

| Cara | Untung | Rugi |
|---|---|---|
| **A. Daftar aturan di kode, dijaga test (dipilih)** | Nilai dibaca dari konstanta dan Setting yang dipakai bot, jadi tidak bisa berbeda | Kalimat penjelasan aturan baru tetap ditulis tangan |
| B. Halaman ditulis manual | Paling cepat dibuat | Mudah ketinggalan dari kode |
| C. Log mentah | Hampir otomatis | Susah dibaca, tidak menjelaskan aturan |

Pemilik melanjutkan dengan cara A pada 2026-12-27, dan menambah syarat keterangan "Setting atau kode" serta tanda pembaruan.

## 3. Isi halaman

Menu baru **Proses** di antara Dashboard dan Audit (`/process`). Urutan dari atas:

1. **Sekarang.** Satu kalimat dan satu baris rincian. Contoh: "Menunggu candle 1 jam tutup", "Entry Agent sedang menilai", "Menjaga posisi LONG #20", "Entry ditahan Daily Brake". Kalau ada masalah (harga berhenti, pekerjaan gagal, AI gagal), kalimat itu yang tampil.
2. **Tahap keputusan.** Data pasar, Daily Brake, Filter tren, Entry Agent, Risk Guard, Position Manager. Tiap tahap: hasil, angka singkat, dan jamnya. Tahap yang tidak dilalui ditulis "Dilewati" beserta sebabnya. Saat ada posisi, bagian ini menampilkan Position Manager: R berjalan, SL, TP, dan jarak ke tiap pemicu darurat.
3. **Aturan.** Lihat §4.
4. **Jadwal.** Setiap pekerjaan berkala: jalan terakhir, hasilnya, dan jalan berikutnya.
5. **Pembaruan.** Lihat §5.

**Aktivitas live** (permintaan pemilik 2026-12-27: modern dan terasa hidup):
- Bagian "Sekarang" punya hitung mundur ke pengecekan berikutnya. Saat AI menjawab, diganti lama waktu berjalan.
- Tahap yang sedang jalan ditandai oranye dan berpindah sendiri: data pasar, Daily Brake, filter tren, agent, Risk Guard.
- Daftar kejadian bertambah sendiri di atas tanpa refresh: harga diterima (diringkas per menit), pengecekan berkala, panggilan dan jawaban AI, hasil aturan, order, dan perubahan Setting. Paling banyak 50 baris, bisa dijeda.
- Semua gerak mewakili kejadian nyata dari bot. Kalau sambungan putus, tertulis "Terputus, data terakhir 13:42" dan hitung mundur berhenti.

**Ruang kontrol 3D** (dipilih pemilik dari 6 contoh: alur, ruang kontrol, linimasa, orbit, gerbang, 3D). Digambar dengan Three.js di browser:

| Yang terlihat | Arti |
|---|---|
| Bola titik di tengah | AI: tenang saat menunggu, oranye dan bergelombang saat menjawab |
| Empat bola yang mengorbit | Jadwal 5 menit, 15 menit, 1 jam, 4 jam. Satu putaran = satu jadwal, memakai waktu asli |
| Titik kecil masuk ke tengah | Harga yang diterima dari MEXC |
| Baris tahap di bawahnya | Tahap keputusan; yang menahan berwarna merah beserta alasannya |

Gambar bisa diputar dengan digeser dan dijeda. Semua informasinya juga ada sebagai teks, jadi 3D tidak wajib untuk memahami halaman.

Bagian 1 dan 2 terbuka. Aturan dikelompokkan dan terlipat dengan ringkasan, supaya halaman tetap pendek.

## 4. Keterangan aturan

Setiap aturan menampilkan:

| Bagian | Contoh |
|---|---|
| Nama | Jarak SL |
| Nilai sekarang | 0,5 sampai 3× ATR 1 jam |
| Keadaan, bila ada | Rugi berturut 1 dari 3 |
| Penjelasan (ikon i, sama seperti di Setting) | SL yang lebih dekat atau lebih jauh dari ini ditolak |
| Cara mengubah | **Setting** (link ke isiannya) atau **Kode** |
| Terakhir berubah, bila tercatat | 27 Des 14:05, 3% menjadi 1% |

Penyaring di atas daftar: Semua, Bisa di Setting, Hanya lewat kode.

Kelompoknya: Entry Agent, Position Manager, Risk Guard dan ukuran posisi, Daily Brake, Trailing Stop, Paper Broker, T1 dan T1-LONG, Notifikasi lonjakan.

Aturan yang berupa instruksi ke AI (prompt) tampil sebagai ringkasan dengan keterangan "Kode, dinilai AI", supaya jelas bedanya dengan aturan yang dipaksa kode.

## 5. Pembaruan otomatis

- Saat bot start dan setiap kali Setting atau koneksi AI disimpan, bot membandingkan nilai semua aturan dengan nilai terakhir yang tersimpan.
- Yang berbeda dicatat: waktu, nama aturan, nilai lama, nilai baru, dan asalnya (Setting atau kode). Aturan baru ditandai **Baru** selama 7 hari; aturan yang hilang dicatat "Dihapus".
- Prompt dibandingkan lewat sidik teksnya. Catatannya "Instruksi Entry Agent berubah", tanpa isi prompt.
- Model AI aktif ikut dicatat, jadi pergantian Qwen ke Haiku dan sesudahnya terlihat.
- Disimpan di tabel `bot_state` yang sudah ada (`rules_snapshot` dan `rules_log`, maksimal 100 catatan terakhir). Tidak ada tabel atau kolom baru, jadi tidak perlu file di `database/update/`.
- Start pertama hanya menyimpan nilai awal. Perubahan sebelum menu ini dipasang tidak bisa ditampilkan dari sini; riwayat lamanya ada di changelog.
- Token, chat ID, API key, dan alamat server tidak pernah masuk ke daftar atau catatan ini.

## 6. Bagian kode

| File | Perubahan |
|---|---|
| `bot/rules.py` (baru) | Daftar aturan: id, kelompok, nama, penjelasan, cara mengubah, dan fungsi yang membaca nilainya dari konstanta atau Setting. Juga pembanding nilai untuk §5 |
| `bot/web/process.py` (baru) | Menyusun data halaman, hanya membaca. Memakai ulang `build_status` |
| `bot/engine/runner.py` | Daftar pekerjaan berkala dipindah ke satu tempat; `_every` mencatat jalan terakhir dan gagal atau tidaknya di memori |
| `bot/engine/ai_runner.py` | Mencatat hasil tiap tahap di memori. Tidak mengubah urutan, syarat, atau hasil keputusan |
| `bot/trailing.py`, `bot/engine/trigger_watcher.py` | Angka 1,5× ATR dan jeda darurat 15 menit diberi nama konstanta, nilainya sama |
| `bot/web/api.py`, `app.py`, `shell.js` | `GET /api/process`, halaman, dan menu |
| `process.html`, `process.js`, `app.css` | Tampilan |
| `process-scene.js`, `process-scene-2d.js` | Ruang kontrol 3D, dan versi 2D bila WebGL tidak ada atau Three.js gagal dimuat |
| `vendor/three.module.min.js` | Three.js 0.170.0, disimpan di repo (tanpa CDN), dimuat hanya di halaman Proses |

- Catatan di memori hilang saat restart. Setelah restart, tahap terakhir diambil dari keputusan AI di database; yang tidak diketahui ditulis "Belum ada sejak bot start".
- Kegagalan mencatat tidak boleh menghentikan trading: pencatatan dibungkus, error masuk log.
- Tahap dan pengecekan berkala dikirim sebagai kejadian baru lewat WebSocket yang sudah ada; 50 kejadian terakhir disimpan di memori supaya halaman tidak kosong saat dibuka. Data lengkap diambil ulang tiap 60 detik dan setiap sambungan pulih, hanya selama tab terlihat.
- Keterangan aturan yang juga ada di Setting tidak ditulis dua kali: satu sumber untuk kedua halaman.

## 7. Supaya aturan baru tidak terlupa

Test gagal bila:
- ada isian risiko, waktu, atau simulasi di Setting yang belum ada di `bot/rules.py`;
- ada kode penolakan di `GUARD_REASON_ID` yang tidak terhubung ke satu aturan;
- ada konstanta angka di modul aturan (Risk Guard, pemicu, trailing, lonjakan, broker, T1) yang belum terdaftar atau belum ditandai "bukan aturan";
- ada pekerjaan berkala atau agent tanpa keterangan.

Batasnya: aturan yang ditulis sebagai logika tanpa konstanta dan tanpa kode penolakan tidak bisa dideteksi test. Karena itu `CLAUDE.md` ditambah satu aturan: setiap aturan baru didaftarkan di `bot/rules.py`.

## 8. Tampilan

- Gaya oranye dan hitam pekat yang sekarang. Oranye untuk tahap yang sedang berjalan; hijau dan merah hanya untuk lolos dan gagal. Status selalu punya teks, tidak hanya warna.
- Gerak halus dan singkat (150 sampai 250 ms): perpindahan tahap, baris kejadian baru, dan angka yang berubah. Tanpa glow atau gradient. Mati bila perangkat memakai mode kurangi gerakan.
- Beban: maksimal 30 gambar per detik, ketajaman maksimal 1,5×, berhenti saat tab tidak terlihat atau gambar di luar layar. Bila di bawah 24 gambar per detik selama 2 detik, ketajaman turun ke 1×, lalu jumlah titik dikurangi setengah. Server tidak menghitung animasi.
- Laptop dan Legion Tab mendatar: ruang kontrol di kiri, keadaan sekarang dan kejadian live di kanan; di bawahnya Aturan dan Jadwal berjajar. Tablet tegak dan iPhone: satu kolom, baris aturan jadi ringkas.
- Menu bawah iPhone menjadi lima; labelnya harus tetap muat di 393px.
- Dicek di 1440, 1280, 1280x800, 800x1280, 393x852, dan 852x393. Screenshot memakai data contoh.

## 9. Uji

- Test §7, test perbandingan nilai (berubah, baru, dihapus, start pertama), dan test bahwa rahasia tidak ikut keluar.
- Test keadaan: tanpa posisi, ada posisi, order limit menunggu, Daily Brake aktif, tren tidak searah, AI sedang menjawab, harga berhenti, bot nonaktif, sambungan putus, dan setelah restart.
- Test lama untuk keputusan, Risk Guard, dan broker lolos tanpa diubah hasilnya.

## 10. Rollback

`git revert` lalu restart bot. Dua baris di `bot_state` boleh dibiarkan; kode lama tidak membacanya.

## 11. Ukuran kerja

Sedang. Dikerjakan bertahap: (1) daftar aturan, test, dan pembaruan; (2) tahap dan jadwal; (3) halaman web; (4) dokumen. Bagian yang menyentuh `ai_runner.py` dan `runner.py` memakai model `opus`.
