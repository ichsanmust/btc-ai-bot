# AI Perencana: akun paper keempat dengan AI yang lebih aktif

Status: Selesai 2026-12-28 (`45d8b6b..45c826c`), di VPS sejak 28 Des 15:04, bawaan mati

## 1. Maksud

Pemilik ingin AI lebih aktif: memindai pasar, masuk posisi, dan mengatur posisi dengan lebih agresif. Akun AI sekarang ditanya sekali per jam dan hanya saat tren 4h dan 1d searah, jadi hanya sekitar 0,4 trade per hari.

**Tujuan**
- AI menyiapkan rencana lebih dulu, kode mengeksekusinya tanpa menunggu jawaban AI.
- Posisi dicek tiap 15 menit, dan posisi yang untung boleh ditambah sekali.
- Hasilnya bisa dibandingkan dengan akun AI, T1, dan T1-LONG.
- Posisi, skenario, dan aktivitasnya terlihat di Dashboard, Aktivitas live, Proses, Audit, dan Performa.

**Bukan tujuan**
- Tidak mengubah prompt, aturan, atau jadwal akun AI, T1, dan T1-LONG.
- Tidak ada order sungguhan.
- Tidak ada replay lebih dulu. Metode ini dinilai langsung di paper.

**Dianggap gagal walau jalan:** AI masuk hampir setiap jam tanpa memilih (seperti jalur breakout 23 Des), atau akun AI lama berubah perilaku.

## 2. Cara yang dipertimbangkan

| Cara | Untung | Rugi |
|---|---|---|
| A. AI ditanya tiap 15 menit, bebas LONG/SHORT | Paling aktif, paling mudah dibuat | Mirip prompt-v1: −0,154 / −0,067R per trade di replay |
| **B. AI menulis skenario, kode memantau dan masuk (dipilih)** | Aktif, masuk cepat, tetap selektif | Paling banyak kode baru, belum pernah diuji |
| C. Kode mencari setup, AI menjawab ya atau tidak | Hemat token | Mirip jalur breakout yang gagal: AI ikut di hampir semua lonjakan |

Pemilik memilih B pada 2026-12-28, di akun paper terpisah.

## 3. Akun

- Kode akun `AIP`, nama tampilan **AI Perencana**, kategori trade `PLAN`. Saldo awal dari `paper_start_equity`.
- Maksimal satu posisi di akun ini. Akun AI dan AI Perencana boleh punya posisi bersamaan, juga berlawanan arah, karena saldo dan batasnya terpisah.
- Setting baru `planner_enabled`, **bawaan mati**, supaya deploy tidak langsung menjalankannya. Pemilik menyalakannya di Setting.
- Akun ini jalan hanya bila `bot_enabled` dan `planner_enabled` sama-sama aktif. Bila salah satunya mati, skenario dihapus dan tidak ada entry baru, tetapi posisi yang terbuka tetap dijaga.
- Model AI mengikuti koneksi yang aktif di Setting.

## 4. Rencana dari AI

### 4.1 Kapan AI diminta membuat rencana

Hanya saat akun tidak punya posisi dan tidak ditahan batas di §7:
1. Setiap candle 1h tutup.
2. Saat harga bergerak lebih dari 1× ATR 1h sejak rencana terakhir, minimal 15 menit setelah rencana itu. Tidak berlaku selama ada skenario Siap, supaya entry yang sudah sah tidak terhapus. Bila zona tersentuh saat AI sedang menjawab pemicu ini, jawabannya dibuang (temuan review 28 Des).
3. Pada batas 15 menit berikutnya setelah bot start atau harga putus, bila tidak ada skenario yang masih berlaku.

### 4.2 Yang dilihat AI

Konteks pasar yang sama dengan akun AI, ditambah 48 candle 15m, skenario yang masih berlaku beserta keadaannya, biaya per sisi, dan 5 trade terakhir akun ini. Filter tren kode **tidak dipakai dan tidak ditunjukkan**: AI boleh LONG, SHORT, atau dua arah sekaligus. Konteks akun AI tidak berubah.

### 4.3 Jawaban AI

```json
{"action": "REPLACE|KEEP|NONE",
 "scenarios": [{"side": "LONG|SHORT", "zone_low": 0, "zone_high": 0, "confirm_price": 0,
                "stop_loss": 0, "take_profit": 0, "invalid_price": 0, "reason": "..."}],
 "reason": "..."}
```

- `REPLACE`: 1–2 skenario baru menggantikan yang lama.
- `KEEP`: skenario lama diteruskan, keadaannya tidak diulang dari awal.
- `NONE`: tidak ada peluang, skenario lama dihapus. Prompt menyebut ini jawaban yang wajar, supaya AI tetap memilih.

Skenario berlaku paling lama 2 jam sejak terakhir ditulis atau di-`KEEP`. Jadi bila AI gagal menjawab, rencana lama tidak dipakai terus.

### 4.4 Pemeriksaan saat rencana diterima

Skenario yang melanggar dibuang satu per satu, dengan alasan yang tercatat:
- Semua angka valid, `zone_low` < `zone_high`, lebar zona maksimal 1× ATR 1h.
- LONG: SL ≤ `invalid_price` ≤ `zone_low`, dan `confirm_price` di antara `zone_low` dan TP. SHORT kebalikannya.
- Dihitung dari `confirm_price`: jarak SL 0,5–3× ATR 1h, dan R:R bersih minimal `min_rr` (§6).
- Candle konfirmasi selalu tutup sedikit melewati `confirm_price`, jadi angka yang diberikan ke AI sudah memuat cadangan geser 0,25× ATR untuk TP dan batas SL. Batas di kode tidak berubah.

## 5. Dari skenario ke posisi (kode, tanpa AI)

| Keadaan | Berubah saat |
|---|---|
| Menunggu | harga masuk zona → **Siap** |
| Siap | candle 15m pertama yang tutup melewati `confirm_price` (LONG di atas, SHORT di bawah) → **Masuk** |
| Menunggu atau Siap | harga menembus `invalid_price` → **Batal** |
| Menunggu atau Siap | 2 jam lewat → **Kedaluwarsa** |

- Candle yang menyentuh zona boleh sekaligus menjadi candle konfirmasi bila tutupnya melewati `confirm_price`.
- Skenario breakout memakai aturan yang sama: zona di sekitar resistance, `confirm_price` di atasnya.
- Entry selalu market di harga live, sekitar 8 detik setelah candle 15m tutup. Risk Guard memeriksa ulang semua angka di harga itu. Bila harga sudah lari terlalu jauh, R:R bersih atau jarak SL tidak lolos dan entry ditolak.
- Skenario yang ditolak saat entry selesai, tidak dicoba lagi. Begitu satu skenario masuk, skenario lain dihapus. Bila dua terpenuhi bersamaan, yang ditulis pertama yang dipakai.
- Di pergantian jam, skenario lama diperiksa dulu, baru AI diminta rencana baru.
- **Diubah 28 Des (permintaan pemilik):** skenario tetap berlaku setelah bot restart atau harga putus lebih dari 60 detik. Harga yang terlewat diperiksa dari candle 1 menit dengan aturan yang sama: zona tersentuh, batal, dan kedaluwarsa. Bila satu candle menyentuh zona dan harga batal, skenario batal.
- Candle 15m yang tutup saat bot mati diperiksa begitu harga live pertama datang, paling lambat sebelum candle berikutnya tutup, dan Risk Guard memeriksa ulang di harga itu. Konfirmasi yang lebih lama dari itu dianggap terlewat dan skenario dihapus.
- Skenario juga dihapus bila candle 1 menitnya tidak lengkap, atau bila rencananya ternyata sudah dipakai untuk entry.

## 6. Ukuran posisi dan R:R bersih

- Risiko bawaan 1% saldo per trade, diatur di Setting (`planner_risk_pct`), terpisah dari risiko akun AI. Sebelumnya direncanakan sebagai konstanta kode; dipindah atas permintaan pemilik 28 Des. Rumus ukuran posisi sama dengan akun AI, supaya R-nya sebanding. Maks leverage dan buffer likuidasi mengikuti Setting.
- R:R bersih = (jarak TP − biaya keluar masuk saat TP) ÷ (jarak SL + biaya keluar masuk saat SL), dengan fee dan slippage dari Setting. Minimal `min_rr` (sekarang 1,5). Akun AI tetap memakai R:R sebelum biaya.

## 7. Batas entry

| Batas | Nilai | Keterangan |
|---|---|---|
| Entry per hari WIB | 4 (bawaan) | Setting `planner_max_entries` |
| Rugi berturut-turut | 3 (bawaan) | Setting `planner_max_losing_streak` |
| Rugi harian | mengikuti Setting | hampir tidak tercapai dengan nilai bawaan, karena 4 entry × 1% sudah berhenti lebih dulu |
| Jeda setelah SL | tidak ada | posisi baru tetap butuh rencana baru dari AI dan konfirmasi 15m |
| Berhenti total | jumlah hasil ≤ −10R | dihitung sejak akun dibuat, tidak kembali nol saat periode baru |

Saat batas −10R tercapai, entry berhenti dan Telegram memberi tahu sekali. Mematikan dan menyalakan Setting tidak melewatinya; lanjut atau tidak diputuskan pemilik lewat perubahan kode.

Kartu Daily Brake kedua akun AI selalu tampil di Dashboard, masing-masing dengan tombol reset untuk akunnya sendiri (diubah 28 Des atas permintaan pemilik; semula satu kartu dan reset bersama). Reset tidak menyentuh berhenti total −10R. Catatan "sudah dikabarkan" disimpan per akun.

## 8. Mengelola posisi

- AI dipanggil setiap candle 15m tutup, dan lebih cepat pada dua pemicu darurat yang sudah ada: harga berbalik lebih dari 1× ATR, dan harga di 20% terakhir jarak ke SL. Jeda darurat tetap minimal 15 menit. Darurat volume tidak dipakai, karena cek 15 menit sudah mencakupnya.
- Pilihan: `HOLD`, `CLOSE_NOW`, `PARTIAL_CLOSE`, `TIGHTEN_SL`, `RELEASE_TP`, dan yang baru `ADD`. Lima yang pertama memakai aturan §2.4 dan §3 ringkasan bot. Cek 15 menit dihitung sebagai cek rutin.
- Trailing Stop 1,5× ATR digeser tiap candle 1h, dan batas lama posisi mengikuti `max_hold_hours`, sama seperti akun AI.

**Tambah posisi (`ADD`)** ditolak kecuali semua terpenuhi:
1. Posisi minimal +1R, belum pernah ditambah, dan belum pernah ditutup sebagian.
2. Besarnya setengah ukuran awal, dieksekusi market dengan fee taker dan slippage.
3. SL seluruh posisi dipindah ke yang paling dekat dengan harga di antara: SL sekarang, +0,5R, dan harga dikurangi 0,5R (SHORT kebalikannya). SL itu harus berjarak minimal 0,3× ATR dari harga.
4. Bila TP masih ada, R:R bersih bagian tambahan minimal `min_rr`. Akibatnya TP harus sekitar 0,75R lebih jauh dari harga saat menambah, jadi TP yang dekat tidak bisa ditambah.
5. Leverage gabungan tidak melebihi batas dan likuidasi tetap di luar SL.

Contoh LONG, menambah di +1R: SL ke +0,5R. Bila SL kena, bagian awal +0,5R dan tambahan 0,5 × −0,5R = −0,25R, total +0,25R sebelum biaya dan slippage. Menambah di +2R: SL ke +1,5R, total +1,25R. Tanpa syarat "harga dikurangi 0,5R", menambah di +2R dengan SL +0,5R bisa berakhir −0,25R.

**Hitungan R:** 1R selalu risiko awal trade (`risk_usdt` tidak berubah). `fill_price` menjadi rata-rata tertimbang supaya untung rugi tetap benar, dan harga masuk pertama disimpan di `base_price`. Semua batas R (+0,5R, +1R, +1,5R) dihitung dari `base_price`.

## 9. Database

Migrasi Alembic baru, dan file `database/update/` karena bot sudah di VPS:

| Perubahan | Guna |
|---|---|
| `ai_decisions.account`, bawaan `AI` | memisahkan keputusan kedua akun; baris lama otomatis `AI` |
| `trades.base_price`, `trades.added_ts`, boleh kosong | tambah posisi |
| tabel `plan_scenarios` | satu baris per skenario: keputusan asal, arah, semua level, keadaan, waktu sentuh zona, waktu dan alasan selesai, trade yang dihasilkan |

Akun `AIP` dibuat otomatis saat start. Semua query yang sekarang menganggap keputusan terakhir pasti milik akun AI (status, Proses, headline, aktivitas) disaring per akun.

## 10. Tampilan

**Dashboard**
- Pilihan akun **AI** dan **AI Perencana** di atas chart. Garis entry, SL, TP, titik keputusan, ringkasan posisi, rincian posisi, dan Daily Brake mengikuti pilihan itu.
- Pilihan awal: akun yang punya posisi; bila keduanya punya, AI Perencana; bila tidak ada, AI. Setelah pemilik memilih sendiri, pilihannya diingat di browser. Tombol akun yang punya posisi diberi tanda kecil.
- Saat AI Perencana belum punya posisi, chart menampilkan zona skenarionya dan garis konfirmasi, dengan keadaannya, misalnya "LONG, menunggu harga masuk zona".
- "Tutup posisi" juga berlaku untuk AI Perencana. Konfirmasinya menyebut nama akun, arah, dan nomor trade.
- Tabel perbandingan akun mendapat baris AI Perencana.

**Aktivitas (Dashboard) dan Aktivitas live (Proses)**
- Setiap baris menyebut akunnya. Kejadian yang tampil: rencana baru, tidak ada peluang, harga masuk zona, skenario batal atau kedaluwarsa, entry ditolak beserta alasannya, posisi dibuka, ditambah, diubah, dan ditutup.
- `KEEP` hanya muncul di Aktivitas live, supaya aktivitas Dashboard tidak penuh.

**Proses**
- Pilihan akun yang sama untuk bagian Sekarang, tahap keputusan, dan posisi. Bila akun yang tidak dipilih bermasalah, tombolnya diberi tanda peringatan.
- `ProcessLog` menyimpan satu pengecekan berjalan **per akun**, karena kedua AI bisa bekerja bersamaan dan sekarang yang terakhir menimpa yang lain. Hal yang sama berlaku untuk tanda "AI sedang menjawab".
- Tahap baru di `STAGES`: **AI Perencana** (rencana) dan **Konfirmasi 15 menit**. Tahap yang bukan milik suatu akun tidak ditampilkan di akun itu.
- Jadwal baru di `JOBS`: **AI Perencana**, tiap 15 menit, dan ikut mengorbit di ruang kontrol 3D.
- Grup aturan baru **AI Perencana** di `bot/rules.py`: semua angka di §4–§8 sebagai konstanta bernama, instruksi AI, dan kode penolakan baru.

**Audit, Performa, Setting**
- Audit: filter akun dan kategori AI Perencana; keputusan rencana menampilkan tiap skenario dan akhirnya.
- Performa: kurva dan statistik AI Perencana. Untuk akun AI dan AI Perencana ditampilkan juga R per trade bila memakai fee API MEXC (maker 0,06%, taker 0,08%), dihitung dari setiap isi dan tutup yang tercatat. "Position Manager vs hold" tetap hanya untuk akun AI.
- Setting: tombol AI Perencana.

**Telegram:** hanya order, tambah posisi, aksi posisi, penutupan, batas tercapai, dan error, dengan nama akun. Rencana dan skenario tidak dikirim, karena bisa lebih dari 24 pesan per hari.

Semua ukuran layar dicek: 1440, 1280, 393×852, 852×393, 800×1280, dan 1280×800.

## 11. Kesalahan dan pemulihan

- Panggilan AI kedua akun punya antrean sendiri, jadi satu akun tidak menunggu akun lain.
- AI gagal menjawab rencana: skenario lama tetap berlaku sampai 2 jam habis. Gagal saat mengelola posisi: posisi ditahan, SL dan TP tetap jalan.
- Candle 1m yang terlewat diputar ulang juga untuk akun ini (SL, TP, funding, batas waktu), sama seperti akun lain.
- Error di AI Perencana tidak boleh menghentikan akun lain.

## 12. Biaya AI

Perkiraan dari pemakaian Haiku sekarang (sekitar $0,0008 untuk 6.100 token) dan prompt yang lebih panjang karena candle 15m, kira-kira $0,0011 per panggilan:

| Keadaan | Panggilan per hari | Per bulan |
|---|---|---|
| Tidak pernah ada posisi | sekitar 30 | sekitar $1 |
| Selalu ada posisi | sekitar 96 | sekitar $3,2 |

Saldo NanoGPT $5 per bulan dipakai bersama akun AI dan Cashflow. Angka asli dicek setelah 2 hari jalan.

## 13. Penilaian

- Dinilai setelah 30 trade tertutup. Telegram mengingatkan sekali.
- **Diteruskan** bila rata-rata R per trade dengan fee API MEXC di atas 0 dan di atas akun AI pada rentang tanggal yang sama. 30 trade masih sedikit, jadi hasil positif berarti "lanjut sampai 60 trade", bukan "terbukti".
- **Dihentikan** bila tidak memenuhi itu, atau lebih awal saat −10R.
- Yang ikut dilihat: berapa persen skenario yang jadi entry, hasil LONG dan SHORT, hasil entry yang searah dan melawan filter tren, dan hasil trade yang ditambah.

Risiko yang sudah diketahui: jam yang dilewati filter tren, bila dimasuki dengan entry sederhana, rata-rata −0,11 sampai −0,13R di replay.

## 14. Test dan pemasangan

- Test untuk: perubahan keadaan skenario, pemeriksaan rencana, R:R bersih, `ADD` (untung rugi, R, SL, likuidasi, LONG dan SHORT), batas −10R, dua akun bekerja bersamaan, harga putus, dan restart.
- Perilaku akun AI dijaga: test yang ada tetap lolos tanpa diubah maksudnya, dan prompt akun AI sama persis dengan sebelumnya.
- Deploy dengan Setting mati, cek akun lain normal, lalu pemilik menyalakan AI Perencana.
- Rollback: matikan di Setting. Posisi yang terbuka tetap dijaga atau ditutup manual.

## 15. Diserahkan ke pembuat

Susunan file, cara berbagi kode antara kedua akun AI, kalimat prompt (dengan isi §4 dan §8), dan bentuk pilihan akun di layar, selama mengikuti gaya aplikasi yang ada.

## 16. Keputusan yang saya isi sendiri

Belum pernah dibahas dengan pemilik, silakan dikoreksi: Setting bawaan mati, tanpa jeda setelah SL, skenario berlaku 2 jam, rencana baru saat gerak 1× ATR, berhenti total otomatis di −10R, SL saat menambah posisi yang lebih ketat dari usulan awal, dan rencana tidak dikirim ke Telegram.
