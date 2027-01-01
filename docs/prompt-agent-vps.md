# Prompt untuk Claude CLI di VPS

Salin salah satu blok ke Claude CLI di VPS. Jalankan Claude dengan user biasa yang punya `sudo`, bukan `root`.

## Sebelum deploy pertama (di Mac)

Lewati bagian ini bila ingin mulai dengan database kosong (periode paper baru dari nol).

1. **Matikan bot di Mac** dan jangan dinyalakan lagi setelah VPS jalan. Selama jeda ini SL dan TP tidak dipantau; bot VPS memutar ulang candle 1 menit yang terlewat saat start. Lebih aman dilakukan saat tidak ada posisi terbuka.
2. Ambil backup terbaru:

```bash
.venv/bin/python scripts/db.py backup
```

3. Kirim database ke VPS:

```bash
scp "$(ls database/init/*_full.sql.gz | tail -1)" <user_ssh>@<IP_VPS>:btcbot_full.sql.gz
```

`data/llm.key` tidak dikirim. Akibatnya API key AI diisi ulang di Setting → **Kelola koneksi AI** setelah bot jalan; sampai itu dilakukan, AI tidak bisa membuka trade atau mengelola posisi. Histori, setting, dan token Telegram tetap terbawa.

---

## Prompt 1: deploy pertama

Isi bagian PILIHAN (ganti semua `<...>`).

```text
Deploy BTC AI Bot (paper trading) di VPS ini.

PILIHAN
- Panduan: <baru | existing>
  baru = VPS kosong, pakai docs/deploy-vps.md
  existing = VPS sudah menjalankan aplikasi lain, pakai docs/deploy-vps-existing.md
- IP publik VPS: <IP_VPS>
- Alamat bot: https://btc-ai-bot.<IP_VPS>.sslip.io
- Isi database: <impor | kosong>
  impor = ~/btcbot_full.sql.gz sudah saya kirim, bot di Mac sudah saya matikan. llm.key tidak saya bawa:
  jangan memintanya, API key AI saya isi ulang di Setting
- Backup harian: <ya | tidak>

LANGKAH
1. Ambil panduannya ke folder sementara, tanpa memasang apa pun:
   git clone --depth 1 https://github.com/ichsanmust/btc-ai-bot.git ~/btcbot-panduan
   Baca seluruh panduan yang saya pilih dan database/README.md. Ikuti panduan itu, termasuk bagian
   "Instruksi untuk AI Agent".
2. Jalankan Tahap 0 (hanya membaca). Laporkan hasilnya dalam tabel singkat, sebutkan setiap kondisi STOP,
   ajukan pertanyaan yang belum terjawab di PILIHAN, lalu TUNGGU jawaban saya. Bila kondisi VPS tidak cocok
   dengan panduan yang saya pilih, katakan dan berhenti.
3. Setelah saya setuju, kerjakan tahap demi tahap. Setelah tiap tahap, tulis satu baris: berhasil atau gagal,
   dan buktinya. Bila ada yang gagal, berhenti dan jelaskan; jangan mencoba jalan lain di luar panduan.
4. Bila saya memilih impor, jalankan hanya ke database kosong, sebelum migrasi. Setelah itu laporkan jumlah
   baris tiap tabel, tanpa isinya, dan jumlah posisi berstatus OPEN atau PENDING.
5. Akhiri dengan tahap Verifikasi, lalu laporkan: alamat bot, hasil health, commit yang terpasang, hal yang
   belum bisa kamu cek, dan yang harus saya lakukan sendiri.

ATURAN
- Jangan menampilkan isi .env, password, token Telegram, API key, isi llm.key, atau isi file dump. Password
  login saya ketik sendiri; cukup beri saya perintahnya.
- Paper saja: jangan memasang API key MEXC di mana pun.
- Jangan menjalankan pytest, replay, atau backtest di VPS.
- Port bot dan 3306 tidak boleh terbuka ke publik.
- Jangan menghapus database, user, folder, atau file dump tanpa persetujuan saya.
- Untuk "existing": ikuti bagian "Peta aplikasi di VPS" di docs/deploy-vps-existing.md. Jangan menyentuh atau
  membaca apa pun milik dua app lain di peta itu. Caddyfile hanya ditambah, dibackup dulu, divalidasi, lalu
  reload (bukan restart). Jalankan cek kesehatan semua app sebelum dan sesudahnya, dan tunjukkan hasilnya.
```

---

## Prompt 2: update rutin

Pakai setiap kali ada perubahan yang sudah di-merge ke `main`.

```text
Update BTC AI Bot di /opt/btc-ai-bot ke versi terbaru branch main.

1. PERIKSA DULU, jangan mengubah apa pun:
   - tes Binance: curl -s -o /dev/null -w "%{http_code}" https://data-api.binance.vision/api/v3/ping (harus 200;
     bila tidak, laporkan, lalu lanjut: hanya delta AI Perencana yang kosong, alamatnya bisa diganti di Setting).
   - cek kesehatan semua app (blok di bagian "Peta aplikasi di VPS", docs/deploy-vps-existing.md; bila belum ada
     di versi terpasang, baca dengan git show origin/main:docs/deploy-vps-existing.md setelah git fetch).
     Bila app lain terpasang tetapi tidak sehat, berhenti dan laporkan.
   - PORT=$(sudo grep '^APP_PORT=' /opt/btc-ai-bot/.env | cut -d= -f2); curl -s http://127.0.0.1:$PORT/api/health
   - sebagai user btcbot: git status --short (harus kosong), git fetch, lalu git log --oneline HEAD..origin/main
   - git diff --stat HEAD..origin/main -- requirements.txt migrations database/update deploy docs/CHANGELOG.md
   - baca bagian baru di docs/CHANGELOG.md dan file baru di migrations/versions dan database/update
     (pakai git show origin/main:<file>)
   - posisi terbuka: sudo mysql btc_ai_bot -e "SELECT account, side, status FROM trades WHERE status IN ('OPEN','PENDING')"
   Bila tidak ada commit baru, katakan dan selesai. Selain itu laporkan singkat: apa yang berubah, apakah aturan
   trading atau risiko ikut berubah, apakah database ikut berubah, apakah ada perubahan di folder deploy/, posisi
   yang sedang terbuka, dan risikonya. Lalu TUNGGU persetujuan saya.

2. SETELAH SAYA SETUJU, jalankan satu per satu dan berhenti bila ada yang gagal:
   cd /opt/btc-ai-bot
   sudo -u btcbot git rev-parse HEAD                  (catat sebagai versi lama)
   sudo -u btcbot .venv/bin/python scripts/db.py backup --full-only --out data/backups
   sudo -u btcbot git pull --ff-only
   sudo -u btcbot .venv/bin/pip install -r requirements.txt
   sudo -u btcbot .venv/bin/python scripts/db.py status
   sudo -u btcbot .venv/bin/python scripts/db.py apply
   sudo systemctl restart btc-ai-bot
   Jangan restart di menit 58 sampai 03: AI bekerja saat candle 1 jam tutup. Selama bot mati SL dan TP tidak
   dipantau, jadi restart langsung setelah apply selesai.
   Bila btc-ai-bot-watch terpasang (systemctl is-enabled btc-ai-bot-watch), restart juga setelah bot. Bila belum
   terpasang dan deploy/btc-ai-bot-watch.service ada: tawarkan pemasangannya (langkah di deploy-vps-existing.md).
   Bila deploy/btc-ai-bot.service berubah: tunjukkan bedanya dengan yang terpasang di /etc/systemd/system,
   minta persetujuan saya, lalu salin dan daemon-reload sebelum restart.
   Bila deploy/Caddyfile.example berubah: tunjukkan saja bedanya, jangan menimpa /etc/caddy/Caddyfile.

3. VERIFIKASI: tunggu 10 detik, cek health ("status":"ok", db, feed_connected, dan loops_ok true), halaman /login
   lewat alamat publik (200), posisi terbuka masih sama atau exit-nya tercatat, dan
   journalctl -u btc-ai-bot -n 50 --no-pager tanpa error. Ulangi cek kesehatan semua app;
   hasil dua app lain harus sama seperti sebelum update.

4. BILA GAGAL: jangan rollback sendiri. Laporkan log yang relevan, versi lama, dan lokasi backup, lalu usulkan
   langkahnya dan tunggu saya. Bila ada migrasi yang sudah jalan, kode lama akan menolak start sampai
   migrasinya di-downgrade; sebutkan itu di usulanmu.

5. LAPORAN AKHIR: versi lama dan baru, update database yang dijalankan, lokasi backup, dan hasil verifikasi.

ATURAN: jangan menyentuh atau membaca apa pun milik app lain di VPS ini. Jangan menampilkan isi .env, token, API key, llm.key, atau isi backup. Jangan mengubah kode, membuat commit,
atau push dari VPS. Jangan mengubah Setting bot atau menutup posisi. Jangan mengimpor file init/ lagi. Jangan
menjalankan apt upgrade atau me-restart MySQL dan Caddy. Jangan menghapus backup tanpa persetujuan saya.
```

Setelah update berhasil, kolom Deploy di `docs/CHANGELOG.md` diperbarui dari Mac.
