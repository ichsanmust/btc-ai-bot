# Changelog

Ringkasan semua perubahan bot, terbaru di atas. Satu baris per perubahan; detail ada di file yang ditautkan.

- **Bug fix**: detail lengkap (gejala, akar masalah, perbaikan, dampak, rollback) di [`docs/superpowers/fixes/`](superpowers/fixes/).
- **Fitur besar**: desain dan rencananya di [`docs/superpowers/specs/`](superpowers/specs/) dan [`plans/`](superpowers/plans/).
- Status semuanya ada di [`docs/superpowers/README.md`](superpowers/README.md).

## Cara menulis entri

Setiap tanggal punya kelompok **Perbaikan bug**, **Fitur**, dan **Dokumen** (yang kosong tidak ditulis). Format satu baris:

```
- `<hash>` <apa yang berubah, dari sisi perilaku bot>. Detail: <link>. Deploy: <belum | lokal sejak ... | VPS sejak ...>
```

- Kolom Deploy hanya untuk perubahan kode, dan diperbarui saat perubahan aktif di lokal atau VPS.
- Rollback perubahan apa pun: `git revert <hash>`, lalu restart bot.

Mencari kapan suatu file berubah:

```bash
git log --oneline -- bot/risk_guard.py
```

---

## 2027-01-02

### Perbaikan bug

- `67f7d91`, `3a7e73a`, `0baa5e9` SL dan TP yang tersentuh saat database gagal diperiksa ulang dari candle 1 menit. T1 dan T1-LONG tidak masuk lagi di level yang sama setelah restart. "R jika ditahan" keluar di harga pembukaan bila melompati SL, dan disimpan per trade. Cek lonjakan meminta ulang candle yang terlambat. Detail: [harga-gagal-diproses](superpowers/fixes/2027-01-02-harga-gagal-diproses.md). Deploy: VPS sejak 2027-01-02 08:27 WIB
- `67f7d91` Pesan Telegram yang gagal terkirim dicoba lagi sampai 24 jam, tidak langsung dibuang. Setelah koneksi habis waktu, pesan bisa sampai dua kali. Detail: [harga-gagal-diproses](superpowers/fixes/2027-01-02-harga-gagal-diproses.md). Deploy: VPS sejak 2027-01-02 08:27 WIB
- `00ea261` Halaman Proses lebih cepat saat pertama dibuka: satu permintaan, bukan tiga, dan gambar 3D diunduh bersamaan dengan data. Di simulasi laptop, isi tampil dalam 423 ms (dulu 588 ms). Deploy: VPS sejak 2027-01-02 08:27 WIB
- `8beb00c`, `3a7e73a` Query besar halaman web jalan di thread lain, paling banyak 5 bersamaan, jadi tidak menahan pemrosesan harga. Database mendapat empat indeks (migrasi 0009, `database/update/2027-01-02_0802_indeks_web.sql`). `/api/markers` yang tidak dipakai dihapus. Semua test bisa dijalankan sekitar 1 menit dengan `scripts/test.py`, juga di CI. Deploy: VPS sejak 2027-01-02 08:27 WIB
- `a530517`, `b140840` Bot tidak lagi ketinggalan harga saat pasar ramai: posisi aktif disimpan di memori, jadi database tidak dibaca di setiap transaksi MEXC. Harga yang telat lebih dari 15 detik dikenali: keputusan menunggu, SL dan TP tetap diperiksa. Telegram membedakan telat dan putus, tanpa bolak-balik. Detail: [harga-telat-saat-ramai](superpowers/fixes/2027-01-02-harga-telat-saat-ramai.md). Deploy: VPS sejak 2027-01-02 07:38 WIB
- `778b910` SL yang berakhir untung ditulis "SL untung" pada data trade terakhir untuk AI, tidak lagi "SL" saja. AI Perencana pernah mengira trade #42 (+1,47R) rugi lalu menghapus skenario SHORT. Berlaku untuk akun AI dan AI Perencana, tanpa replay; aturan dan instruksi prompt tidak berubah. Detail: [label-sl-untung](superpowers/fixes/2027-01-02-label-sl-untung.md). Deploy: VPS sejak 2027-01-02 05:06 WIB

### Fitur

- `119a125`, `6a4a34b` Akun paper baru **Lonjakan** (`SPK`): ikut lonjakan dan ikut tembus volume kuat pindah dari AI Perencana ke akun sendiri, dengan saldo, Daily Brake, versi, rapor, dan Setting sendiri. AI Perencana sekarang tetap membuat dan memasuki skenario selama posisi lonjakan terbuka. Syarat masuk, SL, dan trailing tidak berubah. Bawaan mati; posisi lonjakan lama di AI Perencana tetap dijaga sampai selesai. Detail: [design](superpowers/specs/2027-01-02-akun-lonjakan-design.md). Deploy: VPS sejak 2027-01-02 06:06 WIB
- `119a125` Batas risiko gabungan AI Perencana dan Lonjakan 1,5% (Setting → Risiko): posisi kedua dikecilkan, ditolak bila sisanya di bawah 0,1% (`combined_risk`). Satu candle tidak membeli gerak yang sama di dua akun (`spike_same_candle`). Detail: [design §4](superpowers/specs/2027-01-02-akun-lonjakan-design.md). Deploy: VPS sejak 2027-01-02 06:06 WIB
- `119a125` Berhenti total −10R di AI Perencana dihapus: Telegram mengabarkan sekali per versi dan per akun, entry hanya ditahan Daily Brake. Deploy: VPS sejak 2027-01-02 06:06 WIB
- `b628ef2` Bagian **Rally dan crash** di Performa juga ada untuk akun Lonjakan: gerak yang tertangkap dengan nomor trade dan hasilnya, atau sebab terlewat dan ditolak, per versi. Dihitung sejak akunnya dinyalakan. Hanya pencatatan dan tampilan; database bertambah satu kolom (`report_moves.account`). Detail: [design §5](superpowers/specs/2027-01-02-akun-lonjakan-design.md). Deploy: VPS sejak 2027-01-02 06:06 WIB
- `0ffdf55` Daftar rally dan crash di Performa AI Perencana hanya menghitung posisi AI Perencana sendiri. Gerak yang hanya ditangkap Lonjakan tampil terlewat atau ditolak di sana, dan tertangkap di daftar Lonjakan. Hanya rapor; trading dan data lama tidak berubah. Detail: [design §5](superpowers/specs/2027-01-02-akun-lonjakan-design.md). Deploy: VPS sejak 2027-01-02 06:17 WIB

### Dokumen

- Pemeriksaan bug kedua dicatat di [`bug.md`](../bug.md): 10 temuan logika dan 7 temuan backend, termasuk pesan "data harga putus" 2 Jan 07.14.
- Rancangan akun Lonjakan terpisah dari AI Perencana, disetujui 2 Jan 2027. Detail: [design](superpowers/specs/2027-01-02-akun-lonjakan-design.md)

## 2027-01-01

### Fitur

- `b5cb06e` Rapor keputusan di Performa dihitung per versi AI Perencana: yang tampil versi sekarang, versi lama bisa dipilih. Skenario ikut versi yang menulisnya. Hanya tampilan, trading dan database tidak berubah. Detail: [design](superpowers/specs/2027-01-01-versi-baru-perencana-design.md). Deploy: VPS sejak 2027-01-01 12:19
- `878a4cf` AI Perencana langsung ikut saat candle 15 menit menembus rentang 24 jam dengan volume 1 jam minimal 2,5× rata-rata 7 hari (kategori `VOLUME`, tanpa AI, SL dan trailing sama dengan ikut lonjakan), dan skenario AI yang menembus rentang itu dengan volume lemah ditolak (`breakout_weak_volume`). Uji resmi: OOS PF 1,36, +0,199R per trade; dengan fee API MEXC PF 1,16, +0,097R. Detail: [spec tembus volume](superpowers/specs/2027-01-01-tembus-volume-design.md). Deploy: VPS sejak 2027-01-01 12:05
- `ccae682` AI Perencana menerima ringkasan volume dibanding 7 hari, delta (CVD) dari spot Binance, dan DSS Bressert sebagai latar; akun AI tidak menerimanya. Semua prompt diminta mengutip angka persis dari data dan mengecek ulang sisi dan jarak level sebelum menjawab, tanpa replay. Detail: [spec §4.3 dan §4.5](superpowers/specs/2027-01-01-tembus-volume-design.md). Deploy: VPS sejak 2027-01-01 12:05
- `b250fe1`, `ae72cf3` Alamat Binance bisa diganti di Setting → Telegram, MEXC & Binance, langsung berlaku tanpa restart; tes koneksinya ditambahkan ke panduan deploy. Deploy: VPS sejak 2027-01-01 12:05
- `4f6e8f1`, `ae72cf3` Tombol **Mulai periode baru** di Setting memulai keempat akun bersama: posisi ditutup di harga live, order dibatalkan, skenario dan re-entry dihapus, saldo dan Daily Brake kembali ke awal, dan versi baru AI Perencana dimulai bila versi yang berjalan sudah punya trade. Sebelumnya tombol ini ditolak selama masih ada posisi. Detail: [spec §5](superpowers/specs/2027-01-01-tembus-volume-design.md). Deploy: VPS sejak 2027-01-01 12:05
- `9f5bbd7`, `2f5b7b1` Keempat prompt AI dibuka dengan peran trader atau analis trading profesional berpengalaman yang disiplin menjaga risiko, dan kata "paper" dihapus. Berlaku untuk akun AI dan AI Perencana, tanpa replay; aturan dan format jawaban tidak berubah. Detail: [spec tembus volume §4.4](superpowers/specs/2027-01-01-tembus-volume-design.md). Deploy: VPS sejak 2027-01-01 12:05
- `f9ce59c` Tombol **Mulai versi baru** untuk AI Perencana di Setting: berhenti total −10R dan rapornya dihitung lagi dari nol, trade lama tetap tersimpan, dan Performa menampilkan hasil per versi. Saldo, Daily Brake, dan akun lain tidak berubah. Detail: [versi baru](superpowers/specs/2027-01-01-versi-baru-perencana-design.md). Deploy: VPS sejak 2027-01-01 11:04 WIB

## 2026-12-31

### Perbaikan bug

- `3b628f5` SL kunci untung dari AI yang terlalu dekat dengan harga digeser ke jarak minimal 0,3× ATR selama masih mengunci untung, tidak lagi ditolak. Berlaku untuk akun AI dan AI Perencana. Trade #31 kehilangan kunci untung +0,9R karena kurang 9 USDT. Detail: [kunci-untung-terlalu-dekat](superpowers/fixes/2026-12-31-kunci-untung-terlalu-dekat.md). Deploy: VPS sejak 2026-12-31 09:22 WIB

### Fitur

- `ee410b6` AI Perencana berbalik arah saat lonjakan: bila posisinya melawan lonjakan yang baru terdeteksi, posisi itu ditutup lalu bot langsung masuk searah lonjakan. Posisi yang searah dibiarkan, dan bila batas harian sudah habis posisi lama tetap dikelola. Detail: [ikut-lonjakan](superpowers/specs/2026-12-31-ikut-lonjakan-design.md). Deploy: VPS sejak 2026-12-31 10:04 WIB
- `2ee2523` AI Perencana langsung ikut lonjakan harga: begitu rally atau crash besar terdeteksi, kode masuk market searah lonjakan tanpa bertanya ke AI, tanpa TP, dan keluar lewat trailing stop longgar (SL awal 2× ATR, jarak trailing 4× ATR, maksimal 72 jam). Batas harian dan berhenti total −10R tetap berlaku, dan hasilnya tampil terpisah dari skenario AI. Detail: [ikut-lonjakan](superpowers/specs/2026-12-31-ikut-lonjakan-design.md). Deploy: VPS sejak 2026-12-31 09:49 WIB
- `4174f7f` AI Perencana tidak masuk melawan lonjakan harga selama 4 jam: SHORT ditolak setelah lonjakan naik, LONG setelah lonjakan turun. Diperiksa saat rencana ditulis dan sebelum candle konfirmasi dibaca. Detail: [larangan-lawan-lonjakan](superpowers/specs/2026-12-31-larangan-lawan-lonjakan-design.md). Deploy: VPS sejak 2026-12-31 09:49 WIB

## 2026-12-30

### Fitur

- `3c6a890` AI Perencana: saat menulis rencana, AI melihat letak harga di rentang 24 jam dan hasil trade terakhir per arah beserta letak masuknya. Untuk SHORT di dekat dasar atau LONG di dekat puncak, AI diminta menyebut apa yang mendukung geraknya berlanjut, memasang zona lebih jauh, atau tidak membuat rencana; kode tidak menolaknya, dan breakout tetap boleh. Halaman Performa memisahkan trade dengan instruksi baru. Belum diuji replay. Detail: [design](superpowers/specs/2026-12-30-konteks-rentang-aip-design.md). Deploy: VPS sejak 2026-12-30 16:29 WIB
- `e875a57` Halaman Audit: daftar trade tampil 20 per halaman dengan nomor halaman dan jumlah trade, menggantikan tombol "Muat lebih lama". Di laptop, kolom Hasil tidak lagi terpotong. Deploy: VPS sejak 2026-12-30 16:29 WIB

## 2026-12-29

### Perbaikan bug

- `d29e06e`..`005aa67` Saat WebSocket MEXC putus dan harga datang dari REST, sentuhan singkat ke SL dan TP sekarang diperiksa dari candle 1 menit. Berlaku untuk semua akun. Detail: [celah-websocket-putus](superpowers/fixes/2026-12-29-celah-websocket-putus.md). Deploy: VPS 29 Des 16:24
- `8a3c4ae`, `8ef99f2` SL, TP, dan entry diperiksa pada setiap transaksi MEXC, bukan hanya harga ticker tiap 2–4 detik, sehingga sentuhan singkat tidak lagi terlewat (trade #24). Berlaku untuk semua akun; re-entry akun AI paling cepat 3 detik setelah SL. Detail: [tp-sl-sumbu-terlewat](superpowers/fixes/2026-12-29-tp-sl-sumbu-terlewat.md). Deploy: VPS 29 Des 16:05
- `2ffcd49` Bot menunggu jawaban AI sampai 120 detik (sebelumnya 60) kecuali thinking dimatikan, supaya rencana AI Perencana tidak gagal saat Haiku berpikir lama. Detail: [batas-tunggu-ai](superpowers/fixes/2026-12-29-batas-tunggu-ai.md). Deploy: VPS 29 Des 09:24

### Fitur

- `6c80004`..`c6afa69` Halaman Performa: Rapor keputusan untuk AI Perencana. Skenario yang masuk dibandingkan dengan yang ditolak atau batal dan dengan aturan tanpa AI, dan setiap rally atau crash dicatat tertangkap, salah arah, ditolak, atau terlewat. Dihitung tiap jam ke dua tabel baru (migrasi `0007`). Trading tidak berubah. Detail: [design](superpowers/specs/2026-12-29-rapor-keputusan-design.md). Deploy: VPS 29 Des 19:30
- `a21741b` Halaman Performa: "Progres kriteria evaluasi" menjadi Rapor untuk akun AI dan AI Perencana. Yang dinilai rata-rata R dengan fee API MEXC, dan AI Perencana juga harus lebih baik dari akun AI di tanggal yang sama. T1 dan T1-LONG hanya pembanding, bukan syarat lagi. Trading tidak berubah. Deploy: VPS 29 Des 19:04
- `a37fbc9` Menu Proses: tombol "Nama" di Ruang kontrol untuk menampilkan atau menyembunyikan nama di samping bulatan. Bawaan mati dan pilihannya diingat di browser itu; keterangan warna di bawah gambar tetap tampil (hanya tampilan, perilaku bot tidak berubah). Deploy: VPS 29 Des 08:04

## 2026-12-28

### Perbaikan bug

- `d1adbf9` Penanda dan kotak SL/TP di chart langsung ikut bergerak saat skala harga digeser. Detail: [penanda-ikut-skala](superpowers/fixes/2026-12-28-penanda-ikut-skala.md). Deploy: VPS 28 Des 20:09
- `3b16f7c` Bot tidak lagi bisa macet saat dihentikan bila tugas latar selesai tepat di saat itu. Detail: [cek-jam-setelah-restart](superpowers/fixes/2026-12-28-cek-jam-setelah-restart.md). Deploy: VPS 28 Des 18:39
- `ebaae59`, `3b16f7c` Cek per jam yang terlewat karena bot dimulai ulang tepat di pergantian jam sekarang disusulkan begitu harga live datang, paling lama 15 menit setelah jamnya: Trailing Stop, penilaian posisi, dan pencarian entry akun AI. Detail: [cek-jam-setelah-restart](superpowers/fixes/2026-12-28-cek-jam-setelah-restart.md). Deploy: VPS 28 Des 18:39
- `f50234c`..`01ff505` SL dan TP yang tersentuh saat harga putus tidak terlewat lagi: candle 1 menit di jeda itu diputar ulang begitu harga kembali, juga bila pemeriksaan saat start gagal. Telegram yang lambat tidak lagi menahan cek SL, `CLOSE_NOW` tidak gugur karena isian `reverse`, dan cek AI yang gagal karena data tercatat di Audit dan dikabarkan. Entry yang ditanyakan sebelum harga putus dibatalkan. Strategi dan prompt tidak berubah. Detail: [celah-harga-dan-cek-ai](superpowers/fixes/2026-12-28-celah-harga-dan-cek-ai.md). Deploy: VPS sejak 28 Des 05:46
- `bb8fc21` Entry Agent tidak lagi menolak karena menilai tren harian berbeda dari kode: prompt kini membandingkan candle harian terakhir dengan 2 hari sebelumnya, sama seperti filter tren. Sebelumnya Haiku menjawab "tidak masuk" 18 dari 18 kali. AI kemungkinan lebih sering masuk; tidak diuji replay (keputusan pemilik). Detail: [tren-harian-prompt](superpowers/fixes/2026-12-28-tren-harian-prompt.md). Deploy: VPS sejak 28 Des 05:04
- `26aacbd`..`0e1907e` Login dikunci per alamat IP, bukan per akun, sehingga orang lain tidak bisa mengunci pemilik dan jawabannya tidak membocorkan username. Data live berhenti paling lama 5 detik setelah logout, ganti password, atau sesi habis. Tidak memengaruhi trading. Detail: [login-dan-websocket](superpowers/fixes/2026-12-28-login-dan-websocket.md). Deploy: VPS sejak 28 Des 05:46
- `adf7230`, `f7ea114` Hitungan paper lebih jujur: funding yang jatuh saat bot mati ikut dicatat, exit pemulihan memakai harga pembukaan bila lebih buruk dari SL, dan "R jika ditahan" menghitung funding. Position Manager tidak lagi dipanggil karena harga sebelum posisi terisi, atau dua kali di pergantian jam. AI yang gagal ditanya lagi setelah 5 detik, dan Telegram memberi tahu saat AI pulih. Aturan entry, SL, dan TP tidak berubah. Detail: [catatan](superpowers/fixes/2026-12-28-funding-dan-hitungan.md). Deploy: VPS sejak 28 Des 06:47
- `ea4d390` dan perbaikan reviewnya: **perilaku AI berubah, belum diuji replay.** SL yang berakhir untung tidak memicu cooldown, dan SL yang sudah digeser melewati harga masuk tidak memicu entry ulang. AI melihat harga awal minggu dan sesi New York kemarin tanpa kosong di hari Senin, serta EMA dari 800 candle (sebelumnya 260). Darurat volume hanya bila harga melawan posisi. Detail: [catatan](superpowers/fixes/2026-12-28-perilaku-ai.md). Deploy: VPS sejak 28 Des 06:47
- `0bbb3e7` Keamanan dan kestabilan web (perilaku trading tidak berubah): header keamanan (CSP, HSTS, anti-iframe), cookie login aman secara bawaan (`COOKIE_SECURE=false` hanya untuk lokal), versi library dikunci dan dites otomatis di GitHub, Performa tidak lagi memuat semua prompt, dan browser yang lambat kehilangan harga lama dulu, bukan perubahan posisi. Deploy: VPS sejak 28 Des 06:47

### Fitur

- `3b16f7c` Audit: peninjauan yang mempertahankan rencana AI Perencana kini berstatus "Diteruskan", dengan jam rencana yang dipakai, bukan "Tanpa trade". Deploy: VPS 28 Des 18:39
- `2dd41d7`, `5cc9bb7` Skenario AI Perencana tetap berlaku setelah bot dimulai ulang atau harga putus. Menit yang terlewat diperiksa dari candle 1 menit, dan candle 15 menit yang tutup saat restart langsung disusulkan begitu ada harga live. Skenario dihapus hanya bila konfirmasinya sudah lama terlewat, candle-nya tidak lengkap, atau rencananya sudah dipakai entry. Tidak diuji replay. Detail: [spec](superpowers/specs/2026-12-28-ai-perencana-design.md). Deploy: VPS 28 Des 18:22
- `f9f4c85` Performa: Position Manager vs tahan, progres evaluasi, dan biaya LLM bisa dilihat untuk AI atau AI Perencana. "R jika ditahan" menghitung posisi awal saja, tanpa tambahan. Deploy: VPS 28 Des 18:22
- `8964daa` Semua halaman lebih cepat dimuat: data utama diambil tanpa menunggu menu, candle untuk perubahan 24 jam cukup 25, data Proses tidak diambil dua kali, dan pilihan Jeda gambar diingat sehingga pustaka 3D tidak diunduh. Deploy: VPS 28 Des 18:22
- `2a172cf..36e81a9` Audit menampilkan nasib rencana AI Perencana di kolom Status: Menunggu, Jadi posisi (dengan nomor trade), atau Berakhir beserta alasannya. Sebelumnya selalu "Diterima", yang hanya berarti jawaban AI lolos aturan. Perilaku trading tidak berubah. Deploy: VPS 28 Des 16:50
- `65094cd` Dashboard selalu menampilkan dua kartu Daily Brake, untuk akun AI dan AI Perencana, masing-masing dengan tombol reset sendiri. Reset satu akun tidak lagi mengubah akun yang lain; "Mulai periode baru" tetap me-reset keduanya. Berhenti total −10R tidak ikut di-reset. Tidak ada perubahan tabel. Deploy: VPS 28 Des 15:18
- `45d8b6b..45c826c`: akun paper keempat **AI Perencana**, bawaan mati (dinyalakan di Setting) dan **belum diuji replay**. AI menulis 1–2 skenario (zona, konfirmasi, SL, TP, harga batal), kode masuk saat candle 15 menit mengonfirmasi, lalu posisi dicek tiap 15 menit dan bisa ditambah sekali bila sudah untung 1R. Risiko, maks entry, dan maks rugi berturut punya isian sendiri di Setting; berhenti total −10R tetap di kode. Tampil di Dashboard, Aktivitas live, Proses, Audit, dan Performa. Akun AI, T1, dan T1-LONG tidak berubah; kuota AI bertambah sampai 96 panggilan per hari. Ada perubahan database: `2026-12-28_1422_ai_perencana.sql`. Detail: [desain](superpowers/specs/2026-12-28-ai-perencana-design.md). Deploy: VPS 28 Des 15:04, bawaan mati
- `68f9a4a`..`cf3495a` `python -m bot.backtest trend-daily`: uji tren harian gabungan (breakout 20/50/100 hari) tanpa AI, varian LONG dan LONG+SHORT, data 2017 – Nov 2026. Keduanya tidak lolos. Riset saja, bot live tidak berubah. Detail: [desain dan hasil](superpowers/specs/2026-12-28-backtest-tren-harian-design.md). Deploy: tidak perlu
- `7a13d7b` Tampilan dirapikan (perilaku bot tidak berubah): aktivitas menyebut akun dan nomor trade dan bisa dibuka ke Audit; Dashboard memberi tahu bila data gagal dimuat, sejak jam berapa, dengan tombol "Coba lagi"; Audit punya "Muat lebih lama", prompt dan jawaban AI lengkap, dan menyembunyikan jam yang dilewati filter tren; Performa punya grafik saldo per akun dan menulis "data belum cukup" sebelum AI dan T1 masing-masing punya 20 trade; istilah disamakan di semua halaman. Deploy: VPS sejak 28 Des 06:47
- `0a81400` Dashboard punya tombol "Tutup posisi" dan "Batalkan order" untuk akun AI, dengan konfirmasi. Ditutup di harga pasar dengan fee dan slippage biasa, tercatat "Ditutup manual", tidak memicu cooldown atau entry ulang, dan ikut hitungan Daily Brake. Akun T1 dan T1-LONG tidak bisa diubah supaya tetap murni sebagai pembanding. Deploy: VPS sejak 28 Des 06:47
- `37ebd52` Pemantau terpisah `btc-ai-bot-watch`: Telegram bila bot tidak sehat 3 menit berturut-turut, dan sekali lagi saat normal. Perlu dipasang sekali di VPS. Detail: [panduan](deploy-vps-existing.md). Deploy: kode di VPS sejak 28 Des 06:47, layanan terpasang 28 Des 15:04

### Dokumen

- Daftar temuan pemeriksaan 28 Des beserta statusnya (aktif di VPS, di `main`, atau sengaja belum) ditulis di [`bug.md`](../bug.md).
- Aturan kerja: sebelum deploy, pemilik ditanya dulu mau memakai Prompt 2 sendiri atau Claude yang deploy, dan membaca data di VPS juga selalu ditanya dulu. Detail: [`CLAUDE.md`](../CLAUDE.md).

### Dokumen

- `af749df` Temuan pemeriksaan bot dicatat di [`bug.md`](../bug.md): masalah logika, keamanan, dan tampilan beserta urutan perbaikan dan saran peningkatan. Belum ada kode yang diubah.

## 2026-12-27

### Fitur

- `3922b0d`..`5f17932` Menu **Proses**: ruang kontrol 3D dengan jadwal bot yang mengorbit AI, keadaan bot sekarang, linimasa aktivitas live, tahap keputusan, dan jadwal. Semua aturan tampil dengan nilai, penjelasan, dan cara mengubahnya (Setting atau kode), dan perubahannya tercatat otomatis. Hanya membaca: keputusan trading, prompt, dan nilai aturan tidak berubah. Aktivitas disimpan di memori, jadi mulai kosong setelah restart. Tidak ada tabel baru; catatan aturan disimpan di `bot_state`. Detail: [spec](superpowers/specs/2026-12-27-menu-proses-design.md). Deploy: VPS sejak 27 Des 12:20
- `8100b38` Menu Proses diperjelas (hanya tampilan, perilaku bot tidak berubah): tiap jadwal di Ruang kontrol punya warna sendiri di bulatan, garis orbit, dan keterangan, dengan nama di sebelah bulatannya. Tombol "Jeda" di Aktivitas live menjadi "Tahan daftar", dan "tidak masuk posisi" atau tren tidak searah berwarna abu-abu, bukan merah. Gambar langsung digambar ulang saat halaman terlihat lagi. Deploy: VPS sejak 27 Des 12:20
- `3116851` Menu Proses: jam selalu ditulis dengan tanggalnya (misalnya 27 Des 12:09), dan bagian Aturan diringkas menjadi satu baris nama dan nilai per aturan. Penjelasan, cara mengubah, dan perubahan terakhir terbuka saat baris diketuk; aturan dipisah menjadi "Bisa diubah di Setting" dan "Hanya lewat kode", dan hanya satu kelompok terbuka sekaligus (hanya tampilan, isi dan nilai aturan tidak berubah). Deploy: VPS sejak 27 Des 12:20
- `ab0d5e3` Menu Proses: jadwal "Pengecekan AI per jam" bernama "AI" saja, di Jadwal, Ruang kontrol, dan Aktivitas live (hanya nama, jadwalnya tetap tiap jam). Deploy: VPS sejak 27 Des 12:20

### Dokumen

- Setting live yang diubah pemilik dicatat di [`ringkasan-bot.md`](ringkasan-bot.md): model AI menjadi Claude Haiku 5.5 (27 Des 10:19 WIB) dan risiko per trade 1% (sebelumnya 3%). Pemicu darurat volume 5 menit, yang sudah lama ada di kode, ikut ditulis.
- `CLAUDE.md`: aturan, angka, pekerjaan berkala, dan tahap keputusan baru wajib didaftarkan supaya muncul di menu Proses.
- Desain dan rencana menu Proses ditulis. Detail: [spec](superpowers/specs/2026-12-27-menu-proses-design.md), [plan](superpowers/plans/2026-12-27-menu-proses.md).

## 2026-12-26

### Perbaikan bug

- `22c6cae` Halaman web di tablet selebar 800px tidak lagi melebar ke samping; header dirapatkan (hanya tampilan, perilaku bot tidak berubah). Deploy: lokal sejak 26 Des 09:32; VPS sejak 2026-12-26

### Fitur

- `b87383a` Balik arah (FLIP) dimatikan: bila Position Manager menutup posisi dan mengusulkan `reverse`, posisi tetap ditutup tetapi order arah sebaliknya tidak dibuka. Baris FLIP di Performa dan filter Audit dihapus. Belum pernah terpakai: 0 usulan di live dan di 529 jawaban tutup posisi replay. Prompt AI tidak berubah. Detail: [`bot/engine/ai_runner.py`](../bot/engine/ai_runner.py). Deploy: VPS sejak 2026-12-26
- `03a48a1` Setiap pesan Telegram diawali judul **BTC AI Bot**, karena bot Telegram dipakai bersama BTC Crypto Trade and Investment. Nomor trade pindah ke depan ("AI LONG #7: kena TP"), rincian satu info per baris, dan T1-LONG tidak lagi tertulis "T1-LONG LONG". Feed aktivitas Dashboard ikut memakai susunan baris yang sama, tanpa judul (hanya teks, perilaku bot tidak berubah). Deploy: lokal sejak 26 Des 10:20; VPS sejak 2026-12-26
- `1de95b9` Tampilan iPhone 15 Pro dan Legion Tab Gen 3 dirapikan: tombol 32-36px dengan area sentuh 44px, ikon di menu bawah, filter dan daftar trade Audit lebih ringkas, tabel Performa sejajar di HP, isian Setting dua kolom, dan koneksi AI jadi satu kartu; kode seperti NO_TRADE dan AI_CLOSE di Audit ditulis dalam kalimat biasa (hanya tampilan). Deploy: lokal sejak 26 Des 09:47; VPS sejak 2026-12-26
- `03329f9` Dashboard disusun ulang: harga dan posisi AI (R berjalan, perkiraan USDT, letak harga di antara SL dan TP) paling atas; status cukup satu baris dan menjadi kotak merah saat ada masalah; akun AI, T1 Baseline, dan T1-LONG digabung dalam satu tabel perbandingan; aktivitas ditulis dalam kalimat biasa (hanya tampilan, perilaku bot tidak berubah). Deploy: lokal sejak 26 Des 09:47; VPS sejak 2026-12-26
- `22c6cae` Tampilan web memakai aksen oranye Bitcoin di atas hitam pekat; hijau dan merah khusus untung/rugi, TP/SL, dan status. Titik di chart dibedakan lewat bentuk: lingkaran entry, wajik Position Manager (terisi = posisi diubah), kotak keluar. Garis warna-warni, label huruf besar, dan animasi berpendar dihapus; kontras teks minimal 4,5:1 dan dijaga test (hanya tampilan, perilaku bot tidak berubah). Deploy: lokal sejak 26 Des 09:32; VPS sejak 2026-12-26

### Dokumen

- Empat syarat Risk Guard sebelum uang asli dicatat (biaya masuk hitungan risiko, batas penurunan total, batas rugi harian, sisa margin); perilaku bot tidak berubah. Detail: [`ringkasan-bot.md`](ringkasan-bot.md) §8.
- Ide REENTRY menunggu konfirmasi candle 15 menit dicatat; perilaku bot tidak berubah. Usulan akun paper terpisah ditulis, tetapi cek cepat tanpa AI tidak lolos (−0,48R di 22 kasus replay, −0,09R di 1.601 kasus 2020–2025), jadi disarankan batal. Detail: [`ringkasan-bot.md`](ringkasan-bot.md) §9.4, [spec](superpowers/specs/2026-12-26-paper-reentry-design.md).
- Bot aktif di VPS sejak 2026-12-26 (commit `fe939a0`), dengan data pindahan dari lokal termasuk 2 posisi paper terbuka. Data di VPS sekarang yang utama, jadi perubahan database wajib lewat `database/update/`.
- Panduan VPS: alamat bot menjadi `btc-ai-bot.<IP_VPS>.sslip.io` (IP lama diganti `<IP_VPS>`), berdampingan dengan Cashflow di alamat utama. `data/llm.key` tidak lagi wajib dikirim; tanpa file itu API key AI diisi ulang di Setting. Detail: [`deploy-vps-existing.md`](deploy-vps-existing.md)

## 2026-12-25

### Perbaikan bug

- `70fa839` Perintah baru `scripts/db.py restore` memulihkan backup lama dengan aman (isi sekarang disimpan dulu), dan blok update di panduan VPS berhenti bila backup gagal. Detail: [catatan](superpowers/fixes/2026-12-25-restore-dan-update-aman.md). Deploy: lokal sejak 2026-12-25; VPS sejak 2026-12-26
- `cd780e8` Dashboard: kartu Posisi AI tidak lagi menampilkan tulisan "null" saat order limit AI menunggu fill atau alasan entry kosong (hanya tampilan, perilaku bot tidak berubah). Deploy: lokal sejak 25 Des; VPS sejak 2026-12-26
- `0ff108c` Halaman Setting di HP: bar Simpan tidak lagi menutupi baris terakhir form (hanya tampilan, perilaku bot tidak berubah). Deploy: lokal sejak 25 Des 06:02; VPS sejak 2026-12-26

### Fitur

- `d1b85b6` Chart Dashboard dan Audit: tombol Sembunyikan/Tampilkan titik diganti ikon mata, dicoret saat titik tersembunyi (hanya tampilan). Deploy: lokal sejak 25 Des 09:20; VPS sejak 2026-12-26
- `beafde0` Kartu posisi Dashboard menampilkan margin serta perkiraan hasil USDT di SL terkini dan di TP (harga live kalau TP dilepas); Audit menampilkan harga keluar, leverage, size, dan margin tiap trade (hanya tampilan, perilaku bot tidak berubah). Deploy: lokal sejak 25 Des 09:12; VPS sejak 2026-12-26
- `ae27091` Pesan Telegram dirapikan: baris pertama (tebal) berisi akun, arah, kejadian, dan harga atau hasil; label [PAPER] dan kode internal dihapus; pesan di atas 4.096 karakter dipotong supaya tetap terkirim. Feed aktivitas Dashboard ikut memakai teks ini. Logika trading dan syarat pengiriman tidak berubah. Detail: [`bot/notifier.py`](../bot/notifier.py). Deploy: lokal sejak 25 Des 09:12; VPS sejak 2026-12-26
- `490bffd` Halaman Setting: ikon i di setiap isian (termasuk form koneksi AI dan ganti password); arahkan mouse atau klik untuk membaca maksud isian itu (hanya tampilan, perilaku bot tidak berubah). Deploy: lokal sejak 25 Des 08:51; VPS sejak 2026-12-26
- `77b9de0` Persiapan VPS: `scripts/db.py` (backup, file update bertanggal, status, apply), folder `database/`, prompt untuk agent VPS (deploy pertama dan update rutin), dan aturan lokal atau VPS di `CLAUDE.md`. Panduan deploy mendukung impor database dari Mac, dan file backup harian hanya bisa dibaca root. Detail: [`database/README.md`](../database/README.md), [`prompt-agent-vps.md`](prompt-agent-vps.md). Deploy: tidak mengubah bot yang jalan; VPS sejak 2026-12-26
- `88235ed` Halaman Setting: toggle Hapus token tersimpan dan Hapus chat ID tersimpan di grup Telegram & MEXC, berlaku saat Simpan tanpa restart. Tanpa salah satunya, bot tidak mengirim notifikasi Telegram. Detail: [`bot/env_settings.py`](../bot/env_settings.py). Deploy: lokal sejak 25 Des 08:05; VPS sejak 2026-12-26
- `f29c6e1` Chart Dashboard dan Audit: tombol Sembunyikan/Tampilkan titik di legenda untuk titik aktivitas Entry Agent, Position Manager, dan Exit; pilihan diingat di browser dan berlaku di kedua halaman (hanya tampilan). Deploy: lokal sejak 25 Des 07:59; VPS sejak 2026-12-26
- `e6e1801` Halaman Setting: kartu Koneksi AI di kanan hanya menampilkan koneksi yang dipakai dan tombol Tes; tambah, pakai, ubah, dan hapus koneksi pindah ke tabel terlipat Kelola koneksi AI di Pengaturan bot (hanya tampilan). Deploy: lokal sejak 25 Des 07:51; VPS sejak 2026-12-26
- `b7ee742..43626e3` Koneksi AI dikelola di halaman Setting: simpan beberapa koneksi (nama, tipe OpenAI-compatible atau Anthropic, URL, model, thinking, API key), pilih satu yang dipakai, berlaku di panggilan AI berikutnya tanpa restart. API key terenkripsi di database, kuncinya di `data/llm.key`. Setelan LLM di `.env` disalin otomatis menjadi koneksi pertama saat start pertama, dengan permintaan ke NanoGPT yang sama persis. Replay memakai koneksi aktif atau `--connection`. Butuh `pip install -r requirements.txt` sebelum restart. Detail: [`bot/llm_connections.py`](../bot/llm_connections.py). Deploy: lokal sejak 25 Des 07:44; VPS sejak 2026-12-26
- `9a92c58..b1831cc` Bot hanya menerima MySQL: default SQLite di `bot/config.py` dihapus, dan bot berhenti dengan pesan jelas bila `DATABASE_URL` kosong atau bukan MySQL. Skrip `seed_demo.py` dan catatan diskusi SQLite dihapus. Replay, uji paritas, dan tes tetap memakai file SQLite sementara. Deploy: lokal sejak 25 Des 06:26; VPS sejak 2026-12-26
- `0ff108c` Biaya simulasi (taker, maker, slippage), buffer likuidasi, MMR cadangan, token dan chat ID Telegram, serta alamat MEXC pindah dari `.env` ke halaman Setting. Nilai `.env` disalin otomatis saat start pertama. Replay juga membaca biaya, buffer, dan MMR dari Setting. Alamat MEXC dan MMR cadangan butuh restart, sisanya langsung berlaku. Form Setting dikelompokkan dan terlipat dengan ringkasan nilai. Detail: [`bot/env_settings.py`](../bot/env_settings.py). Deploy: lokal sejak 25 Des 06:02 (`.env` lokal sudah dibersihkan); VPS sejak 2026-12-26
- `77b0c0c` Notifikasi Telegram saat harga melonjak: gerak 1 jam > 3× ATR 1h dan close 15m menembus high/low 24 jam, maksimal satu per arah tiap 4 jam (di data 2024–Nov 2025 sekitar 2 notifikasi per minggu). Hanya info: tidak membuka posisi, tidak memanggil AI. Detail: [`bot/engine/spike.py`](../bot/engine/spike.py). Deploy: lokal sejak 25 Des 06:02; VPS sejak 2026-12-26

### Dokumen

- Panduan VPS: perintah `set-password` dan cek tabel sekarang masuk ke folder app dulu, jadi tidak gagal bila dijalankan dari folder lain. Detail: [`deploy-vps.md`](deploy-vps.md) dan [`deploy-vps-existing.md`](deploy-vps-existing.md).
- Panduan VPS: peta tiga app (BTC AI Bot, BTC Crypto Trade and Investment, Cashflow) dengan aturan saling melindungi dan cek kesehatan semua app sebelum dan sesudah deploy, update, dan rollback. Rollback tidak lagi mengembalikan backup Caddyfile lama, karena blok app lain bisa ikut hilang. Detail: [`deploy-vps-existing.md`](deploy-vps-existing.md)
- Panduan VPS: port bot sama di Mac dan VPS (8001), dan dipasang berdampingan dengan BTC Trade and Investment (8002). Detail: [`deploy-vps-existing.md`](deploy-vps-existing.md)

## 2026-12-24

### Fitur

- `b368aaf` `python -m bot.backtest scalp`: backtest dua aturan scalp tanpa AI (SWEEP dan PULLBACK, order limit, fee API MEXC). Hasil: **tidak lolos** (PF OOS 0,54 dan 0,60; tidak satu pun dari 72 kombinasi untung di IS). Detail: [spec](superpowers/specs/2026-12-24-backtest-scalp-design.md). Deploy: tidak perlu (alat riset, bot live tidak berubah)

### Dokumen

- Ide Position Manager AI di posisi T1 dipindah dari "ditunda" ke **dilewati** (keputusan pemilik) di [`ringkasan-bot.md` §9.5](ringkasan-bot.md#95-dilewati-tidak-dikerjakan), beserta alasannya.
- Daftar lengkap strategi yang dipakai, gagal, dianalisa, dan ditunda di [`ringkasan-bot.md` §9](ringkasan-bot.md#9-daftar-strategi-dipakai-gagal-dan-ditunda), termasuk analisa 24 Des tentang frekuensi trade, posisi SL, dan penutupan dini oleh AI (tidak ada yang diubah).
- Cek level dasar SL (Entry Agent wajib menyebut level SL dan kode menolak yang salah) dibuat dan diuji, tetapi **tidak lolos replay**: 21 trade, −0,348R per trade (patokan 41 trade, +0,014R), drawdown 4,9/5,5R. Kode tetap di branch `feat/cek-level-sl` (`9014b01`) dan tidak di-merge; perilaku bot tidak berubah. Detail: [spec](superpowers/specs/2026-12-24-cek-level-sl-design.md)
- Setting live yang diubah pemilik lewat halaman Setting dicatat di [`ringkasan-bot.md` §3](ringkasan-bot.md#3-aturan-keras-di-kode): risiko per trade 1% → **3%** dan batas rugi harian 10% → **20%**. Risiko 3% terpakai mulai trade AI #14 (24 Des 14:00 WIB); default di kode tidak berubah.

## 2026-12-23

### Dokumen

- Jalur breakout untuk Entry Agent (AI dipanggil saat harga melonjak > 3× ATR) dibuat dan diuji, tetapi **tidak lolos replay**: 97 trade, −0,046R per trade, drawdown 13,6R (aturan sama tanpa AI +0,061R). Kode, termasuk alat replay 22 jendela bulanan, tetap di branch `feat/ai-breakout` (`952e8cd..e02d852`) dan tidak di-merge; bot tidak berubah. Detail: [spec](superpowers/specs/2026-12-23-ai-breakout-design.md), [plan](superpowers/plans/2026-12-23-ai-breakout.md)

## 2026-12-22

### Fitur

- `26bef01` Tabel `market_candles` (candle Binance halaman Cycle, 106.092 baris, 7,9 MB) dihapus lewat migrasi `0004`, yang jalan otomatis saat bot start. Tabel trading tidak berubah. Rollback: `alembic downgrade 0003` lalu `git revert`; tabel kembali kosong. Deploy: lokal sejak 22 Des (migrasi dijalankan tanpa restart); VPS sejak 2026-12-26
- `d957b60` Halaman **Cycle** dihapus dari kode (sudah nonaktif dan pindah ke aplikasi BTC Trade and Investment), termasuk pengambil data Binance, rute API, dan setting alert-nya. Data live sekarang hanya punya jalur MEXC, dan dijaga tes `tests/test_live_data_source.py`. Tabel `market_candles` di database tidak disentuh. Deploy: lokal (aktif per 25 Des 08:05); VPS sejak 2026-12-26
- `3d789af..006f6c3` `python -m bot.backtest alt-data` dan `alt-run`: backtest **T1-LONG di 30 alt teratas** (hanya kripto yang belum delisting, maks 3 posisi, fee API MEXC). Hasil: **tidak lolos** (OOS 319 trade, PF 0,90, −0,076R/trade), jadi modul alt tidak dilanjutkan dengan strategi ini. Temuan sampingan: T1-LONG BTC rugi −6,9R di Des 2025–Nov 2026. Detail: [spec](superpowers/specs/2026-12-22-backtest-alt-design.md). Deploy: alat riset saja, bot live tidak berubah

### Dokumen

- Spec dan plan backtest alt coin tanpa AI (T1-LONG di 30 alt teratas, fee API MEXC). Keputusan sumber data: MEXC untuk semua yang live, Binance hanya untuk candle historis backtest. Detail: [spec](superpowers/specs/2026-12-22-backtest-alt-design.md), [plan](superpowers/plans/2026-12-22-backtest-alt.md)

## 2026-12-21

### Fitur

- `3f653c2` Port web bot pindah dari 8000 ke **8001** (default `APP_PORT`, `.env.example`, Caddyfile contoh, `scripts/local.sh`, panduan deploy lokal dan VPS). Di VPS yang sudah menjalankan scanner, 8001 dipakai scanner, jadi panduan itu memakai **8002**. Setelah restart, dashboard lokal ada di `http://127.0.0.1:8001`. Deploy: lokal (aktif per 25 Des 08:05); VPS sejak 2026-12-26
- `34fec54` Performa menampilkan baris **T1-LONG ekspektasi backtest** (PF 1,49, win 35,1%, 2,45 trade/bulan, +0,335R; baris "T1 ekspektasi backtest" adalah untuk T1 biasa). Trade T1-LONG memakai kategori `T1L` dan filter kategori Audit punya pilihan T1-LONG. Deploy: lokal (aktif per 25 Des 08:05); VPS sejak 2026-12-26
- `5c58a61` Tampilan Performa dan Ringkas periode memisahkan **Akun AI** (AI, FIRST/REENTRY/FLIP, Position Manager vs tahan) dari **Tanpa AI** (T1 Baseline, T1-LONG); bagian Position Manager, progres kriteria, dan biaya LLM diberi judul "Khusus akun AI". Hanya tampilan. Deploy: lokal (aktif per 25 Des 08:05); VPS sejak 2026-12-26
- `e817515` Akun paper ketiga **T1-LONG** (kode `T1L`): aturan T1 persis tetapi hanya long, modal $1.000, jalan di samping AI dan T1 dengan notifikasi Telegram, kartu Dashboard, statistik dan kurva di Performa, serta filter Audit. Penilaian AI vs T1 tidak berubah. Detail: [spec](superpowers/specs/2026-12-21-paper-t1-long-design.md). Deploy: lokal sejak 21 Des 20:23 WIB; VPS sejak 2026-12-26
- `38734f2` `python -m bot.backtest` bisa menguji **T1-LONG** (T1 tanpa short, parameter T1 tetap). Hasil: PF 1,49 IS / 1,48 OOS, +0,317R/trade vs T1 +0,142, drawdown OOS 7,2R; gagal hanya syarat 100 trade OOS (59). Detail: [spec](superpowers/specs/2026-12-21-backtest-t1-long-design.md). Deploy: alat riset saja, bot live tidak berubah
- `4e4bc6b` `python -m bot.backtest` bisa menguji strategi **VBO** (volatility breakout harian: tembus open hari UTC + k × range kemarin, SL di open hari, keluar saat hari UTC tutup). Hasil: tidak lolos (PF 1,95 IS / 1,24 OOS, 90 trade OOS, +0,080R/trade vs T1 +0,142); dibatasi 5 jam edge hilang. Detail: [spec](superpowers/specs/2026-12-21-backtest-vbo-design.md). Deploy: alat riset saja, bot live tidak berubah
- `801deeb..3c1530a` Entry Agent versi hemat: kode menilai tren 4h+1d dan melewati jam yang tidak searah tanpa memanggil LLM (0 token); prompt entry-tighten tetap utuh dan AI tetap menilai tren sendiri. Replay 2 seed: token −60%, rata-rata R setara (+0,015 vs −0,004R), drawdown 3–4R vs 7–8R, trade ±0,4/hari (sebelumnya ±1/hari). Detail: [plan](superpowers/plans/2026-12-17-filter-tren-kode.md). Deploy: lokal sejak 21 Des 10:58 WIB; VPS sejak 2026-12-26
- `9a9bd96` Replay bisa di-pause dan dilanjutkan: jawaban LLM disimpan per run, `run --resume <run_dir>` melanjutkan run yang terputus, dan panggilan LLM yang gagal (laptop tidur, 429) diulang otomatis sebelum replay berhenti rapi. Detail: README bagian Replay historis. Deploy: lokal sejak 21 Des (alat replay, bot live tidak berubah)

### Dokumen

- Rencana bot alt coin (scanner kode → Entry Agent → Position Manager) dicatat di [`ringkasan-bot.md` §8](ringkasan-bot.md#8-rencana-berikutnya); dimulai setelah AI di BTC stabil dan profit.
- Dokumen hidup [`ringkasan-bot.md`](ringkasan-bot.md): strategi, aturan risiko (nilai live dan default), fitur, status paper test, dan riwayat versi strategi Entry; aturan di CLAUDE.md agar ikut diperbarui setiap perubahan.

## 2026-12-19

### Perbaikan bug
- `2601378` Halaman **Cycle**: status di topbar macet di "Menyambung…" dan harga BTC tidak bergerak karena halaman ini tidak membuka WebSocket seperti halaman lain. Sekarang tampil "Feed live" dan harga ikut tick. Hanya tampilan, tidak memengaruhi trading. Deploy: lokal sejak 19 Des 16:29 WIB; VPS sejak 2026-12-26

### Fitur
- `4b31dfe` Menu **Cycle** dan saklar alert Telegram Cycle di Setting disembunyikan; layanan Cycle (sync Binance dan alert) tidak dijalankan lagi. Cycle pindah ke aplikasi terpisah BTC Crypto Trade and Investment (port 8002). Setting `cycle_alert_telegram` di database lokal sudah diset mati 19 Des. Trading tidak terpengaruh. Deploy: lokal sejak 19 Des 18:16 WIB; VPS sejak 2026-12-26
- `9acc5df` Kartu **Sinyal** dan kalkulator posisi di halaman Cycle menampilkan tanggal sinyal muncul ("muncul 12 Des 2026", "LONG sejak 12 Des 2026"). Hanya tampilan. Deploy: lokal sejak 19 Des 17:29 WIB; VPS sejak 2026-12-26
- `20bbddb` **Kalkulator posisi** di halaman Cycle dirapikan: judul sendiri, badge sinyal berjalan, 4 kotak angka (ukuran posisi, leverage maks, margin isolated, rugi kalau kena stop) masing-masing dengan persen saldo, dan input saldo/risiko berlabel di baris terpisah; pesan jelas saat tidak ada sinyal berjalan. Hanya tampilan. Deploy: lokal sejak 19 Des 17:29 WIB; VPS sejak 2026-12-26
- `937ebce` Isi **Detail siklus, riwayat sinyal, cara baca** di halaman Cycle dirapikan: kartu DCL, WCL, dan 4-year dengan status (aman/gagal, bull/bear) dan baris terakhir/sekarang/berikutnya; riwayat long dan short jadi kartu angka (sinyal, win, rata-rata, PF); cara baca jadi poin pendek. Hanya tampilan. Deploy: lokal sejak 19 Des 17:29 WIB; VPS sejak 2026-12-26
- `9e03ebf` Halaman **Cycle** dapat bagian **Aturan** di bawah chart: 4-year cycle dan fase bull/bear, DCL, WCL, sinyal long/short, zona waspada (termasuk praktik TP penuh long di zona waspada), ukuran posisi dan leverage, plus ringkasan riwayat dan simulasi $1000. Hanya tampilan. Deploy: lokal sejak 19 Des 17:29 WIB; VPS sejak 2026-12-26
- `16c94e3` Halaman **Cycle** dirapikan: kartu atas jadi 4 kotak ringkas (fase, DCL, WCL, sinyal) plus satu blok posisi berjalan dan kalkulator ukuran; penjelasan, riwayat, dan catatan pindah ke bagian "Detail" yang bisa dibuka-tutup. Di chart, chip sinyal tidak lagi saling menutup (digeser atau disembunyikan, sinyal berjalan didahulukan), label teks zona waspada dihapus, dan di HP hanya chip sinyal berjalan yang tampil. Tombol layer dikelompokkan jadi Siklus dan Sinyal. Hanya tampilan. Deploy: lokal sejak 19 Des 17:29 WIB; VPS sejak 2026-12-26
- `5fb7b7d` Halaman **Cycle**: setiap sinyal menampilkan leverage maks (leverage tertinggi yang likuidasi isolated-nya masih di luar stop, maintenance margin 0.5%, maks 10x) dan ukuran posisi dari saldo × risiko ÷ jarak stop. Saldo dan risiko per sinyal (contoh awal 1000 USDT, long 2%, short 1%) bisa diisi di kartu dan tersimpan di browser. Alert Telegram ikut menyebut leverage maks dan ukuran per 1% risiko. Hitungan contoh, bukan saran. Deploy: lokal sejak 19 Des 17:29 WIB; VPS sejak 2026-12-26
- `9803f69..7a79ccf` Halaman **Cycle**: sinyal short sekarang hanya di fase bear 4-year (bulan 36–50 sejak 4-year low), di setiap jebol DCL pertama (close harian di bawah low DCL, hari ke berapa pun), stop dan keluar sama. 2017–2026: 33 short, win 57%, PF 3.52 (sebelumnya 17 short PF 2.10); aturan yang sama di fase bull PF 0.29. Long tidak berubah. Setelah bulan 51 tanpa 4-year low baru, kartu menulis "fase belum diketahui" dan short mati sampai daftar 4-year low diperbarui. Alert Telegram hanya mengirim kejadian 3 hari terakhir, jadi short lama dari aturan baru tidak terkirim. Info saja. Detail: [spec](superpowers/specs/2026-12-19-cycle-sinyal-design.md). Deploy: lokal sejak 19 Des 16:29 WIB; VPS sejak 2026-12-26
- `aa3ae4c` Halaman **Cycle**: sinyal long yang sedang berjalan diperpanjang dengan kotak putus-putus dari hari ini sampai rencana keluar (close hari ke-40 dari low DCL), dengan label "keluar hari ke-40 · <tanggal>" di 4H/1H (di D/W label disembunyikan karena sempit). Long ini memang tanpa TP harga; hijau di kotak = harga tertinggi sejauh ini. Info saja. Deploy: lokal sejak 19 Des 16:29 WIB; VPS sejak 2026-12-26
- `0013168` Halaman **Cycle**: tombol "Sinyal long/short" dipisah jadi "Sinyal long" dan "Sinyal short", supaya 17 sinyal short tidak tertutup 103 kotak long. Pilihan tersimpan di browser. Info saja. Deploy: lokal sejak 19 Des 16:29 WIB; VPS sejak 2026-12-26
- `0777637..204fc0c` Halaman **Cycle**: sinyal swing info saja. Long saat DCL terkonfirmasi (entry close konfirmasi, stop low DCL, keluar close hari ke-40), short saat DCL gagal dari hari ke-40 (stop low DCL + 5%, keluar saat DCL berikutnya terkonfirmasi), digambar sebagai kotak risiko/hasil dengan label R dan tooltip likuidasi 2x/3x/5x. Zona waspada dari hari ke-40 dan jendela WCL. Riwayat tanpa lookahead, fee 0.1%: long 102 sinyal PF 2.12 (win 34%), short 17 sinyal PF 2.10. Alert Telegram (sinyal baru, keluar, zona) dengan saklar `cycle_alert_telegram` di Setting, default mati; restart dan menyalakan saklar tidak mengirim ulang kejadian lama. Bot tidak membuka posisi dari sinyal ini. Detail: [spec](superpowers/specs/2026-12-19-cycle-sinyal-design.md). Deploy: lokal sejak 19 Des 15:24 WIB; VPS sejak 2026-12-26
- `a75066f` Halaman **Cycle**: saat WCL dan DCL jatuh di candle yang sama, keduanya tampil bertumpuk (DCL di atas, WCL di bawah). Pita bear siklus sekarang berjalan dari top sampai hari ini ("Bear berjalan · 14 bln · −63%"), lalu perkiraan sampai akhir jendela 4-year; sebelumnya seluruhnya perkiraan dan berhenti di 21 Nov 2026. Info saja. Deploy: lokal sejak 19 Des 14:47 WIB; VPS sejak 2026-12-26
- `a123c50` Halaman **Cycle**: close harian di bawah low DCL sebelum hari ke-40 sekarang memindahkan DCL ke low baru (low siklus belum terbentuk), bukan menandai gagal. DCL gagal hanya untuk jebol dari hari ke-40. Data 2017–sekarang: DCL 76 → 55, DCL gagal 33 → 17, median jarak DCL 54 hari. WCL terkonfirmasi tetap tidak pernah pindah. Info saja. Deploy: lokal sejak 19 Des 14:47 WIB; VPS sejak 2026-12-26
- `6b1a2db` Halaman **Cycle**: fase siklus 4-year (± 3 tahun bull dari 4-year low ke top, ± 1 tahun bear ke low berikutnya) sebagai pita hijau/merah di atas chart, garis top tiap siklus (2017 19,799 · 2021 69,000 · 2025 126,200 sejauh ini), jendela top 3 tahun ± 3 bulan dengan ikon `≈ TOP`, dan fase sekarang di kartu. Bisa on/off lewat tombol Bull/bear 3+1. Info saja. Deploy: lokal sejak 19 Des 14:47 WIB; VPS sejak 2026-12-26
- `d7a7305` Halaman **Cycle**: status gagal sekarang dinilai dari harga penutupan, bukan wick. DCL gagal kalau close harian di bawah low DCL, WCL gagal (status baru) kalau close mingguan di bawah low WCL. Retest yang hanya wick tidak dihitung gagal. Di data 2017–sekarang: DCL gagal 37 → 33 dari 76, WCL gagal 9 dari 18. Info saja, tidak memengaruhi trading. Deploy: lokal sejak 19 Des 14:47 WIB; VPS sejak 2026-12-26
- `f246d04` Halaman **Cycle** jadi realtime: candle yang sedang berjalan diambil langsung dari Binance dan diperbarui tiap 10 detik (deteksi DCL/WCL tetap dari candle yang sudah tutup). Ditambah ikon perkiraan `≈ 4Y` di tengah jendela 4-year, dan tombol on/off untuk tanda DCL, tanda WCL, jendela DCL, jendela WCL, dan lapisan 4-year (pilihan tersimpan di browser). Info saja. Deploy: lokal sejak 19 Des 14:47 WIB; VPS sejak 2026-12-26
- `d90a34c` Halaman **Cycle**: tooltip ikon DCL/WCL muncul saat kursor dekat ikon (dalam 14px), ditambah ikon perkiraan `≈ DCL` dan `≈ WCL` di tengah jendela berikutnya (arahkan kursor untuk melihat rentangnya). Tampilan awal D/4H/1H sekarang ikut menampilkan area masa depan. Info saja. Deploy: lokal sejak 19 Des 14:47 WIB; VPS sejak 2026-12-26
- `9452e6a..8483303` Menu baru **Cycle** di web: chart spot Binance BTCUSDT sejak 2017 (W/D/4H/1H, data lama dimuat saat chart digeser), tanda DCL/WCL (gagal = merah, kandidat = `WCL?`), garis 4-year low 2018 dan 2022, area arsir jendela DCL/WCL/4-year berikutnya, dan kartu posisi siklus. Data disimpan di tabel baru `market_candles` (migrasi 0003) dan diambil otomatis setiap 5 menit, terpisah dari trading. Info saja, tidak memengaruhi bot. Detail: [spec](superpowers/specs/2026-12-19-menu-cycle-design.md). Deploy: lokal sejak 19 Des 14:47 WIB; VPS sejak 2026-12-26 (VPS harus bisa mengakses `data-api.binance.vision`)
- Alat **backtest tanpa AI** `python -m bot.backtest run|sweep|report|parity`: simulator cepat yang hitungannya sama dengan Paper Broker (6 tahun dalam beberapa detik), aturan R1 dan R1-NY, T1, pencarian parameter hanya di data 2020–2023, laporan HTML, dan cek paritas lewat replay driver. Hasil: R1 (PF 0.94 IS / 0.93 OOS) dan R1-NY (0.90 / 0.64) tidak lolos; T1 tetap untung (1.18 / 1.21). Paritas replay 54 vs 54 trade. Bot live tidak berubah. Detail: [spec §11](superpowers/specs/2026-12-19-strategi-tanpa-ai-design.md). Deploy: tidak perlu (alat riset)

### Dokumen
- Spec **menu Cycle**: halaman baru berisi chart spot Binance BTCUSDT sejak 2017 (W/D/4H/1H), tanda DCL, WCL, dan 4-year cycle low yang sudah terjadi, jendela perkiraan berikutnya, dan kartu posisi siklus. Info saja, tidak memengaruhi trading. Spec disetujui. Detail: [spec](superpowers/specs/2026-12-19-menu-cycle-design.md).
- Plan **menu Cycle** (6 task: tabel `market_candles`, klien Binance + sinkronisasi, deteksi DCL/WCL/4-year + jendela, CycleService + API, halaman `/cycle`, dokumen). Detail: [plan](superpowers/plans/2026-12-19-menu-cycle.md).
- Spec **strategi tanpa AI**: R1 (aturan Entry Agent + Position Manager sebagai kode), R1-NY (entry hanya sesi New York, pegang maks 5 jam), dan T1 sebagai patokan, diuji di data Binance 2020–2025 dengan fee dan funding (cari parameter 2020–2023, uji 2024–2025, lolos bila PF > 1.2 di keduanya dan lebih baik dari T1). Riset saja, bot tidak berubah. Status Draft. Detail: [spec](superpowers/specs/2026-12-19-strategi-tanpa-ai-design.md).
- Plan **strategi tanpa AI** (9 task: data, SimBroker setara Paper Broker, aturan R1/R1-NY, engine + T1, metrik, sweep IS, CLI + laporan, paritas replay, jalankan backtest). Spec disetujui, dengan dua koreksi: `lock_r` dihapus dari grid (melanggar Risk Guard), dan paritas replay hanya untuk R1 dan T1. Detail: [plan](superpowers/plans/2026-12-19-strategi-tanpa-ai.md).
- Aturan **subagent** di [CLAUDE.md](../CLAUDE.md): brief harus padat (teks task, file dan baris relevan, keputusan, perintah test) supaya subagent tidak menjelajah repo, dan task lanjutan dengan model dan area yang sama dikirim ke subagent yang sudah ada lewat SendMessage, bukan subagent baru. Perilaku bot tidak berubah.
- Aturan **model per task** di [CLAUDE.md](../CLAUDE.md) diperketat agar lebih hemat token: task yang modelnya sama dengan sesi utama dikerjakan langsung (tanpa subagent model yang sama), task gampang tidak memakai subagent reviewer (cukup cek diff + pytest), dan beberapa task gampang kecil yang berurutan digabung ke satu subagent `haiku`. Perilaku bot tidak berubah.

## 2026-12-17

### Dokumen
- Spec **replay historis**: CLI yang menjalankan Entry Agent + Position Manager dengan mesin bot asli di data candle Binance 2020–2025 (jam buatan, SQLite terpisah, tanggal/harga disamarkan), lalu membuat laporan HTML AI vs T1 dan perbandingan dua percobaan. Dasarnya analisa paper test 14–17 Des (win rate 25%, −0.26R/trade). Status Disetujui; kode di baris Fitur. Detail: [spec](superpowers/specs/2026-12-17-replay-historis-design.md).
- Catatan **efisiensi token LLM** ([efisiensi-llm.md](efisiensi-llm.md)): angka token sekarang (98% input, 67% prompt berupa candle), prinsip hemat tanpa mengurangi informasi (format candle ringkas ±29% lebih kecil, urutan prompt untuk cache, cara membuktikan keputusan tidak berubah), cache NanoGPT, dan catatan prompt caching untuk rencana pindah ke Claude API. Belum ada perubahan kode.

### Fitur
- `689734b..1e9f66e` **Entry lebih selektif + TIGHTEN_SL lebih jarang**: prompt Entry menjadikan NO_TRADE bawaan dan hanya entry bila tren 4h dan 1d searah dengan level jelas (sasaran 1–2 trade/hari); TIGHTEN_SL rutin hanya saat posisi ≥ +1R dan SL baru mengunci > +0,5R (Risk Guard `r_too_low`, BEP_MIN_R 0,25 → 0,5; darurat tidak berubah). Replay 2 seed: AI 224 → ±55 trade/seed, rata-rata −0,11 → −0,004R/trade, max drawdown 40/29 → 8/7R. Detail: [plan](superpowers/plans/2026-12-17-varian-entry-tighten.md). Rollback: `git revert 689734b^..1e9f66e`. Deploy: lokal sejak 17 Des 17:07 WIB; VPS sejak 2026-12-26
- `1be23d7..7995b8c` CLI **replay historis** `python -m bot.replay` (run, compare, report, windows): Entry Agent, Position Manager, T1, dan Paper Broker asli dijalankan di candle Binance 2024–2025 dengan jam buatan dan SQLite terpisah per jendela; laporan HTML AI vs T1 (rata-rata R, win rate, drawdown, MFE/MAE, Position Manager vs hold, audit NO_TRADE, keputusan per aksi, penolakan Risk Guard). Kode bot live tidak berubah. Detail: [plan](superpowers/plans/2026-12-17-replay-historis.md). Rollback: `git revert 1be23d7^..7995b8c`. Deploy: tidak perlu (alat terpisah, tidak dipakai bot live)
- `cd9005f` Candle di prompt Entry Agent dan Position Manager ditulis tanpa tahun/detik dan tanpa `.0` (mis. `["12-14 23:00", 45305.8, …, 49125904]`); struktur JSON dan urutan data tetap. Token input turun 15,9% (7.662 → 6.442 per panggilan). Uji ulang 56 prompt: keputusan sedikit lebih hati-hati (12 sinyal trade vs 14–19 di format lama), dipakai atas keputusan pemilik; pantau jumlah trade. Skrip uji ulang baru: `scripts/llm_format_check.py`. Detail: [efisiensi-llm.md](efisiensi-llm.md). Rollback: `git revert cd9005f`. Deploy: lokal sejak 17 Des 07:06 WIB; VPS sejak 2026-12-26
- `1bc30b9..2f093b4` Tombol **Reset Daily Brake** di kartu Daily Brake Dashboard (`POST /api/brakes/reset`): entry, rugi berturut, rugi harian, dan cooldown SL dihitung ulang dari waktu reset, dicatat di Aktivitas dan Telegram. "Mulai periode baru" juga me-reset Daily Brake. Setting dan riwayat trade tidak berubah. Detail: [plan](superpowers/plans/2026-12-17-daily-brake-reset.md). Rollback: `git revert 1bc30b9^..2f093b4`. Deploy: lokal sejak 17 Des 06:22 WIB; VPS sejak 2026-12-26

### Perbaikan bug
- `63b03b0` Prompt Position Manager menjelaskan reverse dicek Daily Brake setelah posisi ditutup (CLOSE_NOW rugi bisa membuat reverse ditolak), dan angka ATR di `risk_rules` kini diambil dari konstanta Risk Guard, bukan ditulis ulang. Hasil audit semua setting; perilaku Risk Guard tidak berubah. Detail: [fixes/2026-12-17-ai-brake-limits-in-status.md](superpowers/fixes/2026-12-17-ai-brake-limits-in-status.md). Rollback: `git revert 63b03b0`. Deploy: lokal sejak 17 Des 06:22 WIB; VPS sejak 2026-12-26
- `ee6d9a7` Status bot untuk AI kini memuat `daily_brake` (`active`, `max_entries_per_day`, `max_losing_streak`, `max_daily_loss_pct`, `reason`) dan prompt menegaskan Daily Brake sudah dicek kode, sehingga Entry Agent tidak lagi memilih NO_TRADE "Daily Brake aktif" saat `losing_streak` 2 dari batas 3 (#54–#56). Logika Daily Brake tidak berubah. Detail: [fixes/2026-12-17-ai-brake-limits-in-status.md](superpowers/fixes/2026-12-17-ai-brake-limits-in-status.md). Rollback: `git revert ee6d9a7`. Deploy: lokal sejak 17 Des 06:22 WIB; VPS sejak 2026-12-26

### Fitur

- `350d6c0` Dashboard menampilkan saldo paper saat ini, modal awal periode, inflow (total PnL bersih trade untung) / outflow (total rugi bersih trade rugi), serta fee dan funding, untuk akun AI dan T1; data dari `/api/state` (`accounts`). Detail: commit. Deploy: lokal sejak 17 Des 06:22 WIB; VPS sejak 2026-12-26

## 2026-12-16

### Perbaikan bug
- `d7aa5ad..89aa39a` Polish UI hasil review commit Gemini: Dashboard desktop tanpa ruang kosong, label `Ditolak Risk Guard: <penjelasan>` selalu terlihat di Aktivitas (AI gagal berlabel `Gagal`, peringatan lain `Peringatan`), penjelasan kode penolakan dari satu sumber Python (`guard_text`, teks Telegram tetap), filter Audit satu kolom di HP, tombol `Auto` selalu terlihat di HP, date picker Audit bisa dipakai dengan keyboard, tooltip titik chart bisa diketuk, legend `Entry Agent`, animasi berhenti saat perangkat meminta reduced motion, dan warna baru jadi token. Detail: [plan](superpowers/plans/2026-12-16-ui-polish-gemini.md). Rollback: `git revert d7aa5ad^..89aa39a`. Deploy: lokal sejak 16 Des 22:51 WIB; VPS sejak 2026-12-26
- `cff1f7f` Prompt Entry Agent: `market_band` dikeluarkan dari daftar aturan keras dan dijelaskan hanya menentukan MARKET atau LIMIT, diukur dari harga sekarang, sehingga AI tidak lagi memilih NO_TRADE karena harga "di dalam market band" dari support/EMA/angka bulat (#7, #8, #26, #35). Risk Guard tidak berubah. Detail: [fixes/2026-12-16-entry-market-band-prompt.md](superpowers/fixes/2026-12-16-entry-market-band-prompt.md). Rollback: `git revert cff1f7f`. Deploy: lokal sejak 16 Des 22:19 WIB; VPS sejak 2026-12-26
- `9705219` Risk Guard: entry MARKET yang ditolak `rr_too_low` hanya karena harga bergeser ke arah TP selama AI menjawab kini dicek ulang sebagai LIMIT di entry AI (semua aturan dijalankan lagi), sama seperti bila geser > 0.1× ATR; batas min R:R tidak berubah. Detail: [fixes/2026-12-16-entry-rr-market-drift.md](superpowers/fixes/2026-12-16-entry-rr-market-drift.md). Rollback: `git revert 9705219`. Deploy: lokal sejak 16 Des 22:19 WIB; VPS sejak 2026-12-26
- `787278f` Entry Agent kini diberi angka eksplisit `target_rr_min` (`min_rr + 0.2`) di `risk_rules` dan prompt agar tidak lagi terpaku menghitung TP pas di `1.5×` lalu ditolak `rr_too_low` akibat pergeseran harga live saat order market; batas keras Risk Guard tetap utuh. Detail: [fixes/2026-12-16-entry-rr-anchoring.md](superpowers/fixes/2026-12-16-entry-rr-anchoring.md). Rollback: `git revert 787278f`. Deploy: lokal sejak 16 Des 14:31 WIB; VPS sejak 2026-12-26

### Fitur
- `1ec1b2c..8a28885` Pesan penolakan Risk Guard dan Daily Brake (Telegram, Aktivitas Dashboard, Audit) kini menyebut angka sebenarnya, batasnya, dan syarat supaya lolos, mis. `R:R 1.20 di bawah minimum 1.50 · risiko 300 (0.60× ATR 1h) … · supaya lolos: TP minimal 43,550`. Angka disimpan di kolom baru `ai_decisions.guard_detail` (migrasi `0002`, jalan otomatis saat bot start); penolakan lama tetap tampil dengan teks lama. Aturan lolos/tolak tidak berubah. Detail: [plan](superpowers/plans/2026-12-16-guard-detail.md). Rollback: `git revert 1ec1b2c^..8a28885` lalu `alembic downgrade 0001`. Deploy: lokal sejak 16 Des 22:51 WIB; VPS sejak 2026-12-26

## 2026-12-15

### Perbaikan bug
- `824847e` Position Manager kini diberi rentang harga valid `routine_tighten_sl_range` (di atas +0.25R & minimal 0.3× ATR dari harga) di konteks posisi dan prompt agar tidak lagi salah hitung dan ditolak `bep_zone` pada cek rutin `HOUR_CLOSE`; aturan Risk Guard tetap utuh. Detail: [fixes/2026-12-15-pm-bep-zone.md](superpowers/fixes/2026-12-15-pm-bep-zone.md). Rollback: `git revert 824847e`. Deploy: lokal sejak 16 Des 14:31 WIB; VPS sejak 2026-12-26
- `7850084` Web UI otomatis men-unregister Service Worker sisa di origin yang sama agar browser tidak lagi memicu log `GET /sw.js 404 Not Found`. Deploy: lokal sejak 16 Des 14:31 WIB; VPS sejak 2026-12-26
- `b4c5f14` Timestamp keputusan AI diselaraskan dengan jam tick pasar supaya tidak mundur beberapa detik dibanding event Paper Broker, dan urutan di Audit serta Aktivitas terbaru mengutamakan keputusan AI sebelum eksekusi broker. Logika trading tidak berubah. Deploy: lokal sejak 16 Des 14:31 WIB; VPS sejak 2026-12-26
- `d011732` Risk Guard memberi toleransi 0.01 di bawah min R:R, dan AI diminta mengincar R:R minimal min_rr + 0.1. Sebelumnya dua sinyal SHORT (02:00 dan 03:00) ditolak `rr_too_low` karena R:R 1.4987 dan 1.4999999. Detail: [fixes/2026-12-15-rr-rounding.md](superpowers/fixes/2026-12-15-rr-rounding.md). Deploy: lokal sejak 06:49 WIB; VPS sejak 2026-12-26.

### Fitur
- `ed580c1` Pesan notifikasi Telegram dibuat multi-baris dan jauh lebih lengkap: menyertakan ID trade `#<id>`, kategori, rasio R:R, Size, Leverage, Margin terpakai, Risk USDT, PnL bersih USDT, fee/funding, durasi posisi, level SL baru saat `PERKETAT SL`, serta penjelasan Bahasa Indonesia untuk penolakan Risk Guard dan Daily Brake. Rollback: `git revert ed580c1`. Deploy: lokal sejak 16 Des 14:31 WIB; VPS sejak 2026-12-26
- `6047030` Pembaruan tampilan Dashboard, Audit, dan Setting: grid Dashboard presisi sejajar per baris, `PANTAUAN AKTIF` dengan live breathing biru & badge `#<id>` klik ke Audit, titik Position Manager lengkap di chart Dashboard, balutan warn merah soft di Aktivitas terbaru, grid chart tipis bergaya TradingView + tombol `Auto` reset posisi, kolom `ID` + badge status/keluar/hasil & lebar tabel Audit tanpa scroll samping, serta aksen warna pembeda tiap kartu Setting. Rollback: `git revert 6047030`. Deploy: lokal sejak 16 Des 14:31 WIB; VPS sejak 2026-12-26
- `f11c94e` Baris penolakan Risk Guard di Aktivitas terbaru (Dashboard) kini memiliki tombol ikon info (`i`) yang bisa diklik untuk menampilkan penjelasan alasan penolakannya dalam Bahasa Indonesia, dan gaya kotak penolakan diseragamkan di halaman Audit. Rollback: `git revert f11c94e`. Deploy: lokal sejak 16 Des 14:31 WIB; VPS sejak 2026-12-26
- `5edb850` Alasan penolakan Risk Guard / Daily Brake di halaman Audit (jejak trade, tooltip titik chart, dan tabel Keputusan tanpa trade) kini menampilkan penjelasan Bahasa Indonesia yang jelas di samping kodenya (mis. `bep_zone`, `rr_too_low`, `sl_too_close`). Rollback: `git revert 5edb850`. Deploy: lokal sejak 16 Des 14:31 WIB; VPS sejak 2026-12-26
- `8de7352` Chart Dashboard dan Audit memuat lebih banyak histori (default 1000 candle di Dashboard, konteks 120 candle sebelum & 60 candle sesudah trade di Audit), mendukung pilihan timeframe `1m`–`1D` di keduanya, indikator loader saat memuat/ganti timeframe, kotak setup SL/TP (label di sumbu kanan) & titik cincin interaktif ber-tooltip detail, serta filter Audit dengan Date Range Picker 2 bulan dan preset cepat. Rollback: `git revert 8de7352`. Deploy: lokal sejak 16 Des 14:31 WIB; VPS sejak 2026-12-26
- `f6249dd` Ikon aplikasi SVG bersimbol BTC (gaya hitam pekat + titik aksen biru) dipasang sebagai favicon di semua halaman dan logo navbar. Deploy: lokal sejak 16 Des 14:31 WIB; VPS sejak 2026-12-26
- `b4c5f14` polish tampilan gaya X: tipografi 4 skala seragam, panel rounded gelap, navbar pil dengan dot status biru berdenyut, dot BTC mengikuti arah 24j di semua halaman, kartu Status sistem baru, modal konfirmasi Setting, tombol full-width, tinggi kartu Performa sejajar, dan waktu sampai detik (`HH:MM:SS`) bertanda `server`/`tick`. Rollback: `git revert b4c5f14`. Deploy: lokal sejak 16 Des 14:31 WIB; VPS sejak 2026-12-26
- `2c1ebc4..edf26db` tampilan gaya X: latar hitam pekat, nyaman di laptop, tablet, dan iPhone, dengan menu bawah di HP. Fitur dan logika bot tidak berubah. Detail: [spec](superpowers/specs/2026-12-15-ui-gaya-x-design.md), [plan](superpowers/plans/2026-12-15-ui-gaya-x.md). Rollback: `git revert 2c1ebc4^..edf26db`. Deploy: lokal sejak 16 Des 14:31 WIB; VPS sejak 2026-12-26

### Dokumen
- `9c5fe28` folder `.superpowers/` kembali di-ignore di `.gitignore` dan dilepas dari tracking git (file tetap ada di lokal).
- Catatan diskusi pindah dari MySQL ke SQLite supaya migrasi, backup, export dan import lebih mudah; diputuskan tetap MySQL, tidak ada perubahan kode. (Catatannya dihapus 25 Des 2026.)
- Catatan bug fix di `docs/superpowers/fixes/`, changelog dirapikan jadi ringkasan, mockup brainstorming di `.superpowers/` masuk git.
- `a390b0c` aturan label tingkat kesulitan dan model Claude per task plan di `CLAUDE.md`.
- `2f190d8` baris `Status:` di spec dan plan, daftar di `docs/superpowers/README.md`; spec dan plan 2026-12-14 ditandai Selesai.
- `a39b59a` `CLAUDE.md` berisi aturan kerja (branch dulu, merge setelah disetujui, changelog, test).
- `796c527`, `ae5e8f3` changelog ini dibuat.
- `207db77` panduan VPS dan lokal bisa dijalankan langkah demi langkah oleh agent AI.
- `3612954` deploy berdampingan dengan aplikasi lain di VPS yang sama (subdomain Caddy lewat sslip.io).

## 2026-12-14

Pembuatan awal bot, dikerjakan dari spec dan plan 2026-12-14 ([spec](superpowers/specs/2026-12-14-btc-ai-bot-design.md), [plan](superpowers/plans/2026-12-14-btc-ai-bot.md)). Perbaikan bug di hari ini ditemukan saat pembuatan dan review, sebelum bot jalan, jadi tidak punya file di `fixes/`; detailnya ada di `git show <hash>`.

### Fitur
- `9391325` kerangka proyek, config, model, migrasi, settings.
- `473fcb0` indikator. `f461087` position sizer dan Risk Guard. `110f286` Daily Brake.
- `f5c4db4` paper broker. `4e1cc92` trailing stop. `1fe09d8` performance tracker.
- `5394aa5` market feed dan event hub. `2592364` market context.
- `44c132f` Entry Agent dan Position Manager. `ca21450` trigger watcher. `e352ad9` notifier.
- `1a437f8` AI account runner. `ab52232` baseline T1 (paritas sinyal lama). `9d07196` bot runner dengan recovery dan funding.
- `10c7b31` login, session, CSRF. `c21f4db` web API, websocket, health, entrypoint.
- `3a1f12b` UI shell, login, dashboard live. `2dd3638` halaman Audit, Performa, Setting.
- `08e49d0` tes koneksi Telegram dan model AI di halaman Setting.
- `fdca409` kartu Status live di Dashboard (panggilan AI berjalan, cek berikutnya, watcher, LLM hari ini).

### Perbaikan bug
- `ee643c3` float presisi ganda dan timestamp bigint.
- `15b88f8`, `7528aad` feed: timestamp test realistis, fallback saat backoff dan reset backoff.
- `f147de7` AI runner: konkurensi dan harga segar. `4b70ec9` snapshot trade sebelum await notifikasi.
- `5aa6516` runner: warm-up ATR, replay setelah fill, penulisan state aman per tick.
- `3d4c742` auth: lock lockout, user terlepas, token di-hash.
- `60627c3` websocket TLS lewat certifi.
- `20f868b` tolak angka non-finite dari LLM di schema dan Risk Guard.
- `73d612b` hentikan publish posisi per tick dan badai refetch di dashboard.
- `023eb4b` sambung ulang WS Market Feed yang diam, polling REST selama diam.
- `b8132c5` buang blok `<think>` dan ambil objek JSON terakhir dari balasan LLM.
- `e485f57` agent diberi min R:R live dan jarak guard berbasis ATR.
- `f4a26a0` counterfactual hold: fee entry maker untuk LIMIT dan menit awal ikut dihitung.
- `5b5b120` `replay_candle` abaikan candle yang selesai sebelum order pending ada.
- `14b2275` keputusan AI yang bisa dieksekusi dicatat PENDING sampai Risk Guard menandainya.
- `b27211b` peringatan saat startup bila key atau model LLM belum diatur.
- `51810a3` `seed_demo` menolak database non-demo tanpa `--yes`.
- `6ed21b5` cron backup memakai pipefail supaya dump gagal tidak memicu rotasi.

### Dokumen
- Spec desain, rencana implementasi, arah visual dashboard, data paritas T1, deploy kit, README, backup, deploy lokal macOS, panduan VPS dengan Caddy dan sslip.io.
