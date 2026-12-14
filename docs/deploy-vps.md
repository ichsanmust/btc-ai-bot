# Panduan Deploy VPS: BTC AI Bot (Ubuntu 22.04 / 24.04)

Panduan bertahap dari **VPS baru (kosong)** sampai bot berjalan 24/7 (MySQL, WebSocket, HTTPS, systemd). Pilihan sudah ditetapkan: reverse proxy **Caddy**, tanpa domain, HTTPS gratis lewat **`<IP_VPS>.sslip.io`** (mis. IP `203.0.113.10` → `https://203.0.113.10.sslip.io`). VPS yang sudah menjalankan app lain (mis. MEXC AI Setup Scanner)? Pakai [`deploy-vps-existing.md`](deploy-vps-existing.md). Bot ini **paper trading saja**: tidak ada order sungguhan dan **tidak ada API key MEXC** di mana pun.

---

## Instruksi untuk AI Agent (tanyakan dulu sebelum eksekusi)

Jangan menjalankan instalasi, membuat user database, atau mengarang password/IP sebelum menanyakan hal berikut kepada pemilik dan mendapat konfirmasi:

1. IP publik VPS (dipakai untuk alamat `<IP_VPS>.sslip.io`). Repository: `https://github.com/ichsanmust/btc-ai-bot` branch `main`; bila repo private, cara clone (deploy key SSH atau token, disiapkan pemilik). Direktori instalasi (default `/opt/btc-ai-bot`), user Linux (default `btcbot`).
2. Reverse proxy **sudah ditetapkan: Caddy + sslip.io** (tanpa domain). Jangan memasang Nginx atau Certbot.
3. MySQL: sudah terpasang atau baru; nama database (default `btc_ai_bot`), user (default `btc_user`), password (pemilik yang menentukan; hindari karakter `@ # / ? %` agar `DATABASE_URL` aman).
4. Username dan password login dashboard (password kuat, ditentukan pemilik).
5. Apakah firewall `ufw` boleh diaktifkan (izinkan SSH dulu agar tidak terkunci) dan apakah backup MySQL harian dipasang.

`NANOGPT_API_KEY`, `TELEGRAM_BOT_TOKEN` dan `TELEGRAM_CHAT_ID` diisi pemilik sendiri di `.env`; jangan diminta atau dicetak di terminal bersama.

---

## Aturan Arsitektur (wajib)

1. **Satu worker.** Bot menjalankan loop in-memory (`BotRunner`); `python -m bot` sudah memakai `workers=1`. Jangan menjalankan lebih dari satu proses.
2. **Bind lokal saja.** App listen di `127.0.0.1:8000` di belakang Caddy. Jangan buka port 8000 atau 3306 ke publik. Uvicorn memakai `proxy_headers` dengan `forwarded_allow_ips=127.0.0.1`.
3. **Rahasia hanya di `.env`** (chmod 600): `DATABASE_URL`, `NANOGPT_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`. Tidak ditulis ke DB, log, atau respons API. **Jangan pernah** menaruh API key MEXC.
4. **`COOKIE_SECURE=true`** di VPS yang diakses lewat HTTPS. Cookie login baru bertanda `Secure` bila nilai ini `true`; bila `false` di balik HTTPS, cookie kurang terlindungi.
5. **Region VPS:** Singapura / Tokyo / Hong Kong (dekat MEXC). Di sana `contract.mexc.com` bawaan seharusnya langsung bekerja, tidak perlu mirror `.fm`.
6. Spesifikasi minimal: 1 vCPU, 1-2 GB RAM, 20 GB SSD, Python 3.11+.

---

## Tahap 1: Persiapan VPS dan Firewall

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y git curl ufw ca-certificates python3 python3-venv python3-pip build-essential

# User khusus aplikasi
sudo adduser --disabled-password --gecos "" btcbot

# Firewall: hanya SSH, 80, 443 (JANGAN buka 3306 dan 8000)
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable
sudo ufw status
```

Cek versi: `python3 --version` (butuh 3.11 atau lebih baru).

---

## Tahap 2: MySQL dan User Database

```bash
sudo apt install -y mysql-server
sudo systemctl enable --now mysql
```

Pastikan `bind-address = 127.0.0.1` di `/etc/mysql/mysql.conf.d/mysqld.cnf`. Ganti `GANTI_PASSWORD_KUAT`:

```bash
sudo mysql <<'SQL'
CREATE DATABASE IF NOT EXISTS btc_ai_bot CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'btc_user'@'127.0.0.1' IDENTIFIED BY 'GANTI_PASSWORD_KUAT';
GRANT ALL PRIVILEGES ON btc_ai_bot.* TO 'btc_user'@'127.0.0.1';
FLUSH PRIVILEGES;
SQL
```

Skema dibuat oleh migrasi Alembic (Tahap 3); tidak ada file SQL untuk diimpor.

---

## Tahap 3: Clone, Virtualenv, `.env`, Migrasi, Akun Login

```bash
sudo mkdir -p /opt/btc-ai-bot && sudo chown btcbot:btcbot /opt/btc-ai-bot
sudo -u btcbot git clone https://github.com/ichsanmust/btc-ai-bot.git /opt/btc-ai-bot
# Repo private? clone dengan deploy key SSH (git@github.com:ichsanmust/btc-ai-bot.git) atau token GitHub milik pemilik.
cd /opt/btc-ai-bot
sudo -u btcbot python3 -m venv .venv
sudo -u btcbot .venv/bin/pip install --upgrade pip
sudo -u btcbot .venv/bin/pip install -r requirements.txt
```

Salin contoh lalu edit `/opt/btc-ai-bot/.env`:

```bash
sudo -u btcbot cp /opt/btc-ai-bot/.env.example /opt/btc-ai-bot/.env
```

Isi dengan nilai berikut:

```env
DATABASE_URL=mysql+pymysql://btc_user:GANTI_PASSWORD_KUAT@127.0.0.1:3306/btc_ai_bot?charset=utf8mb4
NANOGPT_API_KEY=isi_sendiri
LLM_BASE_URL=https://nano-gpt.com/api/v1/chat/completions
LLM_MODEL=isi_nama_model
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
MEXC_BASE_URL=https://contract.mexc.com
MEXC_WS_URL=wss://contract.mexc.com/edge
APP_HOST=127.0.0.1
APP_PORT=8000
COOKIE_SECURE=true
```

Biaya simulasi (`TAKER_FEE_PCT`, `MAKER_FEE_PCT`, `SLIPPAGE_PCT`, `LIQ_BUFFER_PCT`, `MMR_FALLBACK`) boleh dibiarkan default.

```bash
sudo chown btcbot:btcbot .env && sudo chmod 600 .env

# Migrasi (juga jalan otomatis saat bot start) dan buat akun login
sudo -u btcbot .venv/bin/python -m bot.cli set-password --username admin
```

Perintah terakhir meminta password secara interaktif (tidak disimpan di shell history).

### Data Binance (opsional, hanya untuk tes)

Folder `data/binance/` hanya dipakai uji paritas T1 (`pytest`). Bot yang berjalan memakai data live MEXC, jadi **tidak perlu** menyalinnya ke VPS produksi. Bila ingin menjalankan tes di VPS: `scp -r data/binance btcbot@<IP>:/opt/btc-ai-bot/data/`.

> **`scripts/seed_demo.py` hanya untuk demo lokal dengan database terpisah (mis. `sqlite:///data/demo.db`). Jangan pernah dijalankan terhadap database asli/produksi.**

---

## Tahap 4: Service systemd

```bash
sudo cp /opt/btc-ai-bot/deploy/btc-ai-bot.service /etc/systemd/system/btc-ai-bot.service
sudo systemctl daemon-reload
sudo systemctl enable --now btc-ai-bot
sudo systemctl status btc-ai-bot --no-pager
```

Cek kesehatan lokal:

```bash
curl -s http://127.0.0.1:8000/api/health
```

Respons berisi `status` (`ok` bila DB, feed, dan loop sehat), `db`, `feed_connected`, `last_tick_age_s`, `loops_ok`. `degraded` pada detik-detik awal start itu wajar; HTTP 503 berarti database gagal dicek.

---

## Tahap 5: Caddy + HTTPS Gratis via sslip.io

Tanpa domain: `<IP_VPS>.sslip.io` otomatis mengarah ke IP VPS tanpa setting DNS, dan Caddy mengambil sertifikat Let's Encrypt sendiri. Port 80 dan 443 harus terbuka (sudah di Tahap 1) agar sertifikat bisa diterbitkan.

```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy
```

Pasang Caddyfile dengan IP publik VPS (ganti `203.0.113.10`):

```bash
IP_VPS=203.0.113.10
sed "s/203.0.113.10/$IP_VPS/" /opt/btc-ai-bot/deploy/Caddyfile.example | sudo tee /etc/caddy/Caddyfile
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl enable --now caddy
sudo systemctl reload caddy
```

Hasilnya `/etc/caddy/Caddyfile`:

```caddy
203.0.113.10.sslip.io {
    encode gzip
    reverse_proxy 127.0.0.1:8000
}
```

Caddy meneruskan header `Host` dan WebSocket (`/ws`) secara otomatis, jadi tidak ada konfigurasi tambahan. Dashboard: `https://<IP_VPS>.sslip.io`. Sertifikat pertama bisa butuh beberapa puluh detik; pantau dengan `sudo journalctl -u caddy -f`.

> Jangan akses lewat `http://<IP_VPS>` langsung: password login lewat tanpa enkripsi, dan dengan `COOKIE_SECURE=true` cookie login tidak terkirim lewat HTTP.

> Bila kelak punya domain: arahkan A-record ke IP VPS, ganti baris `<IP_VPS>.sslip.io` di Caddyfile dengan nama domain, lalu `sudo systemctl reload caddy`.

---

## Tahap 6: Verifikasi

```bash
sudo journalctl -u btc-ai-bot -f -n 100
curl -s http://127.0.0.1:8000/api/health
curl -sI https://contract.mexc.com/api/v1/contract/ping | head -n 5
```

Lalu buka `https://<IP_VPS>.sslip.io`, login, dan pastikan chart Dashboard bergerak. Pada awal berjalan, tanpa `NANOGPT_API_KEY` bot tetap menjalankan feed, chart, dan T1 Baseline.

---

## Tahap 7: Update dari Git

```bash
cd /opt/btc-ai-bot
sudo -u btcbot git pull
sudo -u btcbot .venv/bin/pip install -r requirements.txt
sudo systemctl restart btc-ai-bot
sudo systemctl status btc-ai-bot --no-pager
```

Migrasi database jalan otomatis saat bot start. Posisi terbuka dipulihkan dari candle 1m saat start.

---

## Tahap 8: Backup MySQL Harian (cron)

```bash
sudo mkdir -p /opt/backups/btc-ai-bot
sudo crontab -e
```

Simpan kredensial di file opsi yang hanya bisa dibaca root (jangan taruh password di baris perintah cron, karena terlihat di `ps` dan di crontab):

```bash
sudo tee /root/.btc-backup.cnf >/dev/null <<'CNF'
[client]
host=127.0.0.1
user=btc_user
password=GANTI_PASSWORD_KUAT
CNF
sudo chmod 600 /root/.btc-backup.cnf
```

```cron
0 3 * * * bash -o pipefail -c 'mysqldump --defaults-extra-file=/root/.btc-backup.cnf --single-transaction btc_ai_bot | gzip > /opt/backups/btc-ai-bot/btc_$(date +\%F).sql.gz && find /opt/backups/btc-ai-bot -name "*.sql.gz" -mtime +14 -delete'
```

Backup jam 03:00, simpan 14 hari. `pipefail` membuat dump yang gagal menghentikan baris ini sebelum rotasi, jadi backup lama tidak ikut terhapus. Sebaiknya salin berkala ke luar VPS.

---

## Troubleshooting Cepat

| Gejala | Penyebab umum | Solusi |
| :--- | :--- | :--- |
| Browser: sertifikat tidak valid / situs tidak bisa dibuka | Caddy belum dapat sertifikat (port 80/443 tertutup, IP salah di Caddyfile) | `sudo ufw status` (80 dan 443 harus ALLOW); cek IP di `/etc/caddy/Caddyfile`; `sudo journalctl -u caddy -n 50`. |
| `502 Bad Gateway` | Bot tidak jalan di `127.0.0.1:8000` | `sudo systemctl status btc-ai-bot`; `curl -s http://127.0.0.1:8000/api/health`. |
| Login / simpan Setting dibalas 403 | Membuka lewat alamat lain (mis. IP langsung) sehingga `Origin` tidak cocok | Selalu buka lewat `https://<IP_VPS>.sslip.io`. |
| Login berhasil tapi langsung keluar lagi | `COOKIE_SECURE=true` tetapi akses lewat HTTP | Akses lewat HTTPS, atau (hanya lokal) set `false`. |
| Feed tidak tersambung / TLS handshake gagal | ISP/region memblokir `contract.mexc.com` | Di VPS Singapura/Tokyo/HK biasanya aman. Bila perlu, pakai mirror `MEXC_BASE_URL=https://contract.mexc.fm` dan `MEXC_WS_URL=wss://contract.mexc.fm/edge`. |
| `status: degraded` terus | Feed putus atau loop mati | Lihat `journalctl -u btc-ai-bot -f`; cek koneksi keluar ke MEXC. |
| `Can't connect to MySQL server` | MySQL mati atau host user salah | `sudo systemctl status mysql`; `DATABASE_URL` pakai `127.0.0.1`, cocok dengan `'btc_user'@'127.0.0.1'`. |
| Loop berjalan ganda | Lebih dari satu proses bot | Pastikan hanya satu service `btc-ai-bot` berjalan. |
| Restart lambat, `stop-sigterm timed out` | Koneksi `/ws` browser masih terbuka | `TimeoutStopSec=15` sudah di file service; `daemon-reload` lalu restart. |
