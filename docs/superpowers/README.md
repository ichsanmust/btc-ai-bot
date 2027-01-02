# Spec, plan, dan catatan bug fix

Folder ini menyimpan catatan kerja yang perlu bisa dilacak. Ringkasan semua perubahan ada di [`docs/CHANGELOG.md`](../CHANGELOG.md); folder ini menyimpan detailnya.

| Folder | Isi | Kapan dibuat |
|---|---|---|
| `specs/` | desain: apa yang dibuat dan kenapa | fitur besar, setelah desain disetujui di brainstorming |
| `plans/` | rencana pengerjaan: task demi task, dengan label tingkat dan model | setelah spec disetujui |
| `fixes/` | catatan bug: gejala, akar masalah, perbaikan, dampak, rollback | setiap bug yang memengaruhi perilaku bot yang sedang jalan |

Mockup dari brainstorming (halaman HTML yang dipakai saat memilih tampilan) ada di `.superpowers/brainstorm/*/content/` di root repo.

## Alur kerja

**Fitur besar:** brainstorming → `specs/` → `plans/` → eksekusi → satu baris di changelog.

**Bug fix:** laporan atau temuan → cari akar masalah → `fixes/` → perbaikan dengan test → satu baris di changelog yang menautkan ke file `fixes/`.

Perubahan kecil yang bukan bug (misalnya mengubah teks atau dokumen) cukup satu baris di changelog, tanpa file di sini.

Semua dikerjakan di branch baru dan baru di-merge ke `main` setelah disetujui (lihat `CLAUDE.md`).

## Status

Setiap file punya baris `Status:` di bagian atas, dan tabel di bawah harus sama dengan baris itu.

Spec dan plan:

| Status | Arti |
|---|---|
| Draft | sedang ditulis atau belum disetujui |
| Disetujui | sudah disetujui, belum mulai dikerjakan |
| Sedang dikerjakan | eksekusi plan berjalan (sebut task terakhir yang selesai) |
| Selesai | semua task dikerjakan; sebut tanggal dan rentang commit |
| Dibatalkan | tidak jadi dikerjakan; sebut alasannya |

Bug fix:

| Status | Arti |
|---|---|
| Ditemukan | bug tercatat, akar masalah belum pasti |
| Diperbaiki | perbaikan sudah di `main`, belum aktif di bot yang jalan |
| Aktif di lokal | bot lokal sudah memakai perbaikan; sebut sejak kapan |
| Aktif di VPS | bot VPS sudah memakai perbaikan; sebut sejak kapan |
| Dibatalkan | bukan bug, atau perbaikannya di-revert; sebut alasannya |

## Daftar spec dan plan

| Tanggal | Topik | Spec | Plan | Status | Commit |
|---|---|---|---|---|---|
| 2026-12-14 | BTC AI Bot (desain revisi 2) | [design](specs/2026-12-14-btc-ai-bot-design.md) | [plan](plans/2026-12-14-btc-ai-bot.md) | Selesai | `9391325..24fdade` |
| 2026-12-15 | Tampilan baru gaya X (hitam pekat) | [design](specs/2026-12-15-ui-gaya-x-design.md) | [plan](plans/2026-12-15-ui-gaya-x.md) | Selesai | `7c17360..edf26db` |
| 2026-12-16 | Polish UI hasil Gemini (9 temuan review) | — | [plan](plans/2026-12-16-ui-polish-gemini.md) | Selesai | `0590d34..89aa39a` |
| 2026-12-16 | Pesan penolakan Risk Guard yang informatif (angka, batas, syarat lolos) | — | [plan](plans/2026-12-16-guard-detail.md) | Selesai | `12ca85f..8a28885` |
| 2026-12-17 | Reset Daily Brake manual (tombol Dashboard + saat periode baru) | — | [plan](plans/2026-12-17-daily-brake-reset.md) | Selesai (aktif di lokal sejak 17 Des 06:22) | `1bc30b9..2f093b4` |
| 2026-12-17 | Replay historis untuk mengukur keputusan AI (CLI + laporan HTML) | [design](specs/2026-12-17-replay-historis-design.md) | [plan](plans/2026-12-17-replay-historis.md) | Selesai (2026-12-17, `1be23d7..7a878a3`; uji NanoGPT asli 30 panggilan di turun-1 berhasil) | — |
| 2026-12-17 | Varian gabungan Entry selektif (prompt) + TIGHTEN_SL lebih jarang (kode), diuji lewat replay | [design](specs/2026-12-17-varian-entry-tighten-design.md) | [plan](plans/2026-12-17-varian-entry-tighten.md) | Selesai (2026-12-17, replay lolos kriteria; aktif di lokal sejak 17 Des 17:07) | `689734b..1e9f66e` |
| 2026-12-17 | Filter tren 4h+1d di kode sebelum Entry Agent (lewati LLM bila tidak searah) | [design](specs/2026-12-17-filter-tren-kode-design.md) | [plan](plans/2026-12-17-filter-tren-kode.md) | Selesai (2026-12-21; versi hemat lolos replay: token −60%, R setara, DD 3–4R; versi pertama tidak lolos; aktif lokal sejak 21 Des 10:58 WIB) | `45ed6ee..3c1530a` |
| 2026-12-19 | Strategi tanpa AI (R1, R1-NY sesi NY) dan backtest 2020–2025 | [design](specs/2026-12-19-strategi-tanpa-ai-design.md) | [plan](plans/2026-12-19-strategi-tanpa-ai.md) | Selesai (2026-12-19; R1 dan R1-NY tidak lolos, paritas replay lolos) | `57513c2..` (lihat changelog) |
| 2026-12-19 | Menu Cycle: chart BTC 2017–sekarang (W/D/4H/1H), tanda DCL/WCL/4-year low dan jendela perkiraan | [design](specs/2026-12-19-menu-cycle-design.md) | [plan](plans/2026-12-19-menu-cycle.md) | Selesai (2026-12-19; review akhir: 1 Critical + 2 Important diperbaiki); dihapus dari kode 2026-12-22 `d957b60` | `9452e6a..8483303` |
| 2026-12-19 | Sinyal swing long/short, zona waspada, dan alert Telegram di halaman Cycle | [design](specs/2026-12-19-cycle-sinyal-design.md) | [plan](plans/2026-12-19-cycle-sinyal.md) | Selesai (2026-12-19; review akhir: 0 Critical/Important, 1 Minor dinaikkan dan diperbaiki; aktif di lokal sejak 19 Des 15:24); dihapus dari kode 2026-12-22 `d957b60` | `0777637..204fc0c` |
| 2026-12-21 | Volatility Breakout (VBO) harian di `bot.backtest`: sweep IS + uji OOS | [design](specs/2026-12-21-backtest-vbo-design.md) | — | Selesai (2026-12-21; tidak lolos: 90 trade OOS, R/trade di bawah T1) | `4e4bc6b` |
| 2026-12-21 | T1-LONG (T1 tanpa short) di `bot.backtest`: uji IS/OOS dengan parameter T1 terkunci | [design](specs/2026-12-21-backtest-t1-long-design.md) | — | Selesai (2026-12-21; lolos 5/6 kriteria, gagal hanya 59 trade OOS < 100) | `38734f2` |
| 2026-12-21 | Akun paper ketiga T1-LONG (T1 tanpa short) di bot live | [design](specs/2026-12-21-paper-t1-long-design.md) | — | Selesai (2026-12-21; aktif di lokal sejak 21 Des 20:23 WIB) | `e817515` |
| 2026-12-22 | Backtest alt coin tanpa AI (T1-LONG di 30 alt, scanner, maks 3 posisi, fee API MEXC) | [design](specs/2026-12-22-backtest-alt-design.md) | [plan](plans/2026-12-22-backtest-alt.md) | Selesai (2026-12-22; tidak lolos: PF OOS 0,90, −0,076R per trade) | `3d789af..006f6c3` |
| 2026-12-23 | Jalur breakout untuk Entry Agent (AI dipanggil saat harga melonjak > 3× ATR) | [design](specs/2026-12-23-ai-breakout-design.md) | [plan](plans/2026-12-23-ai-breakout.md) | Selesai (2026-12-23; tidak lolos replay: −0,046R per trade vs tanpa AI +0,061R; kode hanya di branch `feat/ai-breakout`, tidak di-merge) | `952e8cd..e02d852` |
| 2026-12-24 | Cek level dasar SL yang disebut Entry Agent | [design](specs/2026-12-24-cek-level-sl-design.md) | — | Selesai (2026-12-24; tidak lolos replay: −0,348R per trade vs patokan +0,014R; kode hanya di branch `feat/cek-level-sl`, tidak di-merge) | `9014b01` |
| 2026-12-24 | Backtest scalp tanpa AI (SWEEP dan PULLBACK) | [design](specs/2026-12-24-backtest-scalp-design.md) | — | Selesai (2026-12-24; tidak lolos: PF OOS 0,54 dan 0,60) | `b368aaf` |
| 2026-12-26 | Akun paper keempat: re-entry dengan konfirmasi 15 menit | [design](specs/2026-12-26-paper-reentry-design.md) | — | Draft (cek cepat tidak lolos: −0,48R di 22 kasus replay, −0,09R di 1.601 kasus 2020–2025; disarankan batal, menunggu keputusan pemilik) | — |
| 2026-12-27 | Menu Proses: keadaan bot sekarang, keterangan aturan (Setting atau kode), dan catatan pembaruan otomatis | [design](specs/2026-12-27-menu-proses-design.md) | [plan](plans/2026-12-27-menu-proses.md) | Selesai (2026-12-27; ruang kontrol 3D; VPS sejak 27 Des 12:20 WIB) | `3922b0d`..`5f17932` |
| 2026-12-28 | Backtest tren harian gabungan (TREN-1D: breakout 20/50/100 hari, varian LONG dan LONG+SHORT, tanpa AI) | [design](specs/2026-12-28-backtest-tren-harian-design.md) | — | Selesai (2026-12-28; LONG dan LONG+SHORT tidak lolos) | `68f9a4a..cf3495a` |
| 2026-12-28 | Akun paper keempat AI Perencana: AI menulis skenario, kode masuk saat terkonfirmasi, posisi dicek tiap 15 menit dan bisa ditambah sekali | [design](specs/2026-12-28-ai-perencana-design.md) | [plan](plans/2026-12-28-ai-perencana.md) | Selesai 2026-12-28; di VPS sejak 28 Des 15:04, bawaan mati | `45d8b6b..45c826c` |
| 2026-12-29 | Rapor keputusan AI Perencana: skenario batal, rally dan crash, pembanding tanpa AI | [design](specs/2026-12-29-rapor-keputusan-design.md) | di §8 design | Selesai 2026-12-29; di VPS sejak 29 Des 19:30 | `6c80004..5f2bd54` |
| 2026-12-30 | AI Perencana: letak harga di rentang 24 jam dan hasil searah terakhir di prompt rencana | [design](specs/2026-12-30-konteks-rentang-aip-design.md) | — | Selesai 2026-12-30; di VPS sejak 30 Des 16:29 | `3c6a890..3f6fb37` |
| 2026-12-31 | AI Perencana: tidak masuk melawan lonjakan harga selama 4 jam | [design](specs/2026-12-31-larangan-lawan-lonjakan-design.md) | — | Selesai 2026-12-31; di VPS sejak 31 Des 09:49 | `4174f7f` |
| 2026-12-31 | AI Perencana: langsung ikut lonjakan harga dengan trailing stop | [design](specs/2026-12-31-ikut-lonjakan-design.md) | — | Selesai 2026-12-31; di VPS sejak 31 Des 09:49; balik arah sejak 10:04 | `2ee2523`, `ee410b6` |
| 2027-01-01 | AI Perencana: tombol Mulai versi baru, hasil dipisah per versi | [design](specs/2027-01-01-versi-baru-perencana-design.md) | — | Selesai 2027-01-01; di VPS sejak 1 Jan 11:04 | `f9ce59c` |
| 2027-01-01 | AI Perencana: ikut tembus dengan volume kuat, ringkasan volume, CVD, dan DSS, serta mulai bersama | [design](specs/2027-01-01-tembus-volume-design.md) | [plan](plans/2027-01-01-tembus-volume.md) | Selesai 2027-01-01; di VPS sejak 1 Jan 12:05 | `ec51b18`..`ae72cf3` |
| 2027-01-02 | Akun Lonjakan terpisah dari AI Perencana, dengan batas risiko gabungan | [design](specs/2027-01-02-akun-lonjakan-design.md) | [plan](plans/2027-01-02-akun-lonjakan.md) | Selesai 2027-01-02; di VPS sejak 2 Jan 06:06 | `119a125`..`8b903f9` |

## Daftar bug fix

| Tanggal | Bug | Catatan | Status | Commit |
|---|---|---|---|---|
| 2026-12-15 | Sinyal ditolak `rr_too_low` padahal R:R 1.5 (pembulatan) | [rr-rounding](fixes/2026-12-15-rr-rounding.md) | Aktif di lokal (VPS sejak 2026-12-26) | `d011732` |
| 2026-12-15 | Position Manager ditolak `bep_zone` saat `TIGHTEN_SL` (salah hitung batas +0.25R) | [pm-bep-zone](fixes/2026-12-15-pm-bep-zone.md) | Aktif di lokal sejak 16 Des 14:31; VPS sejak 2026-12-26 | `824847e` |
| 2026-12-16 | Entry Agent ditolak `rr_too_low` (menghitung TP pas 1.5x lalu kena slippage market) | [entry-rr-anchoring](fixes/2026-12-16-entry-rr-anchoring.md) | Aktif di lokal sejak 16 Des 14:31 (belum cukup); VPS sejak 2026-12-26 | `787278f` |
| 2026-12-16 | Entry MARKET ditolak `rr_too_low` saat harga geser ke arah TP di dalam band market | [entry-rr-market-drift](fixes/2026-12-16-entry-rr-market-drift.md) | Aktif di lokal sejak 16 Des 22:19; VPS sejak 2026-12-26 | `9705219` |
| 2026-12-16 | Entry Agent memilih NO_TRADE karena membaca `market_band` sebagai larangan | [entry-market-band-prompt](fixes/2026-12-16-entry-market-band-prompt.md) | Aktif di lokal sejak 16 Des 22:19; VPS sejak 2026-12-26 | `cff1f7f` |
| 2026-12-17 | Entry Agent memilih NO_TRADE "Daily Brake aktif" saat `losing_streak` 2 (batas 3), karena batas tidak dikirim ke AI | [ai-brake-limits-in-status](fixes/2026-12-17-ai-brake-limits-in-status.md) | Aktif di lokal sejak 17 Des 06:22; VPS sejak 2026-12-26 | `ee6d9a7`, `63b03b0` |
| 2026-12-25 | Restore backup lama gagal, dan update VPS tetap lanjut saat backup gagal | [restore-dan-update-aman](fixes/2026-12-25-restore-dan-update-aman.md) | Aktif di lokal sejak 2026-12-25; VPS sejak 2026-12-26 | `70fa839` |
| 2026-12-28 | Cek per jam akun AI hilang bila bot dimulai ulang di pergantian jam | [cek-jam-setelah-restart](fixes/2026-12-28-cek-jam-setelah-restart.md) | Selesai, aktif di VPS sejak 28 Des 18:39 WIB | `ebaae59`, `3b16f7c` |
| 2026-12-28 | Login bisa dikunci orang lain, data live tetap mengalir setelah logout | [login-dan-websocket](fixes/2026-12-28-login-dan-websocket.md) | Aktif di VPS sejak 28 Des 05:46 | `26aacbd`..`0e1907e` |
| 2026-12-28 | Entry Agent selalu NO_TRADE karena menilai tren harian berbeda dari kode | [tren-harian-prompt](fixes/2026-12-28-tren-harian-prompt.md) | Aktif di VPS sejak 28 Des 05:04 (tanpa replay) | `bb8fc21` |
| 2026-12-28 | SL dan TP terlewat saat harga putus, Telegram menahan harga, `CLOSE_NOW` gugur karena `reverse`, cek AI hilang tanpa kabar | [celah-harga-dan-cek-ai](fixes/2026-12-28-celah-harga-dan-cek-ai.md) | Aktif di VPS sejak 28 Des 05:46 | `f50234c`..`01ff505` |
| 2026-12-28 | Funding saat bot mati tidak dicatat, exit pemulihan terlalu bagus, Position Manager dipanggil tanpa perlu | [funding-dan-hitungan](fixes/2026-12-28-funding-dan-hitungan.md) | Aktif di VPS sejak 28 Des 06:47 | `adf7230`, `f7ea114` |
| 2026-12-28 | SL untung dianggap kena SL, level awal minggu kosong, EMA200 meleset, darurat volume saat posisi untung | [perilaku-ai](fixes/2026-12-28-perilaku-ai.md) | Aktif di VPS sejak 28 Des 06:47, belum diuji replay | `ea4d390` dan sesudahnya |
| 2026-12-28 | Penanda chart tertinggal saat skala harga digeser | [penanda-ikut-skala](fixes/2026-12-28-penanda-ikut-skala.md) | Aktif di VPS sejak 28 Des 20:09 (tanpa restart bot) | `d1adbf9` |
| 2026-12-29 | AI gagal menjawab karena bot hanya menunggu 60 detik padahal Haiku berpikir dulu | [batas-tunggu-ai](fixes/2026-12-29-batas-tunggu-ai.md) | Aktif di VPS sejak 29 Des 09:24 | `2ffcd49` |
| 2026-12-29 | TP dan SL terlewat saat harga hanya menyentuh sebentar (trade #24) | [tp-sl-sumbu-terlewat](fixes/2026-12-29-tp-sl-sumbu-terlewat.md) | Aktif di VPS sejak 29 Des 16:05 | `8a3c4ae`, `8ef99f2` |
| 2026-12-29 | SL dan TP terlewat saat WebSocket MEXC putus | [celah-websocket-putus](fixes/2026-12-29-celah-websocket-putus.md) | Aktif di VPS sejak 29 Des 16:24 | `d29e06e`..`005aa67` |
| 2026-12-31 | Kunci untung ditolak karena SL sedikit terlalu dekat dengan harga (trade #31) | [kunci-untung-terlalu-dekat](fixes/2026-12-31-kunci-untung-terlalu-dekat.md) | Aktif di VPS sejak 31 Des 09:22 | `3b628f5`, `970877d` |
| 2027-01-02 | AI mengira SL yang berakhir untung sebagai rugi (trade #42) | [label-sl-untung](fixes/2027-01-02-label-sl-untung.md) | Aktif di VPS sejak 2 Jan 05:06 | `778b910` |
| 2027-01-02 | Bot ketinggalan harga saat pasar ramai, Telegram putus-nyambung | [harga-telat-saat-ramai](fixes/2027-01-02-harga-telat-saat-ramai.md) | Aktif di VPS sejak 2 Jan 07:38 | `a530517`, `b140840` |
| 2027-01-02 | SL terlewat saat database gagal, T1 masuk lagi setelah restart, pesan Telegram hilang | [harga-gagal-diproses](fixes/2027-01-02-harga-gagal-diproses.md) | Menunggu merge, belum di-deploy | `67f7d91`, `8beb00c`, `3a7e73a`, `0baa5e9` |
