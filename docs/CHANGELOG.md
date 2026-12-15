# Changelog

Catatan update dan perbaikan bot, terbaru di atas. Tujuannya supaya setiap perubahan bisa dilacak: apa yang berubah, kenapa, file mana, dan cara membatalkannya kalau ternyata salah.

## Cara menulis entri

Tambahkan entri baru di bagian paling atas (di bawah judul tanggal hari itu) untuk setiap perubahan yang memengaruhi perilaku bot. Perubahan dokumen saja cukup satu baris.

```
### <judul singkat> (`<hash commit>`)
- Jenis: fix | feat | docs | config
- Gejala / alasan: apa yang terlihat salah, atau kenapa fitur ini perlu
- Penyebab: akar masalahnya (untuk fix)
- Perubahan: apa yang diubah, dengan file
- Dampak ke trading: apa yang akan berbeda di perilaku bot
- Verifikasi: test atau cara cek di dashboard
- Rollback: `git revert <hash>`, lalu deploy ulang dan restart bot
```

Cara mencari kapan suatu perilaku berubah:

```bash
git log --oneline -- bot/risk_guard.py
```

```bash
git show <hash>
```

Perubahan kode baru aktif di VPS setelah `git pull` dan restart service (lihat [deploy-vps.md](deploy-vps.md)). Catat di entri kalau sudah di-deploy.

---

## 2026-12-15

### Toleransi pembulatan R:R dan buffer di prompt (`d011732`)
- Jenis: fix
- Gejala: dua sinyal SHORT di Audit (15 Des 02:00 dan 03:00, entry sekitar 46.7k sampai 46.8k) ditolak Risk Guard dengan alasan `rr_too_low`, padahal alasan AI menyebut R:R 1.5. Kedua TP kemudian tersentuh (BTC turun ke sekitar 45.6k), jadi dua trade yang seharusnya menang terlewat.
- Penyebab:
  - AI memasang TP pas di batas min R:R (1.5), tanpa sisa.
  - Pembulatan float: sinyal 03:00 menghasilkan R:R `1.4999999999999813`, sedikit di bawah 1.5.
  - TP dibulatkan AI: sinyal 02:00 R:R `1.4987`.
  - Entry dalam 0.1×ATR dieksekusi market di harga live, jadi pergeseran harga kecil langsung menurunkan R:R.
- Perubahan:
  - `bot/risk_guard.py`: tambah `RR_TOLERANCE = 0.01`, sinyal ditolak bila R:R `< min_rr - 0.01` (dengan min 1.5, batas tolak efektif 1.49).
  - `bot/ai/prompts.py`: AI diminta mengincar R:R minimal `min_rr + 0.1`.
  - `tests/test_risk_guard.py`: test memakai dua sinyal asli tersebut (harus lolos) dan satu sinyal R:R sekitar 1.46 (harus tetap ditolak).
- Dampak ke trading: sinyal yang R:R-nya pas di batas tidak lagi ditolak, dan TP dari AI akan sedikit lebih jauh (R:R sekitar 1.6).
- Verifikasi: `.venv/bin/pytest`, 281 test lolos. Setelah deploy, pantau Audit: `rr_too_low` seharusnya hanya muncul untuk R:R yang jelas di bawah 1.49.
- Status deploy: aktif di lokal (Mac) sejak 2026-12-15 06:49 WIB. VPS sedang down, belum di-deploy.
- Rollback: `git revert d011732`.

### Model per task
- docs: aturan di `CLAUDE.md` untuk memberi label tingkat kesulitan dan model Claude (haiku, sonnet, opus) di setiap task plan, supaya subagent hemat token.

### Status spec dan plan
- docs: baris `Status:` di spec dan plan, daftar status di `docs/superpowers/README.md`, aturannya di `CLAUDE.md`. Spec dan plan 2026-12-14 ditandai Selesai (`9391325..24fdade`).

### Dokumen aturan kerja
- docs: `CLAUDE.md` berisi aturan kerja (branch dulu, merge ke `main` setelah disetujui; changelog di setiap perubahan; test sebelum merge).

### Dokumen deploy
- `207db77` docs: panduan VPS dan lokal dibuat bisa dijalankan langkah demi langkah oleh agent AI.
- `3612954` docs: deploy berdampingan dengan aplikasi lain di VPS yang sama (subdomain Caddy lewat sslip.io).

## 2026-12-14

Pembuatan awal bot (design, implementasi, dashboard, deploy). Ringkasan per kelompok; detail ada di `git log`.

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

### Perbaikan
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
