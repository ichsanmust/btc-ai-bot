# Panduan Deploy VPS Baru: BTC AI Bot (Ubuntu 22.04 / 24.04)

Panduan bertahap dari **VPS baru (kosong)** sampai bot berjalan 24/7 (MySQL, WebSocket, HTTPS, systemd). Pilihan sudah ditetapkan: reverse proxy **Caddy**, tanpa domain, HTTPS gratis lewat **`btc-ai-bot.<IP_VPS>.sslip.io`** (mis. IP `203.0.113.10` → `https://btc-ai-bot.203.0.113.10.sslip.io`). Bot ini **paper trading saja**: tidak ada order sungguhan dan **tidak ada API key MEXC** di mana pun.

VPS yang sudah menjalankan app lain (mis. BTC Trade and Investment)? Pakai [`deploy-vps-existing.md`](deploy-vps-existing.md).

**Panduan ini menimpa `/etc/caddy/Caddyfile`, jadi hanya untuk VPS kosong.** Bila BTC AI Bot, BTC Crypto Trade and Investment, atau Cashflow sudah terpasang, berhenti dan pakai panduan existing. Bila app lain dipasang belakangan, ikuti [Peta aplikasi di VPS](deploy-vps-existing.md#peta-aplikasi-di-vps-saling-melindungi) untuk setiap update dan rollback.

---

## Instruksi untuk AI Agent (Claude CLI di VPS) — baca dulu

**Aturan:**

1. Jalankan **Tahap 0** dulu dan laporkan hasilnya ke pemilik. Berhenti dan tanyakan bila ada kondisi **STOP**.
2. **Rahasia:** password database dibuat acak dan langsung ditulis ke `.env` (Tahap 2); jangan dicetak ke terminal atau chat. Koneksi AI (termasuk API key) serta token dan chat ID Telegram diisi **pemilik sendiri** di halaman Setting. Password login dashboard diketik **pemilik sendiri** (Tahap 3); agent tidak boleh meminta, menebak, atau mencetaknya.
3. **Paper saja:** tidak ada API key MEXC di mana pun.
4. **Jangan memakai perintah yang tidak pernah selesai** (`journalctl -f`, `tail -f`) atau interaktif (`crontab -e`, `nano`): semua perintah di panduan ini sudah dalam bentuk non-interaktif.
5. Jangan memasang Nginx atau Certbot. Proxy sudah ditetapkan: Caddy + sslip.io.
6. **Jalankan setiap blok kode sebagai satu perintah** (satu panggilan shell). Variabel shell seperti `DB_PW`, `PW`, `IP_VPS` tidak terbawa ke blok berikutnya; blok yang memerlukannya sudah mendefinisikannya sendiri.

**Tanyakan ke pemilik sebelum eksekusi:**

1. IP publik VPS (untuk alamat `btc-ai-bot.<IP_VPS>.sslip.io`). Agent boleh mengusulkan hasil `curl -4 -s https://api.ipify.org`, tapi pemilik yang mengonfirmasi.
2. Akses clone repo `https://github.com/ichsanmust/btc-ai-bot` branch `main` (bila private: deploy key SSH atau token, disiapkan pemilik). Direktori instalasi (default `/opt/btc-ai-bot`), user Linux (default `btcbot`).
3. Boleh membuat password database acak (tidak ditampilkan, hanya ada di `.env`)?
4. Username login dashboard (default `admin`).
5. Isi database: impor dari Mac atau mulai kosong (Tahap 2)?
6. Boleh mengaktifkan firewall `ufw` (port SSH yang sedang dipakai diizinkan dulu)? Pasang backup MySQL harian (Tahap 7)?

---

## Aturan Arsitektur (wajib)

1. **Satu worker.** Bot menjalankan loop in-memory (`BotRunner`); `python -m bot` sudah memakai `workers=1`. Jangan menjalankan lebih dari satu proses.
2. **Bind lokal saja.** App listen di `127.0.0.1:8001` di belakang Caddy. Jangan buka port 8001 atau 3306 ke publik. Uvicorn memakai `proxy_headers` dengan `forwarded_allow_ips=127.0.0.1`.
3. **Rahasia:** `DATABASE_URL` hanya di `.env` (chmod 600). API key LLM diisi di Setting dan tersimpan **terenkripsi** di DB; kunci enkripsinya di `data/llm.key` (dibuat otomatis, chmod 600, jangan di-commit). Token dan chat ID Telegram tersimpan di DB. Tidak satu pun ditulis ke log atau respons API.
4. **`COOKIE_SECURE=true`** karena diakses lewat HTTPS.
5. **Region VPS:** Singapura / Tokyo / Hong Kong (dekat MEXC). Di sana `contract.mexc.com` bawaan seharusnya langsung bekerja, tidak perlu mirror `.fm`.
6. Spesifikasi minimal: 1 vCPU, 1–2 GB RAM, 20 GB SSD, **Python 3.11+**.

---

## Tahap 0: Pemeriksaan (read-only)

```bash
lsb_release -ds; python3 --version
free -h; df -h /
sudo ss -ltnp | grep -E ':(22|80|443|3306|8001)\b' || true
sudo ss -ltnp | grep -E 'sshd|"systemd"'
systemctl is-active mysql caddy nginx apache2 2>/dev/null || true
sudo ufw status || true
id btcbot 2>/dev/null; ls -d /opt/btc-ai-bot 2>/dev/null || true
```

**STOP dan tanyakan pemilik bila:**

- Port 80/443 sudah dipakai, atau `mysql`/`caddy`/`nginx`/`apache2` sudah `active`: VPS ini **tidak kosong**; pakai [`deploy-vps-existing.md`](deploy-vps-existing.md).
- `python3 --version` < 3.11 (Ubuntu 22.04 bawaan 3.10): usulkan Python 3.12 dari PPA deadsnakes, tunggu persetujuan, lalu pakai `python3.12` di Tahap 2:
  ```bash
  sudo add-apt-repository -y ppa:deadsnakes/ppa
  sudo apt install -y python3.12 python3.12-venv
  ```
- SSH memakai port selain 22 (lihat baris `sshd` atau `systemd`; Ubuntu 24.04 membuka port SSH lewat systemd): di Tahap 1 izinkan **port itu** di `ufw`, bukan hanya `OpenSSH`.
- User `btcbot` atau folder `/opt/btc-ai-bot` sudah ada (instalasi sebelumnya).
- `free -h` kolom *available* < 300 MB: usulkan swap 2 GB (lihat Lampiran A).

---

## Tahap 1: Persiapan VPS dan Firewall

```bash
sudo apt update && sudo DEBIAN_FRONTEND=noninteractive apt upgrade -y
sudo apt install -y git curl ufw ca-certificates python3 python3-venv python3-pip build-essential
sudo adduser --disabled-password --gecos "" btcbot
```

Firewall: hanya SSH, 80, 443 (JANGAN buka 3306 dan 8001). Bila SSH bukan port 22, ganti `OpenSSH` dengan `<PORT_SSH>/tcp`:

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable
sudo ufw status
```

---

## Tahap 2: MySQL, Clone, Virtualenv, `.env`

```bash
sudo DEBIAN_FRONTEND=noninteractive apt install -y mysql-server
sudo systemctl enable --now mysql
sudo grep -E '^\s*bind-address' /etc/mysql/mysql.conf.d/mysqld.cnf || echo "bind-address default: 127.0.0.1"
```

Clone dan virtualenv (pakai `python3.12` bila Tahap 0 memasangnya):

```bash
sudo mkdir -p /opt/btc-ai-bot && sudo chown btcbot:btcbot /opt/btc-ai-bot
sudo -u btcbot git clone https://github.com/ichsanmust/btc-ai-bot.git /opt/btc-ai-bot
# Repo private? clone dengan deploy key SSH (git@github.com:ichsanmust/btc-ai-bot.git) atau token milik pemilik.
cd /opt/btc-ai-bot
sudo -u btcbot python3 -m venv .venv
sudo -u btcbot .venv/bin/pip install --upgrade pip
sudo -u btcbot .venv/bin/pip install -r requirements.txt
```

Database, user, dan `.env` dalam satu blok. Password dibuat acak dan tidak pernah dicetak:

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

Pemilik menyiapkan filenya di Mac dengan urutan di [`prompt-agent-vps.md`](prompt-agent-vps.md) (**bot di Mac dimatikan dulu**), lalu mengirim `btcbot_full.sql.gz` ke folder home user SSH. File itu rahasia dan sengaja tidak ada di git.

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

Kunci API AI: **dilewati** kecuali pemilik mengirim `btcbot_llm.key`. Tanpa file ini API key yang ikut terimpor tidak bisa dibuka, jadi AI belum bisa mengambil keputusan sampai pemilik mengisi ulang API key di Setting → **Kelola koneksi AI**; bot membuat kunci baru sendiri saat itu. Bila filenya dikirim:

```bash
sudo install -m 600 -o btcbot -g btcbot "$HOME/btcbot_llm.key" /opt/btc-ai-bot/data/llm.key
```

Lalu, baik impor maupun mulai kosong, jalankan migrasi dan update database:

```bash
cd /opt/btc-ai-bot
sudo -u btcbot .venv/bin/python -m alembic upgrade head
sudo -u btcbot .venv/bin/python scripts/db.py apply
```

Setelah impor: akun login sama dengan di Mac (tahap Akun Login dilewati), token Telegram dan koneksi AI ikut terbawa, tetapi API key AI diisi ulang bila `llm.key` tidak dikirim. **Bot di Mac jangan dinyalakan lagi**: dua bot berjalan berarti dua histori yang berbeda, notifikasi ganda, dan kuota AI terpakai dua kali. Setelah pemilik memastikan datanya benar, hapus `~/btcbot_full.sql.gz` (dan `~/btcbot_llm.key` bila dikirim) di VPS.

Cek tanpa membuka rahasia (nama variabel dan daftar tabel saja):

```bash
sudo grep -oE '^[A-Z_]+=' /opt/btc-ai-bot/.env | tr '\n' ' '; echo
cd /opt/btc-ai-bot && sudo -u btcbot .venv/bin/python -c "from sqlalchemy import create_engine, inspect; from bot.config import get_env; print(sorted(inspect(create_engine(get_env().database_url)).get_table_names()))"
```

Biaya simulasi memakai default dan bisa diubah di halaman Setting.

Bila mulai kosong: setelah bot jalan, **pemilik** mengisi sendiri di halaman Setting: **Kelola koneksi AI** (tipe API, URL, model, API key; klik **Tes** lalu **Pakai**) dan **Telegram, MEXC & Binance** (opsional). API key disimpan terenkripsi; kuncinya di `data/llm.key`, yang tidak ikut backup database. Kalau file itu hilang, API key diisi ulang di Setting.

Tanpa koneksi AI aktif, bot tetap menjalankan feed, chart, dan T1 Baseline; AI tidak.

> Folder `data/binance/` hanya untuk tes paritas T1 dan tidak perlu disalin ke VPS.

---

## Tahap 3: Akun Login Dashboard (dijalankan pemilik)

Lewati bila database diimpor: akun login sama dengan di Mac.

Password diketik interaktif dan tidak boleh lewat agent. Pemilik menjalankan sendiri di sesi SSH:

```bash
cd /opt/btc-ai-bot && sudo -u btcbot .venv/bin/python -m bot.cli set-password --username admin
```

Agent cukup mengecek user sudah ada:

```bash
cd /opt/btc-ai-bot && sudo -u btcbot .venv/bin/python -c "from sqlalchemy import create_engine, text; from bot.config import get_env; e=create_engine(get_env().database_url); print([r[0] for r in e.connect().execute(text('select username from users'))])"
```

---

## Tahap 4: Service systemd

```bash
sudo cp /opt/btc-ai-bot/deploy/btc-ai-bot.service /etc/systemd/system/btc-ai-bot.service
sudo systemctl daemon-reload
sudo systemctl enable --now btc-ai-bot
sleep 8
sudo systemctl status btc-ai-bot --no-pager | head -n 12
curl -s http://127.0.0.1:8001/api/health; echo
```

Respons berisi `status` (`ok` bila DB, feed, dan loop sehat), `db`, `feed_connected`, `last_tick_age_s`, `loops_ok`. `degraded` pada detik-detik awal wajar; ulangi `curl` setelah beberapa detik. HTTP 503 berarti database gagal dicek.

### Pemantau di luar bot (Telegram bila bot mati)

Layanan kecil terpisah yang membaca `/api/health` tiap menit. Bila tidak sehat 3 kali berturut-turut, pemilik mendapat satu Telegram, lalu satu lagi saat normal. Tidak menulis apa pun ke database dan tidak me-restart bot.

```bash
sudo cp /opt/btc-ai-bot/deploy/btc-ai-bot-watch.service /etc/systemd/system/btc-ai-bot-watch.service
sudo systemctl daemon-reload
sudo systemctl enable --now btc-ai-bot-watch
sudo systemctl status btc-ai-bot-watch --no-pager | head -n 6
```

Pemantau ini ikut mati bila VPS mati seluruhnya. Untuk itu perlu pemantau di luar VPS (misalnya layanan uptime gratis) yang membuka alamat publik `/api/health`; pendaftarannya dilakukan pemilik.

---

## Tahap 5: Caddy + HTTPS Gratis via sslip.io

`btc-ai-bot.<IP_VPS>.sslip.io` otomatis mengarah ke IP VPS tanpa setting DNS, dan Caddy mengambil sertifikat Let's Encrypt sendiri. Port 80 dan 443 harus terbuka (Tahap 1).

```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
sudo apt update && sudo apt install -y caddy
```

Pasang Caddyfile dengan IP publik VPS yang sudah dikonfirmasi pemilik (ganti `203.0.113.10`):

```bash
IP_VPS=203.0.113.10
sed "s/203.0.113.10/$IP_VPS/" /opt/btc-ai-bot/deploy/Caddyfile.example | sudo tee /etc/caddy/Caddyfile >/dev/null
sudo cat /etc/caddy/Caddyfile
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl enable caddy
sudo systemctl reload caddy || sudo systemctl restart caddy
```

Hasilnya `/etc/caddy/Caddyfile`:

```caddy
btc-ai-bot.203.0.113.10.sslip.io {
    encode gzip
    reverse_proxy 127.0.0.1:8001
}
```

Caddy meneruskan header `Host` dan WebSocket (`/ws`) secara otomatis. Sertifikat pertama bisa butuh beberapa puluh detik; cek dengan `sudo journalctl -u caddy -n 50 --no-pager`.

> Jangan akses lewat `http://<IP_VPS>` langsung: password login lewat tanpa enkripsi, dan dengan `COOKIE_SECURE=true` cookie login tidak terkirim lewat HTTP.

> Bila kelak punya domain: arahkan A-record ke IP VPS, ganti baris `btc-ai-bot.<IP_VPS>.sslip.io` di Caddyfile dengan nama domain, `caddy validate`, lalu `sudo systemctl reload caddy`.

---

## Tahap 6: Verifikasi

```bash
IP_VPS=203.0.113.10   # IP yang sama dengan Tahap 5
curl -s http://127.0.0.1:8001/api/health; echo
curl -s -o /dev/null -w "publik /login: %{http_code}\n" "https://btc-ai-bot.${IP_VPS}.sslip.io/login"
curl -sI https://contract.mexc.com/api/v1/contract/ping | head -n 1
curl -s -o /dev/null -w "binance: %{http_code}\n" --max-time 8 https://data-api.binance.vision/api/v3/ping
sudo journalctl -u btc-ai-bot -n 50 --no-pager
sudo ufw status
```

Bila `binance` bukan 200: bot tetap jalan, hanya delta AI Perencana yang kosong. Laporkan ke pemilik; gantinya di Setting → Telegram, MEXC & Binance → Alamat Binance.

Harus: health `"status":"ok"` dengan `db`, `feed_connected`, `loops_ok` = true; `/login` publik `200`. Pemilik lalu membuka `https://btc-ai-bot.<IP_VPS>.sslip.io`, login, memastikan header **Feed live**, kartu **Status sistem** terisi, dan **Setting → Tes koneksi** (Telegram dan model AI) berhasil.

Setelah mengisi atau mengubah `.env`: `sudo systemctl restart btc-ai-bot`.

---

## Tahap 7: Backup MySQL Harian (opsional)

File kredensial root-only memakai password dari `.env` tanpa mencetaknya, lalu satu baris cron ditambahkan secara non-interaktif:

```bash
sudo install -d -m 700 /opt/backups/btc-ai-bot
sudo bash -c 'umask 077; PW="$(grep "^DATABASE_URL=" /opt/btc-ai-bot/.env | sed -E "s#.*://[^:]+:([^@]+)@.*#\1#")"; printf "[client]\nhost=127.0.0.1\nuser=btc_user\npassword=%s\n" "$PW" > /root/.btc-backup.cnf'
LINE='0 3 * * * bash -o pipefail -c '"'"'umask 077; mysqldump --defaults-extra-file=/root/.btc-backup.cnf --single-transaction --no-tablespaces btc_ai_bot | gzip > /opt/backups/btc-ai-bot/btc_$(date +\%F).sql.gz && find /opt/backups/btc-ai-bot -name "*.sql.gz" -mtime +14 -delete'"'"''
( sudo crontab -l 2>/dev/null | grep -v 'btc_ai_bot' ; echo "$LINE" ) | sudo crontab -
sudo crontab -l
```

Backup jam 03:00, simpan 14 hari. `pipefail` membuat dump yang gagal berhenti sebelum rotasi, jadi backup lama tidak ikut terhapus. Uji sekali: `sudo bash -o pipefail -c 'umask 077; mysqldump --defaults-extra-file=/root/.btc-backup.cnf --single-transaction --no-tablespaces btc_ai_bot | gzip > /opt/backups/btc-ai-bot/uji.sql.gz; ls -lh /opt/backups/btc-ai-bot'`. Sebaiknya salin berkala ke luar VPS.

File backup berisi token Telegram dan API key terenkripsi, jadi hanya root yang boleh membacanya. `data/llm.key` tidak ikut: tanpa file itu, API key diisi ulang di Setting setelah restore.

---

## Tahap 8: Update dari Git

```bash
(
set -e   # berhenti di perintah pertama yang gagal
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
)
```

Blok ini berhenti sendiri di perintah pertama yang gagal. Bila hasil health tidak muncul di akhir, update belum selesai: laporkan pesan terakhirnya dan jangan melanjutkan. Prompt siap pakai untuk agent: [`prompt-agent-vps.md`](prompt-agent-vps.md).

- **Posisi terbuka:** selama bot mati, SL dan TP tidak dipantau. Saat start, candle 1m yang terlewat diputar ulang, jadi exit tetap tercatat, tetapi keputusan AI selama jeda tidak dikejar. Hindari restart di sekitar pergantian jam (menit 58–03), karena Entry Agent dan Position Manager bekerja saat candle 1h tutup.
- `db.py apply` menjalankan file baru di `database/update/` (lihat [`database/README.md`](../database/README.md)). Migrasi yang belum jalan juga otomatis dijalankan saat bot start.

---

## Lampiran A: Swap 2 GB (hanya dengan persetujuan pemilik)

```bash
swapon --show
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h
```

Lewati bila `swapon --show` sudah menampilkan swap.

---

## Troubleshooting Cepat

| Gejala | Penyebab umum | Solusi |
| :--- | :--- | :--- |
| Browser: sertifikat tidak valid / situs tidak bisa dibuka | Caddy belum dapat sertifikat (port 80/443 tertutup, IP salah di Caddyfile) | `sudo ufw status` (80 dan 443 harus ALLOW); cek IP di `/etc/caddy/Caddyfile`; `sudo journalctl -u caddy -n 50 --no-pager`. |
| `502 Bad Gateway` | Bot tidak jalan di `127.0.0.1:8001` | `sudo systemctl status btc-ai-bot --no-pager`; `curl -s http://127.0.0.1:8001/api/health`. |
| Login / simpan Setting dibalas 403 | Membuka lewat alamat lain (mis. IP langsung) sehingga `Origin` tidak cocok | Selalu buka lewat `https://btc-ai-bot.<IP_VPS>.sslip.io`. |
| Login berhasil tapi langsung keluar lagi | `COOKIE_SECURE=true` tetapi akses lewat HTTP | Akses lewat HTTPS. |
| Feed tidak tersambung / TLS handshake gagal | Region memblokir `contract.mexc.com` | Isi mirror `https://contract.mexc.fm` dan `wss://contract.mexc.fm/edge` di Setting → Telegram, MEXC & Binance, lalu restart. |
| `status: degraded` terus | Feed putus atau loop mati | `sudo journalctl -u btc-ai-bot -n 100 --no-pager`; cek koneksi keluar ke MEXC. |
| `Can't connect to MySQL server` | MySQL mati atau host user salah | `sudo systemctl status mysql --no-pager`; `DATABASE_URL` pakai `127.0.0.1`, cocok dengan `'btc_user'@'127.0.0.1'`. |
| `Access denied for user 'btc_user'` | Password `.env` tidak sama dengan MySQL | Ulangi blok database Tahap 2 (password baru, `.env` ditulis ulang), lalu restart. |
| Terkunci dari SSH setelah `ufw enable` | Port SSH bukan 22 dan tidak diizinkan | Masuk lewat konsol web penyedia VPS, `sudo ufw allow <PORT_SSH>/tcp`. |
| Loop berjalan ganda | Lebih dari satu proses bot | Pastikan hanya satu service `btc-ai-bot` berjalan. |
| Restart lambat, `stop-sigterm timed out` | Koneksi `/ws` browser masih terbuka | `TimeoutStopSec=15` sudah di file service. |
