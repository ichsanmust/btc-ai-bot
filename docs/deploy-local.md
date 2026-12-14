# Panduan Deploy Lokal (macOS): BTC AI Bot

Menjalankan bot terus-menerus di Mac sendiri: auto-start saat login, auto-restart bila crash, dan Mac tidak tidur selama bot jalan. Padanan lokal dari [`deploy-vps.md`](deploy-vps.md): **launchd** menggantikan systemd, dan tidak perlu reverse proxy karena dashboard hanya dibuka dari Mac ini.

Semua langkah memakai `scripts/local.sh` (jalankan dari folder project). `scripts/local.sh help` menampilkan daftar perintah.

## Aturan (sama dengan VPS)

- **Paper saja.** Jangan pernah menaruh API key MEXC di mana pun.
- Rahasia (key NanoGPT, token Telegram, password DB) **hanya di `.env`** (chmod 600, tidak di-commit). Jangan kirim isinya ke chat atau tangkapan layar.
- Satu proses, satu worker, bind `127.0.0.1:8000`. Jangan ubah `APP_HOST` ke `0.0.0.0` (dashboard jadi bisa diakses dari jaringan Wi-Fi).
- `COOKIE_SECURE=false` di lokal (HTTP). `true` hanya di VPS dengan HTTPS.
- `scripts/seed_demo.py` hanya untuk database demo, **jangan** ke database asli.

## Tahap 1: Prasyarat

- **Python 3.11+** (`python3 --version`).
- **MySQL 8** dari installer resmi (dev.mysql.com) atau Homebrew. Pastikan server jalan dan ikut start saat Mac nyala:
  - Installer resmi: **System Settings → MySQL** → *Start MySQL Server* dan centang *Start MySQL when your computer starts up*.
  - Homebrew: `brew services start mysql`.
  - Cek: `nc -z 127.0.0.1 3306 && echo MySQL jalan`.
- Password **root MySQL** Anda (dipakai sekali di Tahap 4).

## Tahap 2: Virtualenv

```bash
scripts/local.sh venv
```

## Tahap 3: `.env`

```bash
scripts/local.sh env
```

Perintah ini membuat `.env` dari `.env.example` (tidak menimpa `.env` yang sudah ada) dengan:

- `DATABASE_URL` ke `btc_user@127.0.0.1/btc_ai_bot` dengan **password acak**;
- mirror MEXC `contract.mexc.fm` (domain `contract.mexc.com` diblokir sebagian ISP Indonesia: TLS handshake gagal);
- `chmod 600`.

Lalu buka `.env` di editor dan isi sendiri:

```env
NANOGPT_API_KEY=...        # tanpa ini feed, chart, dan T1 Baseline tetap jalan, AI tidak
LLM_MODEL=...              # nama model NanoGPT, mis. DeepSeek / Qwen
TELEGRAM_BOT_TOKEN=...     # opsional
TELEGRAM_CHAT_ID=...       # opsional
```

## Tahap 4: Database MySQL

```bash
scripts/local.sh db
```

Skrip meminta **password root MySQL** (diketik di terminal, tidak tersimpan), membuat database `btc_ai_bot` (utf8mb4) dan user `btc_user` sesuai `DATABASE_URL`, lalu menjalankan migrasi. Aman diulang: bila user sudah ada, passwordnya disamakan dengan `.env`.

## Tahap 5: Akun Login Dashboard

```bash
.venv/bin/python -m bot.cli set-password --username admin
```

Password diketik di terminal (tidak tampil). Ulangi perintah yang sama untuk mengganti password.

## Tahap 6: Pasang Layanan launchd

```bash
scripts/local.sh install
```

Ini menulis `~/Library/LaunchAgents/com.btc-ai-bot.plist` dan langsung menjalankan bot:

- **auto-start** setiap kali Anda login ke macOS;
- **auto-restart** 10 detik setelah crash (`KeepAlive`);
- dibungkus `caffeinate -i -s` sehingga Mac tidak tidur selama bot jalan (lihat Tahap 9);
- log ke `data/logs/bot.log`.

Sebelum `install`, pastikan port 8000 kosong (tutup `python -m bot` yang dijalankan manual di terminal lain).

## Tahap 7: Verifikasi

```bash
scripts/local.sh status     # state = running + JSON health
scripts/local.sh logs       # Ctrl+C untuk keluar
```

`/api/health` sehat bila `"status":"ok"`, `"db":true`, `"feed_connected":true`. Buka `http://127.0.0.1:8000`, login, dan pastikan harga BTC di header bergerak serta status **Feed live**.

Peringatan yang normal di log bila belum diisi: `NANOGPT_API_KEY kosong`, `LLM_MODEL kosong`.

## Tahap 8: Perintah Sehari-hari

| Perintah | Fungsi |
|---|---|
| `scripts/local.sh status` | status layanan + health |
| `scripts/local.sh logs` | ikuti log |
| `scripts/local.sh restart` | restart (mis. setelah mengubah `.env`) |
| `scripts/local.sh stop` | hentikan sampai login berikutnya / `start` |
| `scripts/local.sh start` | jalankan lagi |
| `scripts/local.sh rotate` | potong log bila > 50 MB (simpan 1 cadangan `bot.log.1`) |
| `scripts/local.sh uninstall` | hapus layanan sepenuhnya |

Setting bot (risk, rem harian, model LLM) diubah dari halaman **Setting** di dashboard dan berlaku tanpa restart. Hanya perubahan `.env` yang butuh `restart`.

## Tahap 9: Supaya Jalan Terus (Sleep, Layar Mati, Terkunci)

Layanan sudah memakai `caffeinate -i -s` selama bot hidup, jadi aplikasi **Caffeine** tidak wajib; memakainya bersamaan juga tidak masalah.

| Kondisi | Bot tetap jalan? |
|---|---|
| Layar mati (display sleep) | **Ya** |
| Layar terkunci / screensaver | **Ya** |
| Idle lama, pakai charger | **Ya** (`-i` dan `-s`) |
| Idle lama, pakai baterai | **Ya** (`-i`); baterai akan terkuras |
| **Lid ditutup** | **Tidak**, Mac tetap tidur, kecuali *clamshell mode* (charger + monitor eksternal + keyboard/mouse) |
| Logout user macOS / Mac dimatikan | **Tidak**; jalan lagi otomatis setelah Anda login |
| Restart Mac (update macOS) | Jalan lagi setelah login. Dengan FileVault aktif, Mac menunggu Anda login dulu |

Tambahan yang disarankan: **System Settings → Battery → Options →** aktifkan *Prevent automatic sleeping on power adapter when the display is off*.

Bila Mac sempat tidur atau mati, saat bot hidup lagi ia memulihkan diri: candle 1 menit yang terlewat diputar ulang untuk SL/TP/likuidasi (urutan pesimistis bila SL dan TP tersentuh di candle yang sama). Keputusan AI yang seharusnya terjadi saat tidur tidak bisa dikejar. Untuk hasil paper yang akurat, usahakan Mac tetap menyala; untuk operasi 24/7 sungguhan gunakan VPS.

## Tahap 10: Update dari Git

```bash
git pull
.venv/bin/pip install -r requirements.txt
scripts/local.sh restart
```

Migrasi database jalan otomatis saat bot start.

## Tahap 11: Backup (opsional)

Buat file kredensial khusus (jangan taruh password di command line):

```bash
DBURL=$(grep ^DATABASE_URL= .env | cut -d= -f2-)
PW=$(echo "$DBURL" | sed -E 's#.*://[^:]+:([^@]+)@.*#\1#')
umask 077; printf '[client]\nuser=btc_user\npassword=%s\nhost=127.0.0.1\n' "$PW" > ~/.btc-backup.cnf
mkdir -p ~/btc-ai-bot-backup
/usr/local/mysql/bin/mysqldump --defaults-extra-file=$HOME/.btc-backup.cnf --single-transaction btc_ai_bot | gzip > ~/btc-ai-bot-backup/btc_ai_bot_$(date +%F).sql.gz
```

(Untuk MySQL dari Homebrew, pakai `mysqldump` saja.)

## Troubleshooting

| Gejala | Penyebab / solusi |
|---|---|
| Header **Feed putus**, log `TLS handshake` / `SSL` ke `contract.mexc.com` | ISP memblokir: pakai mirror `.fm` di `.env`, lalu `restart` |
| `status` menunjukkan `last exit code` ≠ 0 dan bot terus restart | lihat `scripts/local.sh logs`; biasanya MySQL mati atau `DATABASE_URL` salah |
| `Can't connect to MySQL server on '127.0.0.1'` | start MySQL (Tahap 1), lalu `restart` |
| `Access denied for user 'btc_user'` | jalankan lagi `scripts/local.sh db` |
| `address already in use` port 8000 | ada `python -m bot` lain jalan; tutup, lalu `restart` |
| Tidak bisa login, "belum ada user" di log | Tahap 5 |
| AI tidak pernah memutuskan | isi `NANOGPT_API_KEY` dan `LLM_MODEL`, lalu `restart` |
| Bot berhenti saat lid ditutup | normal di macOS; lihat Tahap 9 |
