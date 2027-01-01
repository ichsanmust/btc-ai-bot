# Panduan Deploy Lokal (macOS): BTC AI Bot

Menjalankan bot di Mac sendiri dengan MySQL lokal. Ada dua cara menjalankan (Tahap 6):

- **A. Manual di terminal** (`caffeinate -is .venv/bin/python -m bot`): sederhana, berhenti saat terminal ditutup.
- **B. Layanan launchd**: auto-start saat login, auto-restart bila crash, Mac tidak tidur selama bot jalan.

Padanan lokal dari [`deploy-vps.md`](deploy-vps.md): launchd menggantikan systemd, dan tidak perlu reverse proxy karena dashboard hanya dibuka dari Mac ini. Semua langkah memakai `scripts/local.sh` dari folder project (`scripts/local.sh help` menampilkan daftar perintah).

---

## Instruksi untuk AI Agent (Claude CLI / Claude desktop) — baca dulu

**Aturan:**

1. **Rahasia:** jangan membaca, mencetak, atau mengirim isi `.env` ke chat. Untuk mengecek, tampilkan **nama variabel saja** (perintah di Tahap 3). Key NanoGPT, token Telegram, password root MySQL, dan password login dashboard **diisi/diketik pemilik sendiri**.
2. **Langkah yang dijalankan pemilik** (butuh password yang diketik): Tahap 4 (`scripts/local.sh db`, password root MySQL) dan Tahap 5 (`set-password`). Agent menyiapkan perintahnya, misalnya di tab terminal, lalu menunggu pemilik selesai; setelah itu agent memverifikasi.
3. **Jangan memakai perintah yang tidak pernah selesai** (`scripts/local.sh logs`, `tail -f`) untuk dirimu sendiri; pakai `tail -n 50 data/logs/bot.log`.
4. Memasang layanan launchd (Tahap 6B) menulis file di `~/Library/LaunchAgents` dan menjalankan bot otomatis setiap login: **tanyakan pemilik dulu** apakah ingin cara A (manual) atau B (layanan).
5. Hanya **satu** bot yang boleh jalan (port 8001).
6. **Paper saja:** tidak ada API key MEXC di mana pun.

**Tanyakan ke pemilik:** cara jalan A atau B (Tahap 6), username login (default `admin`), dan apakah `contract.mexc.com` bisa diakses dari jaringannya (Tahap 0 mengecek ini).

---

## Aturan (sama dengan VPS)

- Rahasia (key NanoGPT, password DB) **hanya di `.env`** (chmod 600, tidak di-commit). Token Telegram diisi pemilik di halaman Setting dan tersimpan di database.
- Satu proses, satu worker, bind `127.0.0.1:8001`. Jangan ubah `APP_HOST` ke `0.0.0.0` (dashboard jadi bisa diakses dari jaringan Wi-Fi).
- `COOKIE_SECURE=false` di lokal (HTTP). `true` hanya di VPS dengan HTTPS.

---

## Tahap 0: Pemeriksaan

```bash
cd "<folder project>"
for p in python3.13 python3.12 python3.11 python3; do command -v $p >/dev/null && echo "$p: $($p --version)"; done
nc -z 127.0.0.1 3306 && echo "MySQL jalan" || echo "MySQL TIDAK jalan"
ls /usr/local/mysql/bin/mysql 2>/dev/null || command -v mysql || echo "klien mysql tidak ditemukan"
lsof -nP -iTCP:8001 -sTCP:LISTEN || echo "port 8001 kosong"
test -f .env && echo ".env sudah ada" || echo ".env belum ada"
launchctl print gui/$(id -u)/com.btc-ai-bot >/dev/null 2>&1 && echo "layanan launchd terpasang" || echo "layanan launchd tidak terpasang"
curl -s -o /dev/null -w "contract.mexc.com: %{http_code}\n" --max-time 8 https://contract.mexc.com/api/v1/contract/ping || echo "contract.mexc.com: GAGAL (pakai mirror .fm)"
curl -s -o /dev/null -w "binance: %{http_code}\n" --max-time 8 https://data-api.binance.vision/api/v3/ping
```

**Berhenti dan tanyakan pemilik bila:**

- Tidak ada Python ≥ 3.11 (`python3` bawaan macOS adalah 3.9): pasang dari python.org atau `brew install python@3.12`.
- MySQL tidak jalan atau tidak terpasang: pasang MySQL 8 (installer resmi dev.mysql.com atau `brew install mysql`). Installer resmi: **System Settings → MySQL** → *Start MySQL Server* dan centang *Start MySQL when your computer starts up*. Homebrew: `brew services start mysql`.
- Port 8001 sudah dipakai (bot lain atau app lain masih jalan).

---

## Tahap 1: Virtualenv

```bash
scripts/local.sh venv
```

Skrip memilih Python 3.11+ yang tersedia (atau `PYTHON=/path/python3.12 scripts/local.sh venv`).

---

## Tahap 2: `.env`

```bash
scripts/local.sh env
```

Membuat `.env` dari `.env.example` (**tidak menimpa** `.env` yang sudah ada) dengan:

- `DATABASE_URL` ke `btc_user@127.0.0.1/btc_ai_bot` dengan **password acak** (huruf+angka, tidak dienkripsi; dilindungi `chmod 600`);
- `chmod 600`.

---

## Tahap 3: Isi Rahasia (pemilik)

Tidak ada rahasia lain yang diisi di `.env`. Setelah bot jalan (Tahap 6), pemilik mengisi sendiri di halaman Setting:

- **Kelola koneksi AI**: nama, tipe API (OpenAI-compatible atau Anthropic), URL, model, thinking, dan API key, lalu klik **Tes** dan **Pakai**. Tanpa koneksi aktif, feed, chart, dan T1 Baseline tetap jalan, AI tidak.
- **Telegram, MEXC & Binance**: token dan chat ID Telegram (opsional).

API key disimpan terenkripsi di database. Kunci enkripsinya di `data/llm.key` (dibuat otomatis, chmod 600, tidak masuk git dan tidak ikut backup database). Kalau file itu hilang, API key diisi ulang di Setting; setelan lain tidak terpengaruh.
 Bila Tahap 0 menunjukkan `contract.mexc.com` gagal, isi juga mirror `https://contract.mexc.fm` dan `wss://contract.mexc.fm/edge` di sana, lalu restart bot; sebelum itu status feed wajar belum tersambung.

Agent mengecek tanpa membuka nilai:

```bash
for k in DATABASE_URL; do
  v=$(grep "^$k=" .env | cut -d= -f2-); [ -n "$v" ] && echo "$k terisi" || echo "$k kosong"; done
```

---

## Tahap 4: Database MySQL (pemilik)

```bash
scripts/local.sh db
```

Meminta **password root MySQL** (diketik di terminal, tidak tersimpan), membuat database `btc_ai_bot` (utf8mb4) dan user `btc_user` sesuai `DATABASE_URL`, lalu menjalankan migrasi. Aman diulang: bila user sudah ada, passwordnya disamakan dengan `.env`.

Agent memverifikasi:

```bash
.venv/bin/python -c "from sqlalchemy import create_engine, inspect; from bot.config import get_env; print(sorted(inspect(create_engine(get_env().database_url)).get_table_names()))"
```

Harus berisi antara lain `accounts`, `trades`, `ai_decisions`, `users`, `settings`.

---

## Tahap 5: Akun Login Dashboard (pemilik)

```bash
.venv/bin/python -m bot.cli set-password --username admin
```

Password diketik di terminal (tidak tampil). Ulangi perintah yang sama untuk mengganti password. Agent memverifikasi:

```bash
.venv/bin/python -c "from sqlalchemy import create_engine, text; from bot.config import get_env; e=create_engine(get_env().database_url); print([r[0] for r in e.connect().execute(text('select username from users'))])"
```

---

## Tahap 6: Menjalankan

### A. Manual di terminal

```bash
caffeinate -is .venv/bin/python -m bot
```

Log tampil di terminal; **Ctrl+C** untuk berhenti. Tab terminal harus tetap terbuka; bot tidak restart sendiri bila crash. Setelah mengubah `.env`: Ctrl+C lalu jalankan lagi. Bila sudah memakai aplikasi Caffeine, cukup `.venv/bin/python -m bot`.

Untuk agent: jalankan di tab terminal pemilik (bukan perintah yang ditunggu sampai selesai), lalu verifikasi dengan Tahap 7.

### B. Layanan launchd (otomatis)

```bash
scripts/local.sh install
```

Menulis `~/Library/LaunchAgents/com.btc-ai-bot.plist` dan langsung menjalankan bot:

- **auto-start** setiap kali pemilik login ke macOS;
- **auto-restart** 10 detik setelah crash (`KeepAlive`);
- dibungkus `caffeinate -i -s` sehingga Mac tidak tidur selama bot jalan (lihat Tahap 9);
- log ke `data/logs/bot.log`.

Pastikan port 8001 kosong dulu (tidak ada bot manual yang jalan). Melepas layanan: `scripts/local.sh uninstall`.

---

## Tahap 7: Verifikasi

```bash
sleep 8
curl -s http://127.0.0.1:8001/api/health; echo
scripts/local.sh status          # khusus cara B
tail -n 50 data/logs/bot.log     # khusus cara B; cara A: lihat terminal bot
```

Sehat bila `"status":"ok"`, `"db":true`, `"feed_connected":true`, `"loops_ok":true` (`degraded` di detik-detik awal wajar). Pemilik membuka `http://127.0.0.1:8001`, login, dan memastikan header **Feed live**, kartu **Status sistem** terisi, dan di **Setting** tombol **Tes** pada koneksi AI dan **Tes kirim Telegram** berhasil.

Peringatan yang normal di log bila belum diisi: `belum ada koneksi LLM aktif`.

---

## Tahap 8: Perintah Sehari-hari (cara B)

| Perintah | Fungsi |
|---|---|
| `scripts/local.sh status` | status layanan + health |
| `scripts/local.sh logs` | ikuti log (Ctrl+C untuk keluar) |
| `scripts/local.sh restart` | restart (mis. setelah mengubah `.env`) |
| `scripts/local.sh stop` | hentikan sampai login berikutnya / `start` |
| `scripts/local.sh start` | jalankan lagi |
| `scripts/local.sh rotate` | potong log bila > 50 MB (simpan 1 cadangan `bot.log.1`) |
| `scripts/local.sh uninstall` | hapus layanan sepenuhnya |

Setting bot (risk, rem harian, model LLM, biaya simulasi, Telegram) diubah dari halaman **Setting** dan berlaku tanpa restart. Alamat MEXC dan MMR cadangan juga di sana, tetapi butuh restart. Perubahan `.env` butuh restart.

---

## Tahap 9: Supaya Jalan Terus (Sleep, Layar Mati, Terkunci)

Cara A dengan `caffeinate -is` dan cara B sama-sama mencegah Mac tidur selama bot hidup, jadi aplikasi **Caffeine** tidak wajib; memakainya bersamaan juga tidak masalah.

| Kondisi | Bot tetap jalan? |
|---|---|
| Layar mati (display sleep) | **Ya** |
| Layar terkunci / screensaver | **Ya** |
| Idle lama, pakai charger | **Ya** (`-i` dan `-s`) |
| Idle lama, pakai baterai | **Ya** (`-i`); baterai akan terkuras |
| **Lid ditutup** | **Tidak**, Mac tetap tidur, kecuali *clamshell mode* (charger + monitor eksternal + keyboard/mouse) |
| Tab terminal ditutup (cara A) | **Tidak** |
| Logout user macOS / Mac dimatikan | **Tidak**; cara B jalan lagi otomatis setelah login, cara A harus dijalankan ulang |

Tambahan yang disarankan: **System Settings → Battery → Options →** aktifkan *Prevent automatic sleeping on power adapter when the display is off*.

Bila Mac sempat tidur atau bot mati, saat bot hidup lagi ia memulihkan diri: candle 1 menit yang terlewat diputar ulang untuk SL/TP/likuidasi (urutan pesimistis bila SL dan TP tersentuh di candle yang sama). Keputusan AI selama jeda tidak bisa dikejar. Untuk operasi 24/7 sungguhan gunakan VPS.

---

## Tahap 10: Update dari Git

```bash
git pull
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python scripts/db.py apply   # file baru di database/update/
```

Lalu restart bot: cara A Ctrl+C dan jalankan lagi; cara B `scripts/local.sh restart`. Migrasi database jalan otomatis saat bot start.

---

## Tahap 11: Backup (opsional)

```bash
.venv/bin/python scripts/db.py backup --full-only --out data/backups
```

Hasilnya `data/backups/<waktu>_full.sql.gz` (hanya bisa dibaca pemilik, tidak masuk git). Isinya rahasia: token Telegram, hash password, dan API key terenkripsi. `data/llm.key` tidak ikut; salin terpisah bila perlu.

### Mengembalikan backup

Restore **mengganti seluruh isi database** app ini dengan isi file. Saldo paper, trade, dan posisi terbuka kembali ke keadaan saat backup dibuat. Matikan aplikasi dulu, lalu lihat rencananya (belum mengubah apa pun):

```bash
.venv/bin/python scripts/db.py restore data/backups/<file>_full.sql.gz
```

Bila nama database dan filenya benar, jalankan dengan `--yes`:

```bash
.venv/bin/python scripts/db.py restore data/backups/<file>_full.sql.gz --yes
```

Database diambil dari `.env`. Isi sekarang disimpan dulu di `data/backups/<waktu>_sebelum_restore_full.sql.gz`, dan backup dari versi lama langsung dimigrasikan. Perintah ini berhenti tanpa mengubah apa pun bila aplikasi masih jalan, file bukan backup app ini, atau database berisi tabel app lain. Setelahnya login ulang.

Jangan mengimpor file langsung dengan `mysql` ke database yang sudah dipakai: tabel yang lebih baru dari backup tertinggal, dan aplikasi gagal start.

---

## Troubleshooting

| Gejala | Penyebab / solusi |
|---|---|
| Header **Feed putus**, log `TLS handshake` / `SSL` ke `contract.mexc.com` | ISP memblokir: pakai mirror `.fm` di Setting → Telegram, MEXC & Binance, lalu restart |
| `scripts/local.sh venv`: "Butuh Python 3.11+" | pasang Python dari python.org / `brew install python@3.12` |
| `status` menunjukkan `last exit code` ≠ 0 dan bot terus restart (cara B) | `tail -n 100 data/logs/bot.log`; biasanya MySQL mati atau `DATABASE_URL` salah |
| `Can't connect to MySQL server on '127.0.0.1'` | start MySQL (Tahap 0), lalu restart bot |
| `Access denied for user 'btc_user'` | jalankan lagi `scripts/local.sh db` |
| `address already in use` port 8001 | ada bot lain jalan (manual atau layanan); hentikan salah satunya |
| Tidak bisa login, "belum ada user login" di log | Tahap 5 |
| AI tidak pernah memutuskan | cek **Setting → Kelola koneksi AI**: harus ada yang bertanda Dipakai, lalu klik **Tes** |
| Bot berhenti saat lid ditutup | normal di macOS; lihat Tahap 9 |
