# Akun Lonjakan terpisah dari AI Perencana

Status: Selesai 2027-01-02 (`119a125`..`8b903f9`), di VPS sejak 2 Jan 06:06 ([plan](../plans/2027-01-02-akun-lonjakan.md))

## 1. Kenapa

AI Perencana (AIP) hanya boleh punya satu posisi. Selama posisi ikut lonjakan (`SPIKE`) atau ikut tembus volume kuat (`VOLUME`) terbuka, AIP tidak menulis rencana, jadi peluang lain terlewat. Pemilik ingin AIP tetap lincah.

**Berhasil bila:** AIP tetap menulis dan memasuki skenario saat posisi lonjakan terbuka, hasil skenario AI dan hasil aturan kode bisa dinilai terpisah, dan risiko dua posisi bersamaan dibatasi kode.

**Tidak termasuk:** perubahan syarat masuk, SL, dan trailing `SPIKE` dan `VOLUME`; perubahan prompt AI; akun AI, T1, dan T1-LONG; order asli di MEXC.

## 2. Pilihan yang dipertimbangkan

| Pilihan | Kenapa dipilih atau tidak |
|---|---|
| **A. Akun paper terpisah (dipilih pemilik, 2 Jan 2027)** | Keduanya jalan bersamaan, hasilnya terpisah, dan cocok dengan rencana live satu sub-akun MEXC per strategi |
| B. Dua posisi dalam satu akun | Seluruh kode menganggap satu akun satu posisi, dan di MEXC perlu mode hedge |
| C. Tutup posisi lonjakan yang masih rugi setelah 8 jam | Waktu terhalang hanya turun dari 16% ke 13% |
| D. Dibiarkan | Peluang tetap terlewat |

## 3. Dasar pengukuran

Skrip di `data/riset/` (tidak masuk git): `lonjakan_lama.py` dan `lonjakan_batas.py`. Candle 15 menit Binance spot, Agustus 2017 sampai 1 Jan 2027, satu posisi sekaligus, tanpa funding, volume minimal 3× (setara 2,5× di MEXC). Balik arah tidak dimodelkan.

- **`SPIKE` saja:** sekitar 97 trade per tahun, rata-rata 14 jam, menahan akun 16% waktu.
- **`SPIKE` dan `VOLUME`:** sekitar 122 trade per tahun, menahan akun **23% waktu**.

| Biaya | Periode | Trade | R per trade | Drawdown | Kena −10R dalam 100 trade | Kena −15R | Kena −20R |
|---|---|---|---|---|---|---|---|
| Simulasi 0,04% per sisi | semua | 1.148 | +0,21 | 18,7R | 12% | 2% | 0% |
| Simulasi | sejak 2024 | 422 | +0,11 | 17,3R | 19% | 1% | 0% |
| API MEXC 0,10% per sisi | semua | 1.148 | +0,10 | 40,3R | 33% | 13% | 4% |
| API MEXC | sejak 2024 | 422 | **−0,02** | 40,3R | 58% | 24% | 12% |

Persentase kena batas tidak lagi dipakai sebagai aturan (§4.5), hanya gambaran besar ayunannya. Persentase itu dihitung dari setiap titik mulai yang mungkin, jadi sampelnya saling tumpang tindih. Yang belum diukur: apakah skenario AIP yang selama ini terhalang itu untung.

## 4. Aturan

### 4.1 Pembagian tugas

| | AI Perencana (`AIP`) | Lonjakan (`SPK`, akun baru) |
|---|---|---|
| Entry | Skenario AI (`PLAN`) | `SPIKE` dan `VOLUME`, oleh kode |
| Pengelolaan | Position Manager tiap 15 menit | Trailing stop tiap 5 menit, tanpa AI |
| Saldo, Daily Brake, versi | Sendiri | Sendiri |

- Syarat, jeda 4 jam per arah, SL 2× ATR, trailing 4× ATR, batas 72 jam, dan batas terlambat 3 menit dipindah tanpa diubah. Jeda yang sudah berjalan tetap berlaku.
- Selama `SPK` punya posisi, AIP menulis rencana, masuk, dan mengelola posisi seperti biasa.
- AIP tetap dilarang melawan lonjakan selama 4 jam, dan skenario yang menembus rentang 24 jam dengan volume lemah tetap ditolak.

### 4.2 Urutan di setiap candle 15 menit

1. Lonjakan, lalu tembus volume kuat, diperiksa untuk `SPK`.
2. Skenario AIP yang melawan lonjakan baru diakhiri, seperti sekarang.
3. Bila `SPK` baru masuk di candle ini, skenario AIP searah yang terkonfirmasi oleh candle yang sama diakhiri dan rencana baru diminta. Tujuannya supaya satu gerak tidak dibeli dua kali. Skenario yang belum terkonfirmasi tetap menunggu.
4. Selain itu, konfirmasi skenario, pengelolaan posisi, atau rencana berjalan seperti biasa.

### 4.3 Saat lonjakan melawan posisi yang terbuka

- **Posisi skenario AIP melawan lonjakan:** ditutup (`SPIKE_FLIP`), lalu `SPK` masuk searah lonjakan. Seperti sekarang, AIP hanya ditutup bila `SPK` memang boleh masuk. Bila tidak boleh, misalnya karena batas harian, AIP tetap dikelola AI. Bila posisi `SPK` sendiri juga melawan, posisi itu ditutup dulu dan batasnya dicek lagi sebelum posisi AIP ditutup.
- **Posisi `SPK` melawan lonjakan baru:** ditutup lalu berbalik, seperti sekarang.
- **`VOLUME`** tidak pernah menutup posisi lain. Bila AIP punya posisi berlawanan, `SPK` tetap boleh masuk, jadi kedua akun bisa berlawanan arah.

### 4.4 Batas risiko gabungan

Risiko terbuka AIP dan `SPK` bersama dibatasi Setting **Risiko gabungan maks (%)** (`combined_risk_pct`, bawaan 1,5), arah apa pun.

- Risiko terbuka (%) = rugi bila SL sekarang kena, dibagi saldo akun itu. SL yang sudah di harga masuk atau lebih baik berarti 0.
- Risiko posisi baru (%) = yang terkecil antara risiko per trade akun itu dan sisa batas gabungan. Bila sisanya di bawah 0,1%, entry ditolak (`combined_risk`).
- Contoh dengan risiko 1% di kedua akun: `SPK` baru masuk (1%), jadi skenario AIP masuk dengan 0,5%. Setelah SL `SPK` sampai di harga masuk, skenario kembali ke 1%. Aturannya sama di arah sebaliknya.
- Setting menolak nilai gabungan yang lebih kecil dari risiko per trade salah satu akun, supaya posisi pertama tidak ikut mengecil tanpa disadari.
- R trade dihitung dari risikonya sendiri, jadi trade yang ukurannya dikurangi tetap tercatat penuh dalam R. Audit dan Telegram menyebut bila ukurannya dikurangi.
- `ADD` tidak dibatasi aturan ini, karena SL-nya langsung mengunci untung.

### 4.5 Batas rugi: hanya Daily Brake (permintaan pemilik, 2 Jan 2027)

- **Batas berhenti total −10R AIP dihapus**, dan `SPK` juga tidak punya batas total. Keduanya memakai cara akun AI: entry per hari, rugi berturut-turut, dan maks rugi harian (%). Dua angka pertama dari Setting masing-masing akun (§4.6); maks rugi harian (%) adalah Setting yang sama dengan akun AI. Semuanya dihitung sendiri per akun.
- **Reset Daily Brake** di Dashboard mengulang hitungan harian kedua akun, seperti sekarang.
- **Mulai versi baru** tidak lagi mengulang batas apa pun, hanya memisahkan hasil dan rapor. Tombol yang sama ditambahkan untuk `SPK`, dengan nomor versi sendiri. **Mulai periode baru** memulai versi baru di kedua akun yang versinya sudah punya trade.
- **Peringatan tanpa berhenti:** Telegram mengabarkan sekali per versi saat totalnya mencapai −10R (`WARN_TOTAL_R`). Bot tetap membuka posisi. Ini usulan, supaya rugi yang menumpuk pelan-pelan tetap terlihat.
- Pengingat 30 trade skenario AIP tidak berubah.

### 4.6 Setting akun Lonjakan (permintaan pemilik, 2 Jan 2027)

Halaman Setting mendapat kartu **Lonjakan**, dengan susunan yang sama seperti kartu AI Perencana:

| Setting | Nama | Bawaan | Rentang |
|---|---|---|---|
| Akun Lonjakan aktif | `spike_enabled` | mati | nyala atau mati |
| Risiko per trade (%) | `spike_risk_pct` | 1 | 0,1 sampai 5 |
| Maks entry per hari | `spike_max_entries` | 4 | sama dengan AI Perencana |
| Maks rugi berturut-turut | `spike_max_losing_streak` | 3 | sama dengan AI Perencana |

- Tombol **Mulai versi baru** akun Lonjakan ada di bagian versi, di sebelah milik AI Perencana.
- **Risiko gabungan maks (%)** ada di bagian risiko bersama, rentang 0,1 sampai 10, karena berlaku untuk dua akun.
- Maks rugi harian (%) dan maks leverage tetap Setting bersama semua akun AI.
- Semua berlaku tanpa restart. Mengubah Setting AI Perencana tidak memengaruhi akun Lonjakan, dan sebaliknya. Lonjakan tetap diperiksa dan diikuti walau AI Perencana mati. Mematikan "Bot aktif" menghentikan entry keduanya; posisi terbuka tetap dijaga.
- Syarat lonjakan, volume, SL, dan trailing tetap angka di kode, seperti sekarang. Nilainya tampil di menu Proses.

### 4.7 Peralihan

- Trade `SPIKE` dan `VOLUME` lama tetap milik AIP dan tidak dipindah, termasuk #44. Bila #44 masih terbuka saat deploy, trailing-nya tetap jalan di AIP sampai selesai.
- Selama posisi lama seperti itu terbuka, `SPK` tidak masuk, kecuali lonjakan berlawanan: posisi lama ditutup dulu. AIP mulai membuat rencana lagi setelah posisi itu selesai.
- Saldo awal `SPK` sama dengan saldo awal paper di Setting.

**Urutan pemakaian (pemilik yang menekan):** deploy, tunggu #44 selesai, nyalakan Akun Lonjakan, lalu tekan **Mulai periode baru** sekali supaya kelima akun sejajar. Tombol itu menutup semua posisi, jadi bila ditekan sebelum #44 selesai, #44 ikut ditutup.

## 5. Tampilan

- **Dashboard:** kartu posisi, saldo, dan Daily Brake akun Lonjakan, dengan tutup manual dan pilihan akun di chart. Nama yang tampil: "Lonjakan".
- **Performa:** kurva saldo `SPK` dan satu kartu hasil: total R versi berjalan, serta jumlah trade dan rata-rata R dengan fee API MEXC untuk `SPIKE` dan `VOLUME`. Keterangan berhenti total −10R dihapus dari Performa, Dashboard, dan Proses. Kartu AIP hanya menghitung skenario; trade lama jenis ini tetap tampil di versi lamanya.
- **Audit, Proses, Telegram:** akun baru bisa disaring dan disebut namanya. Menu Proses tidak punya tahap AI untuk akun ini.
- **Rapor keputusan:** rally dan crash di daftar AIP hanya dinilai dari posisi AIP (permintaan pemilik, 2 Jan 2027, setelah `SPK` punya daftar sendiri). Gerak yang hanya ditangkap `SPK` tampil terlewat atau ditolak di AIP. Awalnya gerak itu ikut dihitung tertangkap di AIP.
- **Rally dan crash untuk `SPK`** (permintaan pemilik, 2 Jan 2027): gerak yang sama dinilai lagi hanya dari posisi dan sinyal `SPK`, sejak akunnya dinyalakan, per versi `SPK`. Tertangkap atau salah arah memakai trade `SPK`; ditolak memakai sebab yang dicatat saat sinyalnya tidak diikuti (`spike_skipped`); sisanya terlewat karena tidak ada sinyal. Disimpan di `report_moves` dengan kolom `account`.
- Semua ukuran layar pemilik dicek dengan data contoh sebelum minta persetujuan merge.

## 6. Kode

| Bagian | File |
|---|---|
| Runner akun Lonjakan; `_follow`, sinyal, dan trailing dipindah dari `PlannerRunner` | `bot/engine/follow.py` (baru), `bot/engine/planner.py` |
| Urutan langkah, pemulihan candle 1 menit, mulai bersama | `bot/engine/runner.py`, `bot/__main__.py` |
| Batas risiko gabungan | `bot/risk_guard.py`, `bot/position_sizer.py` |
| Akun, saklar, Daily Brake | `bot/db.py`, `bot/settings_store.py`, `bot/daily_brake.py` |
| Hasil dan rapor | `bot/performance.py`, `bot/decision_report.py`, `bot/planner_versions.py` |
| Web dan notifikasi | `bot/web/`, `bot/notifier.py`, `bot/guard_text.py` |
| Daftar aturan | `bot/rules.py` |

- Pemeriksaan batas, penutupan AIP, dan pembukaan `SPK` berjalan tanpa `await` di antaranya, seperti sekarang.
- Struktur database tidak berubah. Baris akun `SPK` ditambahkan lewat file data di `database/update/`, karena bot sudah di VPS.
- Logika uang dan risiko dikerjakan dan direview terpisah oleh opus.

## 7. Pengujian

1. **Test otomatis (TDD):** AIP masuk skenario saat `SPK` terbuka; candle yang sama tidak membuka dua posisi searah; lonjakan berlawanan menutup AIP hanya bila `SPK` boleh masuk; ukuran saat risiko terbuka akun satunya 0%, 0,5%, 1%, dan batasnya habis; Setting satu akun tidak memengaruhi akun lain; entry tetap boleh saat total di bawah −10R, dengan satu peringatan per versi; Daily Brake terpisah per akun; #44 lama tetap dijaga; restart dengan dua posisi terbuka; mulai bersama dengan lima akun.
2. **Kesamaan perilaku:** untuk urutan candle yang sama, `SPK` menghasilkan entry, SL, dan trailing yang sama dengan kode sekarang selama AIP tidak punya posisi.
3. Semua test lama lolos. Tidak ada backtest resmi baru, karena aturan masuk dan keluar tidak berubah.

**Penilaian di paper:** `SPIKE` dan `VOLUME` masing-masing dilihat setelah 20 trade tertutup, dengan fee API MEXC. Dua puluh trade hanya pemeriksaan awal: galatnya sekitar 0,45R per trade.

## 8. Risiko

- **Tidak ada lagi yang menghentikan rugi jangka panjang secara otomatis.** Daily Brake mulai dari nol setiap hari, jadi beberapa hari buruk bisa terus menumpuk sampai pemilik mematikannya. Di data lama, drawdown lonjakan dan tembus volume mencapai 18,7R dengan biaya simulasi dan 40,3R dengan fee API. Batas total perlu dibahas lagi sebelum uang asli.
- **Lonjakan belum layak untuk uang asli.** Sejak 2024 hasilnya sekitar impas dengan fee API MEXC (−0,02R).
- **Lebih banyak skenario belum tentu lebih untung.** Versi 1 AIP berakhir negatif, dan skenario yang dulu terhalang belum pernah diukur.
- Dua posisi searah bisa rugi bersamaan, paling banyak sebesar Risiko gabungan maks (bawaan 1,5% saldo) sebelum biaya dan slippage.
- Panggilan AI bertambah selama posisi lonjakan terbuka, karena AIP tidak lagi diam.
- Perubahannya menyentuh jalur masuk dan tutup posisi, jadi kesalahan bisa memengaruhi kedua akun.

## 9. Rollback

`git revert` commit-nya lalu restart. Sebelum itu posisi `SPK` harus ditutup, karena kode lama tidak menjaga akun tersebut. Trade dan baris akun `SPK` boleh tetap ada di database.
