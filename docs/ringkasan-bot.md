# Ringkasan btc-ai-bot

Terakhir diperbarui: 2027-01-02 (harga diperiksa ulang bila database gagal, pesan Telegram yang gagal dikirim ulang, T1 tidak masuk lagi setelah restart; sebelumnya: harga yang telat saat pasar ramai dikenali dan keputusan menunggu; sebelumnya: akun Lonjakan terpisah dari AI Perencana, batas risiko gabungan, dan batas berhenti total −10R dihapus; sebelumnya: SL yang berakhir untung ditulis "SL untung" pada data untuk AI; sebelumnya: Rapor keputusan per versi; sebelumnya: AI Perencana ikut tembus rentang 24 jam dengan volume kuat dan menolak yang lemah, menerima ringkasan volume, delta, dan DSS; satu tombol memulai keempat akun; alamat Binance di Setting; sebelumnya: kalimat pembuka semua prompt AI memakai peran trader atau analis profesional, tanpa replay; sebelumnya: tombol Mulai versi baru untuk AI Perencana; sebelumnya: AI Perencana menutup posisi yang melawan lonjakan lalu berbalik arah; sebelumnya: AI Perencana langsung ikut lonjakan harga dengan trailing stop; sebelumnya: AI Perencana tidak masuk melawan lonjakan harga selama 4 jam; sebelumnya: SL kunci untung yang terlalu dekat digeser, bukan ditolak; sebelumnya: AI Perencana melihat letak harga di rentang 24 jam dan hasil searah terakhir; sebelumnya: Rapor keputusan AI Perencana di halaman Performa; sebelumnya: Rapor per akun AI di halaman Performa; sebelumnya: SL dan TP diperiksa pada setiap transaksi MEXC, dan dari candle 1 menit saat WebSocket putus; sebelumnya: skenario AI Perencana tetap berlaku setelah restart; akun paper keempat AI Perencana, belum diuji replay; sebelumnya: backtest tren harian gabungan tidak lolos; cooldown dan re-entry tidak berlaku untuk SL yang sudah untung, EMA200 dari 800 candle, darurat volume hanya bila melawan posisi; funding saat bot mati ikut dihitung, tombol tutup posisi di Dashboard, pemantau bot mati, grafik saldo; sebelumnya: harga yang terlewat saat feed putus diperiksa ulang, Telegram lewat antrean, cek AI yang gagal dikabarkan; sebelumnya: definisi tren harian di prompt Entry Agent disamakan dengan kode, tanpa replay; sebelumnya: model live diganti Claude Haiku 5.5, risiko per trade 1%, menu Proses ditambahkan; sebelumnya: syarat Risk Guard sebelum uang asli dicatat di §8; ide REENTRY dengan konfirmasi 15 menit dicatat di §9.4; pesan Telegram diawali judul BTC AI Bot; tampilan HP dan tablet dirapikan, koneksi AI di Setting jadi satu kartu; Dashboard disusun ulang: harga dan posisi AI paling atas, status satu baris, ketiga akun dalam satu tabel; margin dan hasil USDT di kartu posisi dan Audit; format pesan Telegram dirapikan; ikon info di setiap isian Setting; persiapan VPS: backup, update database, prompt agent; koneksi AI dikelola di halaman Setting; biaya, Telegram, dan alamat MEXC diatur di halaman Setting; notifikasi Telegram saat harga melonjak; setting live: risiko per trade 3%, batas rugi harian 20%; cek level SL tidak lolos replay; scalp SWEEP dan PULLBACK tidak lolos backtest; Position Manager di T1 dilewati; daftar semua strategi yang diuji di [§9](#9-daftar-strategi-dipakai-gagal-dan-ditunda))

Dokumen hidup: strategi, aturan, dan fitur yang **berlaku sekarang**. Setiap perubahan yang mengubah salah satunya ikut memperbarui file ini (aturan di [`CLAUDE.md`](../CLAUDE.md)). Riwayat perubahan ada di [`CHANGELOG.md`](CHANGELOG.md).

## 1. Apa ini

- Bot **paper trading** BTC_USDT futures intraday, data publik MEXC. Tidak ada order sungguhan dan tidak ada API key MEXC.
- Lima akun paper: **AI**, **AI Perencana** (`AIP`, bawaan mati, [§2.5](#25-ai-perencana-akun-terpisah)), **Lonjakan** (`SPK`, tanpa AI, bawaan mati, [§2.6](#26-lonjakan-akun-terpisah)), **T1** (pembanding), dan **T1-LONG** (T1 tanpa short). Modal simulasi awal $1.000 per akun (`paper_start_equity`).
- AI lewat NanoGPT, model `anthropic/claude-haiku-5.5` sejak 27 Des 2026 10:19 WIB (sebelumnya `qwen/qwen3.5-397b-a17b`; diganti tanpa replay, dinilai langsung di paper test). Koneksi AI dikelola di Setting: beberapa koneksi bisa disimpan (OpenAI-compatible atau Anthropic, thinking bawaan/aktif/mati), satu yang dipakai, ganti tanpa restart. API key terenkripsi di database, kuncinya di `data/llm.key`. Setiap keputusan mencatat modelnya, jadi hasil paper bisa dipisah per model.
- Dijalankan di VPS sejak 2026-12-26; bot di Mac dimatikan. Panduannya: [`prompt-agent-vps.md`](prompt-agent-vps.md) (deploy pertama dan update rutin) dan [`database/README.md`](../database/README.md) (backup dan update database).

Pembagian dengan aplikasi lain: **BTC Trade and Investment** untuk spot dan spot plus (leverage ≤10×, patokan cycle). **btc-ai-bot** untuk futures intraday dengan AI.

## 2. Alur keputusan AI

### 2.1 Filter tren di kode (versi hemat)

Setiap candle 1h tutup, sebelum Entry Agent dipanggil, kode menilai tren ([`bot/market/trend.py`](../bot/market/trend.py)):

- **Tren 4h:** naik bila harga > EMA20 > EMA50 (4h), turun bila kebalikannya, selain itu datar.
- **Tren 1d:** naik bila high dan low candle harian tertutup terakhir sama-sama di atas candle 2 hari sebelumnya, turun bila sama-sama di bawah.
- Bila keduanya tidak searah atau datar: Entry Agent **tidak dipanggil** (0 token), tercatat "Filter tren: … Entry Agent tidak dipanggil".
- Bila searah: Entry Agent dipanggil. AI tidak melihat hasil filter ini dan tetap menilai tren sendiri, dengan definisi tren 1d yang sama (candle terakhir dibanding 2 hari sebelumnya). Jawaban yang berlawanan arah dengan filter ditolak (`trend_mismatch`).

### 2.2 Entry Agent

- Semua prompt AI dibuka dengan peran trader atau analis trading profesional berpengalaman yang disiplin menjaga risiko, dan diminta mengutip angka persis dari data serta mengecek ulang sisi dan jarak setiap level (sejak 1 Jan 2027, belum diukur).
- NO_TRADE adalah jawaban bawaan. LONG/SHORT hanya bila: (1) tren 4h searah, (2) tren 1d searah, (3) ada level jelas untuk entry dan SL.
- Sasaran 1–2 trade per hari.
- AI menulis entry, SL, dan TP. Entry dalam 0,1× ATR dari harga sekarang dieksekusi market; lebih jauh jadi order limit di sisi pullback (LONG di bawah harga, SHORT di atas).
- TP minimal `target_rr_min` × jarak SL. SL diletakkan di luar level yang rawan stop hunt.

### 2.3 Re-entry

Setelah SL kena (dan SL itu belum digeser melewati harga masuk), Entry Agent dalam mode REENTRY boleh menilai ulang dalam `reentry_window_minutes` (120 menit). Syarat seleksi sama, risiko tidak dinaikkan.

### 2.4 Position Manager

Dipanggil setiap candle 1h tutup selama ada posisi, dan langsung bila ada pemicu darurat (harga melawan > 1× ATR dari ekstrem 15 menit, harga di 20% terakhir jarak ke SL, atau volume 5 menit > 3× rata-rata 20 candle yang melawan posisi; jeda minimal 15 menit). Pilihan:

| Aksi | Aturan |
|---|---|
| HOLD | — |
| CLOSE_NOW | Hanya menutup posisi. Balik arah (`reverse`, kategori FLIP) dimatikan pemilik 26 Des: usulan AI diabaikan kode. Prompt belum diubah, supaya jawaban Position Manager tetap sebanding |
| PARTIAL_CLOSE | Tutup 50%, sekali per posisi |
| TIGHTEN_SL | SL hanya mendekat, minimal 0,3× ATR dari harga; yang terlalu dekat digeser ke jarak itu selama masih mengunci untung, bukan ditolak. Pada pemicu rutin hanya bila posisi ≥ +1R dan SL baru mengunci > +0,5R |
| RELEASE_TP | Hanya bila ≥ +1,5R, sekali per posisi. SL dikunci minimal +1R, lalu Trailing Stop 1,5× ATR mengikuti setiap candle 1h |

TP tidak bisa diubah selain lewat RELEASE_TP.

### 2.5 AI Perencana (akun terpisah)

Akun paper keempat ([`bot/engine/planner.py`](../bot/engine/planner.py)) yang lebih aktif memakai AI. Bawaan **mati**; dinyalakan di Setting. Belum diuji replay atau backtest, jadi hasilnya dinilai langsung di paper. Akun AI tidak berubah, dan semua akun bisa punya posisi bersamaan, juga berlawanan arah.

1. **Rencana.** Tiap jam, atau saat harga bergerak > 1× ATR 1h dari rencana terakhir (jeda 15 menit, tidak saat ada skenario yang menunggu konfirmasi), AI menulis 1–2 skenario: zona, harga konfirmasi, SL, TP, dan harga batal. Boleh LONG, SHORT, atau keduanya. Filter tren tidak dipakai. AI juga melihat letak harga di rentang 24 jam dan hasil trade terakhir per arah (SL yang berakhir untung ditulis "SL untung"); SHORT di dekat dasar atau LONG di dekat puncak diminta disertai tanda geraknya berlanjut, tetapi tidak ditolak kode ([design](superpowers/specs/2026-12-30-konteks-rentang-aip-design.md)). Setelah lonjakan harga (> 3× ATR dalam 1 jam dan menembus rentang 24 jam), skenario yang melawan arahnya ditolak selama 4 jam ([design](superpowers/specs/2026-12-31-larangan-lawan-lonjakan-design.md)).
2. **Entry oleh kode.** Harga menyentuh zona, lalu candle 15m tutup melewati harga konfirmasi: kode langsung masuk market. Harga batal yang tersentuh lebih dulu mengakhiri skenario. Skenario berlaku 2 jam kecuali diperpanjang AI.
3. **Pengelolaan tiap 15 menit** dengan aksi yang sama seperti §2.4, ditambah `ADD`: menambah 50% ukuran awal, sekali, mulai +1R. SL seluruh posisi langsung dipindah sehingga mengunci minimal +0,5R.
4. **Tembus bervolume lemah ditolak.** Skenario yang candle konfirmasinya tutup di luar rentang 24 jam dengan volume di bawah 2,5× berakhir, lalu rencana baru diminta. Pullback dan level di dalam rentang tidak terkena.
5. **Ringkasan untuk AI.** Volume 1 dan 4 jam dibanding 7 hari, delta (CVD) 1, 4, dan 24 jam dari spot Binance, serta DSS Bressert 1 dan 4 jam. Hanya latar; kode tidak memakai delta dan DSS. Akun AI tidak menerimanya.

Jumlah panggilan AI naik: sekitar 24 per hari tanpa posisi, sampai 96 per hari bila posisi terus terbuka. Desain: [spec](superpowers/specs/2026-12-28-ai-perencana-design.md).

### 2.6 Lonjakan (akun terpisah)

Akun paper tanpa AI ([`bot/engine/follow.py`](../bot/engine/follow.py)) dengan saldo, Daily Brake, versi, dan Setting sendiri. Bawaan **mati**. Sebelum 2 Jan 2027 kedua aturan ini berjalan di akun AI Perencana, sehingga AI tidak bisa membuat skenario selama posisinya terbuka. Trade lama tetap di AI Perencana dan tetap di-trailing sampai selesai. Desain: [spec](superpowers/specs/2027-01-02-akun-lonjakan-design.md).

1. **Ikut lonjakan (`SPIKE`).** Saat harga bergerak > 3× ATR dalam 1 jam dan menembus rentang 24 jam, kode langsung masuk market searah gerak itu: SL awal 2× ATR, tanpa TP, trailing berjarak 2× risiko awal digeser tiap 5 menit, maksimal 72 jam. Satu entry per arah tiap 4 jam, tidak dikejar bila sudah lewat 3 menit. Posisi Lonjakan atau AI Perencana yang melawan lonjakan ditutup lebih dulu, hanya bila Lonjakan memang boleh masuk. Posisi akun AI tidak disentuh ([design](superpowers/specs/2026-12-31-ikut-lonjakan-design.md)).
2. **Ikut tembus volume kuat (`VOLUME`).** Candle 15 menit tutup di luar rentang 24 jam dengan volume 1 jam minimal 2,5× rata-rata 7 hari: masuk searah dengan SL, trailing, dan batas waktu yang sama. Jeda 4 jam per arah dihitung bersama lonjakan. Tidak menutup atau membalik posisi mana pun ([design](superpowers/specs/2027-01-01-tembus-volume-design.md)).
3. **Urutan.** Di setiap candle 15 menit, Lonjakan diperiksa dulu, lalu AI Perencana. Skenario searah yang dikonfirmasi candle yang sama diakhiri dan rencana baru diminta, supaya satu gerak tidak dibeli dua kali.
4. **Risiko gabungan.** Risiko posisi terbuka AI Perencana dan Lonjakan dijumlahkan, arah apa pun, maksimal 1,5% (`combined_risk_pct`, masing-masing dari saldo akunnya). Posisi kedua dikecilkan, atau ditolak bila sisanya di bawah 0,1%. SL di harga masuk atau lebih baik dihitung nol. Tambah posisi (`ADD`) tidak dibatasi.

Bila posisi Lonjakan dan AI Perencana sama-sama melawan lonjakan, posisi Lonjakan ditutup dulu. Bila ruginya membuat Daily Brake habis, tidak ada entry baru dan posisi AI Perencana dibiarkan.

Ikut lonjakan dan ikut tembus volume dinilai terpisah, setelah 20 trade per versi.

## 3. Aturan keras di kode

AI tidak bisa melewati aturan ini; jawaban yang melanggar dibuang. Nilai di bawah adalah setting live per 2026-12-24, kecuali risiko per trade (27 Des) (bisa diubah di halaman Setting tanpa restart; default ada di [`bot/settings_store.py`](../bot/settings_store.py)).

| Aturan | Nilai live | Default |
|---|---|---|
| Risiko per trade | 1% saldo sejak 27 Des (3% pada 24–27 Des) | 1% |
| Jarak SL | 0,5–3× ATR14 1h | — |
| R:R minimal | 1,5 | 1,5 |
| Leverage | terkecil yang cukup untuk ukuran posisi, maks 50×, likuidasi harus di luar SL | maks 20× |
| Entry per hari | maks 10 | 5 |
| Rugi berturut-turut | berhenti setelah 3 | 3 |
| Rugi harian | berhenti di 20% (sebelumnya 10%) | 5% |
| Jeda setelah SL yang rugi | 120 menit (kecuali lewat re-entry) | 120 |
| Lama posisi | maks 24 jam | 24 |

Risiko 3% berlaku mulai trade AI #14 (24 Des 14:00 WIB) sampai diturunkan lagi ke 1% pada 27 Des; hasil lama dan baru dibandingkan dengan R, bukan USDT.

**AI Perencana** punya batas sendiri yang diatur di Setting, grup AI Perencana (bawaan: risiko 1% per trade, maks 4 entry dan 3 rugi berturut per hari). **Lonjakan** juga punya batas sendiri di grup Lonjakan dengan angka bawaan yang sama. Jumlah risiko posisi terbuka kedua akun itu dibatasi 1,5% ([§2.6](#26-lonjakan-akun-terpisah)). Yang tetap di kode: tanpa cooldown, dan R:R minimal AI Perencana dihitung setelah fee dan slippage. Tidak ada batas berhenti total: saat hasil satu versi mencapai −10R, Telegram mengabarkan sekali dan bot tetap membuka posisi. Yang menahan entry hanya Daily Brake. Rugi harian, maks leverage, R:R minimal, dan lama posisi mengikuti Setting.

Hari dihitung per hari WIB. Biaya simulasi default: taker 0,02%, maker 0%, slippage 0,02%, funding dihitung. Biaya bisa diubah di Setting dan langsung dipakai semua akun, termasuk saat menutup posisi yang sudah terbuka, jadi catat tanggalnya kalau diubah di tengah paper test. Replay baru juga memakai biaya, buffer likuidasi, dan MMR cadangan dari Setting (tercatat di `meta.json`); bandingkan dua replay hanya kalau biayanya sama.

## 4. Pembanding: T1 Baseline

Strategi tanpa AI di akun paper terpisah ([`bot/engine/t1_baseline.py`](../bot/engine/t1_baseline.py)): breakout Donchian 55 candle 4h, SL 2× ATR, TP 5R, maks 7 hari, tanpa Daily Brake. Dipakai untuk mengukur apakah AI lebih baik daripada aturan sederhana.

**T1-LONG** (akun `T1L`, aktif di lokal sejak 21 Des 20:23 WIB): aturan T1 persis, tetapi hanya long. Backtest resmi: PF 1,49 IS / 1,48 OOS, +0,317R/trade (T1 +0,142), drawdown OOS 7,2R, rata-rata hold ±3 hari, ±2,6 trade per bulan. Dijalankan di paper untuk diuji di data live, karena backtest hanya punya 59 trade OOS dan datanya didominasi pasar naik. Tidak dipakai untuk menilai AI.

## 5. Fitur

- **Web app berlogin** (`http://127.0.0.1:8001`):
  - Dashboard: paling atas harga dan posisi AI (R berjalan, perkiraan USDT, letak harga di antara SL terkini dan TP); status satu baris yang menjadi kotak merah saat ada masalah (feed putus, harga berhenti, proses bot bermasalah, AI gagal menjawab), dengan rincian yang bisa dibuka; chart; rincian posisi AI (margin, size, umur, alasan); Daily Brake akun AI, AI Perencana, dan Lonjakan, selalu tampil dengan tombol reset sendiri; tabel perbandingan semua akun yang barisnya bisa dibuka; aktivitas dalam kalimat biasa dengan akun dan nomor trade, bisa dibuka ke Audit. Pilihan akun AI, AI Perencana, atau Lonjakan di atas chart menentukan posisi dan chart yang tampil; zona skenario AI Perencana digambar di chart. Tombol "Tutup posisi" dan "Batalkan order" hanya untuk ketiga akun itu, dengan konfirmasi; tidak memicu cooldown atau re-entry.
  - Proses: ruang kontrol 3D (jadwal bot mengorbit AI dengan waktu asli), keadaan bot sekarang, linimasa aktivitas live, tahap keputusan (Daily Brake, data, filter tren, AI, Risk Guard), dan jadwal. Bisa dilihat untuk akun AI, AI Perencana, atau Lonjakan (tanpa tahap AI). Semua aturan tampil dengan nilai, penjelasan, dan cara mengubahnya (Setting atau kode); perubahannya tercatat otomatis. Hanya membaca. Aktivitas disimpan di memori, jadi mulai kosong setelah restart. Aturan didaftarkan di [`bot/rules.py`](../bot/rules.py).
  - Audit: setiap keputusan AI dengan prompt, jawaban, dan alasan penolakan Risk Guard; tiap trade menampilkan hasil, harga keluar, leverage, size, dan margin. Jam yang dilewati filter tren disembunyikan secara bawaan, dan baris lamanya dimuat bertahap. Daftar trade tampil 20 per halaman.
  - Performa: grafik saldo per akun, R per trade dengan fee API MEXC untuk AI, AI Perencana, dan Lonjakan, Rapor per akun AI (dinilai setelah 50 trade untuk AI dan 30 trade untuk AI Perencana; layak dilanjutkan bila rata-rata R dengan fee API MEXC di atas 0, dan AI Perencana juga harus lebih baik dari akun AI di tanggal yang sama; T1 dan T1-LONG hanya pembanding), Rapor Lonjakan (ikut lonjakan dan ikut tembus volume dipisah, serta rally dan crash yang tertangkap, terlewat, atau ditolak dari sisi akun itu), Rapor keputusan AI Perencana (skenario yang masuk vs ditolak atau batal vs aturan tanpa AI, serta rally dan crash yang tertangkap atau terlewat, hanya dari posisi AI Perencana sendiri; simulasi, dihitung per versi dengan pilihan versi lama, disimpulkan setelah 20 hasil per kelompok), Position Manager vs hold (counterfactual, termasuk funding).
  - Setting: setiap isian punya ikon i berisi penjelasannya (hover atau klik); dikelompokkan dan terlipat (Risiko, Waktu, AI Perencana, Lonjakan, Simulasi paper, Telegram, MEXC & Binance dengan toggle hapus token dan chat ID), dan Kelola koneksi AI (tabel: tambah, tes, pakai, ubah, hapus). Kartu kanan menampilkan koneksi AI yang dipakai dengan tombol Tes, plus tes Telegram. Biaya simulasi, buffer likuidasi, MMR cadangan, Telegram, serta alamat MEXC dan Binance disimpan di database ([`bot/env_settings.py`](../bot/env_settings.py)): nilai `.env` disalin sekali saat start pertama, sesudah itu Setting yang berlaku. Alamat MEXC dan MMR cadangan butuh restart; alamat Binance langsung berlaku. **Mulai versi baru** ada sendiri untuk AI Perencana dan Lonjakan. **Mulai periode baru** memulai semua akun bersama: semua posisi ditutup di harga live (`PERIOD_END`), order dibatalkan, saldo, Daily Brake, dan skenario mulai dari awal, dan versi baru AI Perencana dan Lonjakan ikut dimulai bila versi yang berjalan sudah punya trade. Token dan chat ID Telegram tidak pernah ditampilkan lagi setelah disimpan.
- **Sumber data:** semua yang live (harga, chart, candle, funding, volume untuk aturan) dari MEXC. Satu-satunya data live dari Binance adalah delta (CVD) untuk AI Perencana, karena candle MEXC tidak memisahkan beli dan jual: server harus bisa membuka `data-api.binance.vision`, atau alamat lain yang diisi di Setting. Bila tidak bisa, delta kosong dan bot tetap jalan. Selain itu Binance hanya untuk backtest dan replay; dijaga oleh tes.
- **Telegram:** notifikasi order, posisi terisi, keluar, kedaluwarsa, aksi Position Manager, penolakan Risk Guard, Daily Brake, dan error. Setiap pesan diawali judul **BTC AI Bot** (bot Telegram dipakai bersama BTC Crypto Trade and Investment). Baris di bawahnya (tebal) berisi akun, arah, nomor trade, kejadian, dan harga atau hasil, lalu rincian satu info per baris; format ada di [`bot/notifier.py`](../bot/notifier.py), dan feed aktivitas Dashboard memakai teks yang sama tanpa judul. Juga lonjakan harga: dicek tiap candle 15m tutup, dikirim bila gerak 1 jam terakhir > 3× ATR 1h dan close menembus high/low 24 jam, maksimal satu per arah tiap 4 jam ([`bot/engine/spike.py`](../bot/engine/spike.py)). Pesan ini hanya info; entry-nya dikerjakan akun Lonjakan bila menyala. Pesan yang gagal terkirim dicoba lagi dengan jeda 5 detik sampai 5 menit selama 24 jam; setelah koneksi habis waktu, pesan yang sama bisa sampai dua kali.
- **Harga live:** SL, TP, dan entry semua akun diperiksa pada setiap transaksi MEXC (`push.deal`), jadi sentuhan singkat ikut dihitung. Harga ticker hanya cadangan bila tidak ada transaksi lebih dari 5 detik. Saat WebSocket putus dan harga datang dari REST, masa tanpa transaksi diperiksa dari candle 1 menit sebelum harga berikutnya dipakai.
- **Harga telat:** saat transaksi terlalu ramai, harga bisa sampai terlambat. Di atas 15 detik, entry, perubahan SL, level T1, dan tombol manual menunggu harga terkini, sedangkan SL dan TP tetap diperiksa berurutan. Bila harga telat lebih dari 1 menit, atau telatnya berlangsung lebih dari 1 menit, jawaban AI yang tertahan dibatalkan. Di atas 1 menit, Telegram mengabarkan "telat", bukan "putus".
- **Pemulihan harga:** candle 1m yang terlewat diputar ulang saat start dan setiap kali harga putus lebih dari 60 detik. Selama itu entry baru, trailing, dan level T1 menunggu. Bila candle tidak didapat 5 menit setelah harga kembali, harga live diproses lagi dan Telegram memberi tahu. Skenario AI Perencana ikut diperiksa dari candle yang sama dan tetap berlaku; dihapus hanya bila konfirmasinya terlewat atau candle-nya tidak lengkap. Cek per jam yang terlewat karena restart disusulkan paling lama 15 menit setelah jamnya.
- **Database gagal:** bila pemrosesan harga sebuah akun gagal, misalnya database mati sebentar, masa itu diperiksa ulang dari candle 1 menit seperti saat harga putus, jadi SL dan TP yang tersentuh tidak terlewat. Selama itu perubahan SL, entry, dan level T1 akun tersebut menunggu paling lama 2 menit; akun lain tetap jalan.
- **Funding:** dibebankan sekali per jatuh tempo dengan rate MEXC, termasuk yang jatuh saat bot mati.
- **Pemantau di luar bot:** layanan `btc-ai-bot-watch` ([`bot/watch.py`](../bot/watch.py)) membaca `/api/health` tiap menit; tidak sehat 3 kali berturut-turut mengirim Telegram, dan sekali lagi saat normal. Ikut mati bila VPS mati seluruhnya.
- **Data pasar gagal atau basi:** diminta ulang; bila tetap gagal, cek AI tercatat gagal di Audit dan Telegram memberi tahu sekali per gangguan.
- **Alat riset (tidak dipakai bot live):**
  - `python -m bot.replay`: menguji AI di 4 jendela historis 14 hari (naik, turun, sideways, volatil) dengan mesin bot asli. Bisa pause/lanjut: `run --resume data/replay/<run_id> --yes`. Lihat [README](../README.md#replay-historis).
  - `python -m bot.backtest`: menguji strategi tanpa AI di data 2020–2025 dalam hitungan detik.
  - `python -m bot.backtest scalp`: menguji scalp SWEEP dan PULLBACK dengan fee API MEXC.
  - `python -m bot.backtest alt-data` lalu `alt-run`: menguji T1-LONG di banyak alt sekaligus (data ±1,2 GB di `data/alt/`).

## 6. Status dan hasil terakhir

| | Nilai |
|---|---|
| Paper test | Jalan lagi sejak 21 Des 10:58 WIB (sempat berhenti 17 Des 21:00 karena kuota NanoGPT habis) |
| Saldo paper (21 Des) | AI $1.010,68 · T1 $989,69 · T1-LONG $1.000 (mulai 21 Des 20:23 WIB) |
| Replay versi hemat (2 seed, 56 hari) | 20–21 trade, rata-rata +0,015R/trade, drawdown 3–4R, token −60% vs versi sebelumnya |
| Replay jalur breakout AI (23 Des) | Tidak lolos: 97 trade, −0,046R per trade; AI ikut di hampir semua lonjakan. [Detail](superpowers/specs/2026-12-23-ai-breakout-design.md) |
| Replay cek level SL (24 Des) | Tidak lolos: 21 trade, −0,348R per trade vs patokan +0,014R. [Detail](superpowers/specs/2026-12-24-cek-level-sl-design.md) |
| T1 di replay | +0,385R/trade |
| Perkiraan frekuensi | ±0,4 trade per hari |
| Backtest VBO tanpa AI (21 Des) | Tidak lolos: PF 1,95 IS / 1,24 OOS, 90 trade OOS, +0,080R/trade (T1 +0,142), hold ±9 jam; dibatasi 5 jam edge hilang. [Detail](superpowers/specs/2026-12-21-backtest-vbo-design.md) |
| Backtest T1-LONG tanpa AI (21 Des) | Lolos 5/6 kriteria: PF 1,49 IS / 1,48 OOS, +0,317R/trade (T1 +0,142), DD OOS 7,2R; gagal hanya 59 trade OOS (< 100). Data didominasi pasar naik, 2022 −5,7R. [Detail](superpowers/specs/2026-12-21-backtest-t1-long-design.md) |
| T1-LONG BTC di data baru, Des 2025–Nov 2026 (fee API MEXC) | Rugi: 27 trade, PF 0,69, −6,9R, drawdown 14,3R. Sampel kecil |
| Backtest T1-LONG di 30 alt (22 Des) | Tidak lolos: OOS 319 trade, PF 0,90, −0,076R/trade. [Detail](superpowers/specs/2026-12-22-backtest-alt-design.md) |

Kesimpulan saat ini: AI masih di sekitar impas dan belum mengalahkan T1. Fokus: pantau paper test, perbaikan diuji dulu lewat replay (satu perubahan per replay, 2 seed).

## 7. Riwayat versi strategi Entry

| Tanggal | Versi | Hasil replay | Status |
|---|---|---|---|
| 2026-12-17 | prompt-v1 | −0,154 / −0,067R per trade | Diganti |
| 2026-12-17 | entry-tighten (selektif tren 4h+1d, TIGHTEN_SL ≥ +1R) | −0,035 / +0,027R, DD 8,4 / 6,9R | Diganti |
| 2026-12-17 | filter tren di kode, AI disuruh tidak menilai ulang | −0,254 / −0,232R, DD 24R | Tidak lolos |
| 2026-12-21 | versi hemat (filter kode hanya melewati jam, prompt entry-tighten utuh) | +0,103 / −0,070R, DD 3,0 / 3,8R | **Aktif** |
| 2026-12-23 | tambahan jalur breakout (22 jendela bulanan, 1 seed) | −0,046R, DD 13,6R (tanpa AI +0,061R) | Tidak lolos, tidak di-merge |
| 2026-12-24 | cek level dasar SL (AI menyebut level, kode memeriksa) | −0,320 / −0,365R, DD 4,9 / 5,5R | Tidak lolos, tidak di-merge |

## 8. Rencana berikutnya

### Syarat Risk Guard sebelum uang asli (dicatat 2026-12-26, belum dikerjakan)

Kode Risk Guard sudah dicek dengan 300 ribu usulan entry acak: 17.955 lolos, tidak ada yang melanggar aturan arah, jarak SL, R:R, ukuran risiko, leverage, atau likuidasi. Celahnya ada di aturan. Selama paper test aturannya tidak diubah, supaya hasilnya tetap sebanding. Keempat hal ini wajib selesai sebelum bot memakai uang asli. Angka usulan diputuskan pemilik saat dikerjakan.

| No | Celah sekarang | Usulan |
|---|---|---|
| 1 | Biaya tidak dihitung. Risiko 3% menjadi 3,2–4,6% dengan fee simulasi dan 3,5–7,0% dengan fee API MEXC (tabel di bawah) | Ukuran posisi menghitung fee dan slippage, sehingga rugi di SL maksimal tetap 3%. Entry ditolak bila R:R bersih terlalu kecil |
| 2 | Tidak ada batas penurunan total. Hitungan 3 rugi berturut-turut mulai lagi tiap hari WIB, jadi tiga hari buruk bisa berarti turun ±25% | Entry berhenti bila saldo turun 20% dari puncak, sampai pemilik menyalakan lagi |
| 3 | Batas rugi harian 20% hampir tidak pernah aktif: 3 rugi berturut-turut berhenti duluan di ±10%. Saat rugi sudah 19%, entry baru masih diizinkan | Batas 10%, dan risiko trade berikutnya ikut dihitung |
| 4 | Margin bisa memakai 100% saldo, sehingga order asli bisa ditolak karena tidak ada sisa untuk fee | Margin maksimal 90% saldo |

Contoh celah 1, dengan TP di batas minimum 1,5R dan risiko 3%:

| Kondisi | Rugi di SL (simulasi / MEXC) | R:R bersih (simulasi / MEXC) |
|---|---|---|
| ATR 1h 1,1% harga, SL 1× ATR | 3,2% / 3,5% | 1,36 / 1,15 |
| ATR 1h 0,6% harga, SL 0,5× ATR | 3,8% / 5,0% | 1,08 / 0,58 |
| ATR 1h 0,3% harga, SL 0,5× ATR | 4,6% / 7,0% | 0,80 / 0,19 |

Fee API MEXC di hitungan ini: maker 0,06%, taker 0,08%, slippage 0,02%; angkanya masih perlu dicek di akun. ATR di bawah 0,3% terjadi di 9% jam pada 2025.

### Bot alt coin (ditunda; backtest tanpa AI 2026-12-22 tidak lolos)

**Status:** langkah uji pertama selesai dan **tidak lolos**: T1-LONG di 30 alt teratas PF 0,90 dan −0,076R per trade di 2024–Nov 2025 ([hasil](superpowers/specs/2026-12-22-backtest-alt-design.md)). Akun paper, AI, dan order MEXC untuk alt tidak dilanjutkan dengan strategi ini; perlu ide strategi lain yang lolos backtest dulu.

**Sumber data:** MEXC untuk semua yang live (harga, chart, paper, dan nanti order lewat API); Binance hanya untuk candle historis backtest.

**Fee:** order lewat API MEXC tercatat maker 0,06% / taker 0,08% (sumber kedua, perlu dicek di akun), lebih mahal dari simulasi bot sekarang (0% / 0,02%).

Ide: agent ketiga yang mencari peluang di alt coin, lalu kandidatnya dinilai Entry Agent dan dikelola Position Manager.

```
Scanner (kode) → 1–3 kandidat alt terbaik → Entry Agent → Position Manager
```

**Syarat mulai:** AI di BTC sudah stabil dan lancar, yaitu terbukti profit di paper test dan replay (minimal mendekati atau melewati T1), tanpa bug yang mengganggu.

**Arah desain yang sudah disepakati:**
- Scanner berupa **kode**, bukan AI (memindai banyak koin dengan AI terlalu mahal). Contoh saringan: tren 4h+1d searah, volume naik, lebih kuat dari BTC. AI hanya menilai 1–3 kandidat teratas.
- **Tren BTC sebagai filter** untuk alt (misalnya long alt hanya bila tren BTC tidak turun).

**Yang perlu dirancang nanti:**
- Kode sekarang khusus satu simbol (BTC_USDT) dan satu posisi per akun: perlu banyak simbol, batas posisi bersamaan, dan risiko gabungan (beberapa posisi alt pada dasarnya satu taruhan arah pasar).
- Biaya alt lebih besar: spread lebar, wick panjang, funding bisa ekstrem.

**Urutan uji:** (1) ide alt diuji tanpa AI dulu dengan `bot.backtest` (filter tren BTC + kekuatan relatif alt), (2) bila ada edge, brainstorm dan spec, (3) baru tambah scanner dan AI, diuji lewat replay.

## 9. Daftar strategi: dipakai, gagal, dan ditunda

Satu tempat untuk mengecek apakah sebuah ide sudah pernah diuji. Setiap ide baru yang selesai diuji ditambahkan di sini, termasuk yang gagal. R = hasil dibagi risiko awal trade. PF = total untung dibagi total rugi. IS = data untuk mencari parameter (2020–2023), OOS = data uji (2024–2025).

### 9.1 Dipakai sekarang

| Strategi | Akun | Bukti | Catatan |
|---|---|---|---|
| Entry selektif + filter tren hemat + Position Manager ([§2](#2-alur-keputusan-ai)) | AI | Replay 41 trade, +0,015R per trade | Masih sekitar impas, belum mengalahkan T1 |
| AI Perencana: AI menulis skenario, kode masuk saat terkonfirmasi ([§2.5](#25-ai-perencana-akun-terpisah)) | AIP | Belum ada | Bawaan mati, tanpa replay. Dinilai setelah 30 trade; peringatan Telegram di −10R per versi, tidak berhenti sendiri |
| Ikut tembus rentang 24 jam dengan volume kuat, tanpa AI ([§2.6](#26-lonjakan-akun-terpisah)) | SPK | Backtest volume ≥ 3× Binance: PF 1,49 IS / 1,36 OOS, +0,199R OOS; fee API MEXC PF 1,16, +0,097R OOS, 229 trade | Datanya sudah pernah dilihat saat mencari ambang. Hasil melemah di 2025–2026, jadi belum layak untuk uang asli |
| T1: breakout Donchian 55 candle 4h ([§4](#4-pembanding-t1-baseline)) | T1 | PF 1,18 IS / 1,21 OOS | Pembanding |
| T1-LONG: T1 tanpa short ([§4](#4-pembanding-t1-baseline)) | T1L | PF 1,49 IS / 1,48 OOS | Hanya 59 trade OOS; rugi −6,9R di data Des 2025–Nov 2026 |

### 9.2 Gagal atau tidak diterima

| Tanggal | Ide | Cara uji | Hasil | Pelajaran |
|---|---|---|---|---|
| 17 Des | Prompt awal, AI bebas entry (prompt-v1) | Replay 2 seed | −0,154 / −0,067R per trade | ±4 trade per hari terlalu banyak; kualitas entry masalah utama |
| 17 Des | Filter tren di kode, AI disuruh tidak menilai ulang tren | Replay 2 seed | −0,254 / −0,232R, DD 24R | AI menganggap arah yang diizinkan sebagai ajakan masuk |
| 19 Des | R1: aturan Entry Agent dijadikan kode, tanpa AI | Backtest | PF 0,94 IS / 0,93 OOS | Aturan entry-nya sendiri tidak punya edge |
| 19 Des | R1-NY: hanya sesi New York, maks 5 jam | Backtest | PF 0,90 IS / 0,64 OOS | Hold pendek kalah oleh biaya |
| 21 Des | VBO: volatility breakout harian | Backtest | PF 1,95 IS / 1,24 OOS, 90 trade OOS, +0,080R | R per trade di bawah T1; dibatasi 5 jam edge hilang |
| 22 Des | T1-LONG di 30 alt coin | Backtest | OOS 319 trade, PF 0,90, −0,076R | Bukan masalah biaya; idenya tidak jalan di alt |
| 23 Des | Breakout AI: AI dipanggil saat harga melonjak > 3× ATR | Replay 1 seed, 22 jendela | −0,046R (tanpa AI +0,061R) | AI ikut di hampir semua lonjakan, tidak memilih |
| 24 Des | Scalp SWEEP: level sesi/kemarin ditembus lalu harga balik (15m) | Backtest, fee API MEXC | PF 0,75 IS / 0,54 OOS, −0,225R OOS | Win rate sampai 54% pun tetap rugi; biaya ±0,17R per trade. [Detail](superpowers/specs/2026-12-24-backtest-scalp-design.md) |
| 24 Des | Scalp PULLBACK: mundur ke EMA20 15m searah tren | Backtest, fee API MEXC | PF 0,59 IS / 0,60 OOS, −0,182R OOS | Hampir tidak ada edge bahkan sebelum biaya |
| 24 Des | Cek level SL: AI wajib menyebut level SL yang benar | Replay 2 seed | −0,320 / −0,365R | Alasan yang benar tidak membuat entry lebih baik |
| 28 Des | Definisi tren 1d di prompt disamakan dengan kode | Langsung di paper, tanpa replay (keputusan pemilik) | Belum ada | Haiku menolak 18 dari 18 kali karena membandingkan dengan hari sebelumnya |
| 28 Des | TREN-1D: gabungan breakout harian 20/50/100 hari, posisi bertahap, LONG dan LONG+SHORT | Backtest sekali, 2017 – Nov 2026, fee API MEXC | LONG: Sharpe 1,23 / 0,80 / 0,41 (2017–19 / 2020–23 / 2024–26), DD 27,5%. LONG+SHORT: 0,99 / 0,46 / 0,18, DD 39,7% | Tren harian mengurangi penurunan saldo, tetapi melemah di data terbaru; short menurunkan hasil. [Detail](superpowers/specs/2026-12-28-backtest-tren-harian-design.md) |

Uji cepat (skrip sementara, bukan uji resmi `bot.backtest`), semuanya tidak lolos:

| Tanggal | Ide | Hasil |
|---|---|---|
| 19 Des | Teori cycle (DCL/WCL) untuk arah intraday, scalp di DCL, dan filter T1 | Tidak ada edge intraday; sebagai filter T1 tidak menambah apa pun selain membuang short |
| 21 Des | Momentum intraday, premium index ekstrem, RSI(2) 1h, musiman jam | PF OOS di bawah 1 |
| 21 Des | Opening range breakout New York | PF OOS 1,20 dengan fee MEXC simulasi, ±1,0 dengan fee Binance |
| 26 Des | Re-entry setelah SL dengan konfirmasi candle 15 menit | −0,48R di 22 kasus SL replay; −0,09R, PF 0,86 di 1.601 kasus 2020–2025, semua tahun rugi |

### 9.3 Dianalisa, tidak diubah

| Tanggal | Pertanyaan | Temuan | Keputusan |
|---|---|---|---|
| 24 Des | Apakah filter perlu dilonggarkan supaya trade lebih sering? | Jam yang dilewati AI, bila dimasuki (SL 1× ATR, TP 1,7×), rata-rata −0,11 sampai −0,13R di replay dan −0,95R di live 21–24 Des (19 jam) | Tidak dilonggarkan |
| 24 Des | Apakah SL lebih baik di luar swing 6, 12, atau 24 jam? | Tidak lebih baik secara konsisten | SL tidak dipindah |
| 24 Des | Apakah AI menutup posisi terlalu cepat? | 406 penutupan di 11 run. Dekat SL: +0,01R (netral). Gerak tajam melawan posisi: −0,27R dari 105 trade, tetapi 87% dari satu jendela (`naik-1`) dan rentang kemungkinannya mencakup nol. Empat penutupan live menghemat 0,80R | Position Manager tidak diubah |

### 9.4 Ditunda, belum diuji

| Ide | Alasan ditunda |
|---|---|
| Mode scalp dengan aturan lain | SWEEP dan PULLBACK sudah gagal (§9.2). Pada SL 0,3%, biaya ±0,13R untuk fee simulasi saja, ±0,67R dengan fee API MEXC dan slippage |
| Bot alt coin dengan AI ([§8](#8-rencana-berikutnya)) | Menunggu AI di BTC profit dan ide alt lain yang lolos backtest |
| REENTRY menunggu konfirmasi: AI ditanya setelah candle 15 menit tutup kembali melewati level SL, bukan saat harga pertama kali menyentuhnya | Sekarang AI ditanya sekali per SL, kadang di menit yang sama dengan SL, saat arah belum jelas. Kasusnya jarang: 5 panggilan di 2 replay versi aktif, semuanya NO_TRADE, dan 0 trade REENTRY di live per 26 Des. Di replay versi lama, 21 trade REENTRY rata-rata −0,66R. Pemilik memilih langsung paper tanpa replay, di akun terpisah; [usulan](superpowers/specs/2026-12-26-paper-reentry-design.md). Cek cepat tanpa AI tidak lolos (lihat §9.2), disarankan batal, menunggu keputusan pemilik |
| Ganti model ke Claude API | Ditunda pemilik 19 Des; lihat [efisiensi-llm.md](efisiensi-llm.md) |

### 9.5 Dilewati, tidak dikerjakan

| Tanggal | Ide | Alasan |
|---|---|---|
| 24 Des | Position Manager AI di posisi T1 (keputusan pemilik; belum pernah diuji) | Merusak T1 sebagai pembanding tanpa AI. T1 hidup dari sedikit profit besar (TP 5R, hold ±80 jam), sedangkan Position Manager bisa memotongnya sejak +1R. Belum ada bukti AI menambah hasil lewat penutupan dini (§9.3). Mahal diuji: ±80 panggilan AI per trade, dan T1 hanya 4–5 trade per bulan |

### 9.6 Aturan untuk ide berikutnya

- Cek daftar ini dulu. Ide yang gagal tidak disetel ulang di data yang sama.
- Ide tanpa AI diuji dulu lewat `bot.backtest`; perubahan AI lewat replay, satu perubahan per replay, 2 seed.
- Utamakan jendela pasar yang belum pernah dipakai. Empat jendela replay sekarang sudah dipakai berkali-kali.
