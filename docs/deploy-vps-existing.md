# Panduan Deploy ke VPS yang Sudah Menjalankan App Lain: BTC AI Bot

Untuk VPS yang **sudah** menjalankan MEXC AI Setup Scanner di `https://139.190.110.105.sslip.io` (Caddy + MySQL + systemd). Scanner **dipensiunkan** (dimatikan, data dan foldernya tetap disimpan), lalu BTC AI Bot memakai port 8001, sama seperti di Mac. Kalau VPS juga menjalankan BTC Trade and Investment (port 8002), aplikasi itu tidak disentuh.

| | Scanner (dipensiunkan) | BTC AI Bot (baru) |
|---|---|---|
| Alamat | `https://139.190.110.105.sslip.io` | `https://btc.139.190.110.105.sslip.io` |
| Port lokal | `127.0.0.1:8001`, dilepas di Tahap 0b | `127.0.0.1:8001` |
| Folder | `/opt/mexc-ai-setup-scanner` | `/opt/btc-ai-bot` |
| User Linux | `scanner` | `btcbot` |
| Service | `mexc-scanner` | `btc-ai-bot` |
| Database | `mexc_scanner` / `mexc_user` | `btc_ai_bot` / `btc_user` (server MySQL yang sama) |
| Reverse proxy | blok Caddy yang sudah ada | **blok baru ditambahkan** di Caddyfile yang sama |

Subdomain `btc.139.190.110.105.sslip.io` otomatis mengarah ke IP yang sama tanpa setting DNS; Caddy mengambil sertifikat HTTPS terpisah untuknya. Bot tidak bisa dipasang di sub-path (`.../btc`) karena dashboard memakai path absolut (`/static`, `/api`, `/ws`).

Untuk VPS kosong, pakai [`deploy-vps.md`](deploy-vps.md).

---

## Instruksi untuk AI Agent (Claude CLI di VPS) — baca dulu

**Aturan keras (jangan dilanggar):**

1. **Scanner hanya dimatikan, tidak dihapus:** yang boleh diubah hanya service `mexc-scanner` (Tahap 0b) dan blok Caddy-nya (Tahap 5). Folder `/opt/mexc-ai-setup-scanner`, user `scanner`, database `mexc_scanner`, dan file `.env` scanner tetap utuh. Jangan membaca atau mencetak `.env` scanner. Aplikasi lain di VPS (misalnya `btc-trade-investment`) tidak boleh disentuh sama sekali.
2. **Jangan menimpa `/etc/caddy/Caddyfile`.** Backup dulu, lalu hanya **menonaktifkan** blok scanner dan **menambahkan** blok baru. Selalu `caddy validate` sebelum `reload`. Pakai `reload`, **jangan** `restart`.
3. **Jangan** `apt upgrade` penuh, **jangan** restart MySQL atau Caddy, **jangan** mengubah UFW (port 80/443 sudah terbuka). Pasang paket hanya yang dibutuhkan.
4. **Rahasia:** password DB dibuat acak dan langsung ditulis ke `.env`; jangan dicetak ke terminal atau ke chat. Koneksi AI (termasuk API key) serta token dan chat ID Telegram diisi pemilik sendiri di halaman Setting. Password login dashboard diketik pemilik sendiri (Tahap 4).
5. **Paper saja:** tidak ada API key MEXC di mana pun.
6. Jalankan **Tahap 0** dulu dan laporkan hasilnya ke pemilik. Berhenti dan tanyakan bila ada kondisi "STOP" di Tahap 0.
7. **Jalankan setiap blok kode sebagai satu perintah** (satu panggilan shell): variabel seperti `DB_PW` dan `PW` tidak terbawa ke blok berikutnya. Jangan memakai perintah yang tidak pernah selesai (`journalctl -f`, `tail -f`) atau interaktif (`crontab -e`, `nano`).

**Tanyakan ke pemilik sebelum eksekusi:**

1. Konfirmasi alamat bot `btc.139.190.110.105.sslip.io` (atau subdomain lain).
2. Akses clone repo `https://github.com/ichsanmust/btc-ai-bot` (bila private: deploy key SSH atau token, disiapkan pemilik).
3. Boleh membuat password DB acak (tidak ditampilkan, hanya di `.env`)?
4. Username login dashboard (default `admin`).
5. Bila RAM tersedia kecil (Tahap 0): boleh menambah swap 2 GB?
6. Pasang backup harian database bot (Tahap 8)?
7. Isi database: impor dari Mac atau mulai kosong (Tahap 2)?
8. Scanner boleh dimatikan sekarang? Pemilik memastikan sendiri di MEXC bahwa **tidak ada posisi atau order asli** yang masih dikelola scanner, dan tidak ada datanya yang masih dipakai.

---

## Tahap 0: Pemeriksaan (read-only)

Tidak mengubah apa pun. Catat hasilnya dan laporkan ke pemilik.

```bash
lsb_release -ds; python3 --version
free -h; df -h /
systemctl is-active mexc-scanner btc-trade-investment caddy mysql
sudo ss -ltnp | grep -E ':(8001|8002|3306|80|443)\b'
curl -s -o /dev/null -w "scanner lokal: %{http_code}\n" http://127.0.0.1:8001/api/health
curl -s -o /dev/null -w "BTC Trade and Investment lokal: %{http_code}\n" http://127.0.0.1:8002/api/health
sudo cat /etc/caddy/Caddyfile
sudo ufw status
id btcbot 2>/dev/null; ls -d /opt/btc-ai-bot 2>/dev/null
sudo mysql -e "SHOW DATABASES LIKE 'btc_ai_bot'; SELECT user,host FROM mysql.user WHERE user='btc_user';"
```

**STOP dan tanyakan pemilik bila:**

- `python3 --version` < 3.11 (mis. Ubuntu 22.04 bawaan 3.10): usulkan Python 3.12 dari PPA deadsnakes (`sudo add-apt-repository ppa:deadsnakes/ppa && sudo apt install -y python3.12 python3.12-venv`), tunggu persetujuan, lalu pakai `python3.12 -m venv .venv` di Tahap 2. Python sistem jangan diganti (aplikasi lain memakainya).
- Port **8001** dipakai proses **selain** `mexc-scanner`: laporkan prosesnya, jangan dimatikan.
- `caddy` atau `mysql` tidak `active`. (`mexc-scanner` yang sudah mati tidak masalah; `btc-trade-investment` boleh tidak ada.)
- Pemilik belum memastikan scanner boleh dimatikan (pertanyaan 8).
- `/etc/caddy/Caddyfile` sudah punya blok `btc.139.190.110.105.sslip.io`, atau user `btcbot` / folder `/opt/btc-ai-bot` / database `btc_ai_bot` sudah ada (instalasi sebelumnya): tanyakan apakah dilanjutkan atau dibersihkan dulu.
- `free -h` kolom *available* < 400 MB: usulkan swap (lihat Lampiran A) dan tunggu persetujuan.
- `sudo mysql` gagal (root MySQL tidak memakai auth socket): minta pemilik menjalankan perintah Tahap 2 sendiri dengan password root MySQL.

---

## Tahap 0b: Pensiunkan Scanner (hanya setelah pemilik setuju)

Backup terakhir, lalu matikan service supaya port 8001 kosong dan scanner tidak menyala lagi saat VPS restart. Tidak ada data yang dihapus.

```bash
sudo install -d -m 700 /opt/backups/mexc-scanner-final
sudo bash -o pipefail -c 'umask 077; mysqldump --single-transaction --no-tablespaces mexc_scanner | gzip > /opt/backups/mexc-scanner-final/mexc_scanner_$(date +%F-%H%M).sql.gz' && echo "backup OK" || echo "STOP: backup gagal"
sudo ls -lh /opt/backups/mexc-scanner-final
```

Hanya bila `backup OK`:

```bash
sudo systemctl disable --now mexc-scanner
systemctl is-active mexc-scanner; systemctl is-enabled mexc-scanner
sudo ss -ltnp | grep -E ':8001\b' || echo "port 8001 kosong"
```

Harus: `inactive`, `disabled`, dan `port 8001 kosong`. Blok Caddy scanner dinonaktifkan di Tahap 5. Sampai saat itu alamat lamanya menampilkan `502` atau halaman login bot; itu wajar.

**Menghidupkan scanner lagi:** port 8001 sudah dipakai bot, jadi scanner harus dipindah ke port lain dulu, baru `sudo systemctl enable --now mexc-scanner` dan blok Caddy-nya diaktifkan dengan port baru.

---

## Tahap 1: User dan Paket

```bash
sudo adduser --disabled-password --gecos "" btcbot
sudo apt install -y git python3-venv python3-pip   # hanya yang belum ada; tanpa apt upgrade
```

---

## Tahap 2: Clone, Virtualenv, Database, `.env`

```bash
sudo mkdir -p /opt/btc-ai-bot && sudo chown btcbot:btcbot /opt/btc-ai-bot
sudo -u btcbot git clone https://github.com/ichsanmust/btc-ai-bot.git /opt/btc-ai-bot
# Repo private? clone dengan deploy key SSH (git@github.com:ichsanmust/btc-ai-bot.git) atau token milik pemilik.
cd /opt/btc-ai-bot
sudo -u btcbot python3 -m venv .venv
sudo -u btcbot .venv/bin/pip install --upgrade pip
sudo -u btcbot .venv/bin/pip install -r requirements.txt
```

Database, user, dan `.env` dalam satu blok. Password dibuat acak, tidak pernah dicetak:

```bash
cd /opt/btc-ai-bot
DB_PW="$(openssl rand -hex 16)"
sudo mysql <<SQL
CREATE DATABASE IF NOT EXISTS btc_ai_bot CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'btc_user'@'127.0.0.1' IDENTIFIED BY '${DB_PW}';
ALTER USER 'btc_user'@'127.0.0.1' IDENTIFIED BY '${DB_PW}';
GRANT ALL PRIVILEGES ON btc_ai_bot.* TO 'btc_user'@'127.0.0.1';
FLUSH PRIVILEGES;
SQL
sudo install -m 600 -o btcbot -g btcbot .env.example .env
sudo -u btcbot sed -i -f - .env <<SED
s#^DATABASE_URL=.*#DATABASE_URL=mysql+pymysql://btc_user:${DB_PW}@127.0.0.1:3306/btc_ai_bot?charset=utf8mb4#
s#^APP_HOST=.*#APP_HOST=127.0.0.1#
s#^APP_PORT=.*#APP_PORT=8001#
s#^COOKIE_SECURE=.*#COOKIE_SECURE=true#
SED
unset DB_PW
sudo install -d -m 700 -o btcbot -g btcbot data   # wajib ada sebelum service start; menyimpan llm.key dan backup
```

### Isi database: impor dari Mac, atau mulai kosong

Tanyakan pemilik. **Impor hanya untuk pemasangan pertama ke database kosong**: file dump memuat `DROP TABLE`, jadi mengimpornya ke database yang sudah dipakai menghapus data di VPS. Dengan impor, saldo paper, histori trade, posisi terbuka, setting, dan akun login ikut pindah. Mulai kosong = periode paper baru dari nol.

Pemilik menyiapkan filenya di Mac dengan urutan di [`prompt-agent-vps.md`](prompt-agent-vps.md) (**bot di Mac dimatikan dulu**), lalu mengirim `btcbot_full.sql.gz` dan `btcbot_llm.key` ke folder home user SSH. Keduanya rahasia dan sengaja tidak ada di git.

Agent mengimpor di VPS. Blok ini berhenti sendiri bila database tidak kosong:

```bash
FILE="$HOME/btcbot_full.sql.gz"
chmod 600 "$FILE"
N="$(sudo mysql -N -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='btc_ai_bot'")"
if [ "$N" != "0" ]; then echo "STOP: database berisi $N tabel, impor dibatalkan"
elif ! gunzip -t "$FILE"; then echo "STOP: file rusak"
elif (set -o pipefail; gunzip -c "$FILE" | sudo mysql btc_ai_bot); then echo "impor OK"
else echo "STOP: impor gagal"; fi
```

Kunci API AI (hanya bila impor). Tanpa file ini API key yang ikut terimpor tidak bisa dibuka dan harus diisi ulang di Setting:

```bash
sudo install -m 600 -o btcbot -g btcbot "$HOME/btcbot_llm.key" /opt/btc-ai-bot/data/llm.key
```

Lalu, baik impor maupun mulai kosong, jalankan migrasi dan update database:

```bash
cd /opt/btc-ai-bot
sudo -u btcbot .venv/bin/python -m alembic upgrade head
sudo -u btcbot .venv/bin/python scripts/db.py apply
```

Setelah impor: akun login sama dengan di Mac (tahap Akun Login dilewati), token Telegram dan koneksi AI ikut terbawa. **Bot di Mac jangan dinyalakan lagi**: dua bot berjalan berarti dua histori yang berbeda, notifikasi ganda, dan kuota AI terpakai dua kali. Setelah pemilik memastikan datanya benar, hapus `~/btcbot_full.sql.gz` dan `~/btcbot_llm.key` di VPS.

Cek tanpa membuka rahasia:

```bash
sudo grep -oE '^[A-Z_]+=' /opt/btc-ai-bot/.env | tr '\n' ' '; echo
sudo -u btcbot .venv/bin/python -c "from sqlalchemy import create_engine, inspect; from bot.config import get_env; print(sorted(inspect(create_engine(get_env().database_url)).get_table_names()))"
```

Bila mulai kosong: setelah bot jalan, **pemilik** mengisi sendiri di halaman Setting: **Kelola koneksi AI** (tipe API, URL, model, API key; klik **Tes** lalu **Pakai**) dan **Telegram & MEXC** (opsional). API key disimpan terenkripsi; kuncinya di `data/llm.key`, yang tidak ikut backup database. Kalau file itu hilang, API key diisi ulang di Setting.

Bila `contract.mexc.com` ternyata diblokir dari VPS ini (Tahap 6), isi mirror `https://contract.mexc.fm` dan `wss://contract.mexc.fm/edge` di Setting → Telegram & MEXC, lalu restart.

---

## Tahap 3: Service systemd

```bash
sudo cp /opt/btc-ai-bot/deploy/btc-ai-bot.service /etc/systemd/system/btc-ai-bot.service
sudo systemctl daemon-reload
sudo systemctl enable --now btc-ai-bot
sleep 8
sudo systemctl status btc-ai-bot --no-pager | head -n 12
curl -s http://127.0.0.1:8001/api/health; echo
```

Port diambil dari `APP_PORT` di `.env`, jadi file service tidak perlu diubah. `degraded` di detik-detik awal wajar; ulangi `curl` setelah beberapa detik. Peringatan `belum ada user login` di log normal sampai Tahap 4.

---

## Tahap 4: Akun Login Dashboard (dijalankan pemilik)

Lewati bila database diimpor: akun login sama dengan di Mac.

Password diketik secara interaktif dan tidak boleh lewat agent. Pemilik menjalankan sendiri di sesi SSH:

```bash
sudo -u btcbot /opt/btc-ai-bot/.venv/bin/python -m bot.cli set-password --username admin
```

Agent cukup mengecek user sudah ada:

```bash
cd /opt/btc-ai-bot && sudo -u btcbot .venv/bin/python -c "from sqlalchemy import create_engine, text; from bot.config import get_env; e=create_engine(get_env().database_url); print([r[0] for r in e.connect().execute(text('select username from users'))])"
```

---

## Tahap 5: Blok Caddy (nonaktifkan scanner, tambah bot)

Blok scanner dijadikan komentar, karena bila dibiarkan alamat lamanya ikut membuka bot di port 8001. Blok aplikasi lain tidak berubah.

```bash
sudo cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.bak-$(date +%F-%H%M)
sudo sed -i '/^139\.190\.110\.105\.sslip\.io[ ,{]/,/^}/ s/^/# /' /etc/caddy/Caddyfile
sudo tee -a /etc/caddy/Caddyfile >/dev/null <<'CADDY'

# BTC AI Bot (paper trading)
btc.139.190.110.105.sslip.io {
    encode gzip
    reverse_proxy 127.0.0.1:8001
}
CADDY
sudo diff "$(ls -t /etc/caddy/Caddyfile.bak-* | head -1)" /etc/caddy/Caddyfile
sudo caddy validate --config /etc/caddy/Caddyfile
```

Periksa hasil `diff`: yang berubah hanya blok scanner (jadi komentar) dan blok baru. Bila blok scanner ditulis dengan bentuk lain dan tidak ikut jadi komentar, tunjukkan ke pemilik.

Hanya bila `validate` berhasil (`Valid configuration`):

```bash
sudo systemctl reload caddy
```

Bila `validate` gagal: **jangan reload**. Kembalikan backup (`sudo cp /etc/caddy/Caddyfile.bak-<waktu> /etc/caddy/Caddyfile`), lalu laporkan errornya.

Caddy meneruskan header `Host` dan WebSocket (`/ws`) otomatis. Sertifikat subdomain baru bisa butuh beberapa puluh detik: `sudo journalctl -u caddy -n 50 --no-pager`.

---

## Tahap 6: Verifikasi

```bash
curl -s http://127.0.0.1:8001/api/health; echo
curl -s -o /dev/null -w "bot publik: %{http_code}\n" https://btc.139.190.110.105.sslip.io/login
systemctl is-active mexc-scanner
systemctl is-active btc-trade-investment && curl -s -o /dev/null -w "BTC Trade and Investment: %{http_code}\n" http://127.0.0.1:8002/api/health
curl -sI https://contract.mexc.com/api/v1/contract/ping | head -n 1
sudo journalctl -u btc-ai-bot -n 50 --no-pager
free -h
```

Harus: health bot `"status":"ok"` dengan `db`, `feed_connected`, `loops_ok` = true; bot publik `200`; `mexc-scanner` **inactive**; BTC Trade and Investment (bila ada) sama seperti di Tahap 0. Pemilik lalu membuka `https://btc.139.190.110.105.sslip.io`, login, dan memastikan header menunjukkan **Feed live** serta tombol **Setting → Tes koneksi** (Telegram dan model AI) berhasil.

---

## Tahap 7: Update dari Git

```bash
cd /opt/btc-ai-bot
sudo -u btcbot git status --short          # harus kosong
sudo -u btcbot git rev-parse --short HEAD   # catat: versi untuk rollback
sudo mysql btc_ai_bot -e "SELECT account, side, status FROM trades WHERE status IN ('OPEN','PENDING')"
sudo -u btcbot .venv/bin/python scripts/db.py backup --full-only --out data/backups
sudo -u btcbot git pull --ff-only
sudo -u btcbot .venv/bin/pip install -r requirements.txt
sudo -u btcbot .venv/bin/python scripts/db.py status
sudo -u btcbot .venv/bin/python scripts/db.py apply
sudo systemctl restart btc-ai-bot
sleep 10; curl -s http://127.0.0.1:8001/api/health; echo
```

Jalankan satu per satu dan berhenti bila ada yang gagal. Prompt siap pakai untuk agent: [`prompt-agent-vps.md`](prompt-agent-vps.md).

- **Posisi terbuka:** selama bot mati, SL dan TP tidak dipantau. Saat start, candle 1m yang terlewat diputar ulang, jadi exit tetap tercatat, tetapi keputusan AI selama jeda tidak dikejar. Hindari restart di sekitar pergantian jam (menit 58–03), karena Entry Agent dan Position Manager bekerja saat candle 1h tutup.
- `db.py apply` menjalankan file baru di `database/update/` (lihat [`database/README.md`](../database/README.md)). Migrasi yang belum jalan juga otomatis dijalankan saat bot start.

Hanya service `btc-ai-bot` yang direstart; aplikasi lain tidak terpengaruh.

---

## Tahap 8: Backup Harian Database Bot (opsional)

Terpisah dari backup aplikasi lain (folder, file kredensial, dan baris cron sendiri). File kredensial memakai password dari `.env` bot tanpa mencetaknya:

```bash
sudo install -d -m 700 /opt/backups/btc-ai-bot
sudo bash -c 'umask 077; PW="$(grep "^DATABASE_URL=" /opt/btc-ai-bot/.env | sed -E "s#.*://[^:]+:([^@]+)@.*#\1#")"; printf "[client]\nhost=127.0.0.1\nuser=btc_user\npassword=%s\n" "$PW" > /root/.btc-backup.cnf'
```

Tambahkan **satu baris baru** di crontab root secara non-interaktif; baris backup aplikasi lain tetap utuh:

```bash
LINE='30 3 * * * bash -o pipefail -c '"'"'umask 077; mysqldump --defaults-extra-file=/root/.btc-backup.cnf --single-transaction --no-tablespaces btc_ai_bot | gzip > /opt/backups/btc-ai-bot/btc_$(date +\%F).sql.gz && find /opt/backups/btc-ai-bot -name "*.sql.gz" -mtime +14 -delete'"'"''
( sudo crontab -l 2>/dev/null | grep -v 'btc_ai_bot' ; echo "$LINE" ) | sudo crontab -
sudo crontab -l
```

Jam 03:30 (backup scanner jam 03:00; barisnya boleh dihapus pemilik karena datanya tidak berubah lagi), simpan 14 hari.

File backup berisi token Telegram dan API key terenkripsi, jadi hanya root yang boleh membacanya. `data/llm.key` tidak ikut: tanpa file itu, API key diisi ulang di Setting setelah restore.

---

## Rollback (melepas BTC AI Bot)

```bash
sudo systemctl disable --now btc-ai-bot
sudo rm /etc/systemd/system/btc-ai-bot.service && sudo systemctl daemon-reload
# hapus blok "btc.139.190.110.105.sslip.io { ... }" dari Caddyfile (atau kembalikan backup Tahap 5), lalu:
sudo caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy
```

Menghapus database `btc_ai_bot`, user `btc_user`, folder `/opt/btc-ai-bot`, atau user Linux `btcbot` bersifat permanen: **hanya atas perintah eksplisit pemilik**.

---

## Lampiran A: Swap 2 GB (hanya dengan persetujuan pemilik)

```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h
```

Lewati bila `swapon --show` sudah menampilkan swap.

---

## Troubleshooting

| Gejala | Penyebab | Solusi |
| :--- | :--- | :--- |
| `caddy validate` gagal setelah menambah blok | salah ketik di blok baru | kembalikan backup Caddyfile, perbaiki, validate lagi; jangan reload sebelum valid |
| Aplikasi lain ikut tidak bisa diakses | Caddyfile rusak / Caddy di-restart | kembalikan backup Caddyfile, `sudo systemctl reload caddy`; cek `journalctl -u caddy` |
| `502 Bad Gateway` di alamat bot | bot tidak jalan / port beda dengan blok Caddy | `systemctl status btc-ai-bot`; samakan `APP_PORT` di `.env` dengan `reverse_proxy` |
| `address already in use` di log bot | port 8001 masih dipakai, biasanya scanner menyala lagi | `sudo ss -ltnp`; pastikan `mexc-scanner` `inactive` dan `disabled` (Tahap 0b), restart bot |
| Sertifikat subdomain tidak terbit | IP di nama sslip.io salah | pastikan `btc.<IP_VPS>.sslip.io` memakai IP publik VPS yang benar |
| Login / Setting dibalas 403 | dashboard dibuka lewat alamat lain (IP langsung) | selalu buka lewat `https://btc.139.190.110.105.sslip.io` |
| Login berhasil lalu keluar lagi | akses lewat HTTP dengan `COOKIE_SECURE=true` | akses lewat HTTPS |
| `Access denied for user 'btc_user'` | password `.env` tidak sama dengan MySQL | ulangi blok database Tahap 2 (password baru, `.env` ditulis ulang), restart bot |
| Feed putus / TLS handshake gagal | `contract.mexc.com` diblokir dari VPS | pakai mirror `.fm` di Setting → Telegram & MEXC, restart bot |
| Server melambat / OOM | RAM habis untuk dua app + MySQL | `free -h`; tambah swap (Lampiran A) atau naikkan RAM VPS |
