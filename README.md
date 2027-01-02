# BTC AI Bot

Bot **paper trading** BTC_USDT intraday (MEXC Futures, data publik). Dua peran AI (via NanoGPT) memutuskan entry, SL/TP, dan memantau posisi; aturan risiko keras di kode tidak bisa dilewati AI. Hasilnya dibandingkan dengan strategi pembanding tanpa AI (T1 Baseline). Web app 4 halaman berlogin: Dashboard, Audit, Performa, Setting.

**Paper saja.** Tidak ada order sungguhan dan tidak ada API key MEXC di mana pun.

## Komponen

- **AI:** Entry Agent (mencari entry, SL/TP, re-entry), Position Manager (TAHAN, TUTUP SEKARANG, TUTUP 50%, PERKETAT SL, LEPAS TP, balik arah).
- **Kode:** Market Feed, Market Context, Trigger Watcher, Risk Guard, Position Sizer, Daily Brake, Trailing Stop, Paper Broker, T1 Baseline, Performance Tracker, Notifier.

Desain lengkap: `docs/superpowers/specs/2026-12-14-btc-ai-bot-design.md`.
Ringkasan strategi, aturan, dan fitur yang berlaku sekarang: [`docs/ringkasan-bot.md`](docs/ringkasan-bot.md).
Riwayat update dan perbaikan: [`docs/CHANGELOG.md`](docs/CHANGELOG.md).

## Persiapan lokal

Butuh Python 3.11+ dan MySQL.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cp .env.example .env     # lalu isi
```

1. **MySQL:** buat database dan user, isi `DATABASE_URL` di `.env`:
   ```sql
   CREATE DATABASE btc_ai_bot CHARACTER SET utf8mb4;
   CREATE USER 'btc_user'@'127.0.0.1' IDENTIFIED BY 'password_anda';
   GRANT ALL PRIVILEGES ON btc_ai_bot.* TO 'btc_user'@'127.0.0.1';
   ```
2. **`.env`:** hanya database dan alamat aplikasi; jangan di-commit. Koneksi AI (URL, model, API key; tanpa itu feed, chart, dan T1 Baseline tetap jalan, AI tidak), Telegram, alamat MEXC dan Binance, biaya simulasi, buffer likuidasi, dan MMR cadangan diisi di halaman **Setting**.
3. **Jika `contract.mexc.com` diblokir ISP** (TLS handshake gagal, umum di Indonesia), isi mirror di Setting → Telegram, MEXC & Binance, lalu restart bot: REST `https://contract.mexc.fm`, WebSocket `wss://contract.mexc.fm/edge`.
   Di VPS Singapura/Tokyo/HK, default `.com` seharusnya bekerja. Sertifikat TLS WebSocket memakai `certifi`, jadi macOS tidak butuh langkah tambahan.
   **Binance:** delta (CVD) untuk AI Perencana diambil dari `https://data-api.binance.vision`. Bila alamat itu diblokir, ganti di Setting → Telegram, MEXC & Binance → Alamat Binance (langsung berlaku). Dari internet rumah di Indonesia, `api.binance.com` juga diblokir (dicek 1 Jan 2027). Selama tidak tersambung, delta kosong dan bot tetap jalan.
4. **Akun login:**
   ```bash
   .venv/bin/python -m bot.cli set-password --username admin
   ```
5. **Data Binance (hanya untuk tes paritas T1):** salin sekali cache Binance project lama ke `data/binance/` (tidak masuk git, ±25 MB).

## Menjalankan

```bash
.venv/bin/python -m bot
```

Buka `http://127.0.0.1:8001`, login. Migrasi database jalan otomatis. Cek kesehatan: `curl http://127.0.0.1:8001/api/health`. Satu proses, satu worker, bind `127.0.0.1` (host/port lewat `APP_HOST` / `APP_PORT`).

`COOKIE_SECURE=true` hanya untuk akses lewat HTTPS (VPS); di lokal HTTP biarkan `false`.

## Database dan VPS

Backup, file perubahan database, dan cara menjalankannya: [`database/README.md`](database/README.md). Prompt siap pakai untuk Claude CLI di VPS (deploy pertama dan update rutin): [`docs/prompt-agent-vps.md`](docs/prompt-agent-vps.md).

## Tes

```bash
.venv/bin/python scripts/test.py   # semua test, beberapa file sekaligus (sekitar 1 menit)
.venv/bin/pytest -q                # semua test berurutan (sekitar 5 menit)
```

Uji paritas T1 butuh `data/binance/`; tanpa data itu tes memberi pesan jelas.

## Efisiensi token LLM

Prinsip hemat token tanpa mengubah informasi untuk AI (format ringkas, urutan prompt untuk cache), kondisi NanoGPT sekarang, dan catatan prompt caching kalau nanti pindah ke Claude API: [`docs/efisiensi-llm.md`](docs/efisiensi-llm.md).

## Replay historis

Menjalankan Entry Agent + Position Manager dengan mesin bot asli di data candle Binance (`data/binance/`) untuk 4 jendela tetap 14 hari (naik, turun, sideways, volatil), lalu membuat laporan HTML AI vs T1. Biaya simulasi, buffer likuidasi, dan MMR cadangan dibaca dari Setting di database bot (MySQL harus jalan); database live tidak ditulisi, Telegram dan web tidak disentuh. LLM yang dipakai sama dengan bot: koneksi yang aktif di Setting, atau pilih dengan `--connection "<nama>"` (modelnya bisa diganti dengan `--model`). Dari worktree lain, tautkan dulu kunci enkripsinya: `ln -s <folder bot>/data/llm.key data/llm.key`.

```bash
.venv/bin/python -m bot.replay windows
.venv/bin/python -m bot.replay run --windows turun-1 --label coba --max-calls 30
.venv/bin/python -m bot.replay compare data/replay/<run_a> data/replay/<run_b>
.venv/bin/python -m bot.replay report data/replay/<run_id>
```

- Biaya: ±386 panggilan LLM dan ±3 juta token input per jendela. `run` menampilkan perkiraan dan minta konfirmasi; `--max-calls` membatasi total panggilan satu run.
- Hasil di `data/replay/<run_id>/`: satu SQLite per jendela, `meta.json`, `report.html`.
- Tanggal dan harga disamarkan (tahun 2031–2033, harga ×0.85–1.15) supaya AI tidak mengenali kejadian; laporan menampilkan nilai asli. `--no-mask` mematikannya, `--seed` membuat penyamaran bisa diulang.
- Keputusan LLM tidak selalu sama untuk prompt yang sama (16–21% berbeda), jadi bandingkan beberapa run sebelum menyimpulkan.
- Pause/lanjut: setiap jawaban LLM disimpan di `llm_cache.jsonl`. Run yang terputus (Ctrl-C, proses dimatikan, LLM gagal setelah ±14 menit retry) dilanjutkan dengan `run --resume data/replay/<run_id> --yes` di commit yang sama: jendela yang selesai dilewati, jendela yang terputus diulang memakai jawaban tersimpan lalu lanjut ke LLM. Laptop tidur tidak perlu resume: panggilan yang putus diulang otomatis.

Desain: [spec](docs/superpowers/specs/2026-12-17-replay-historis-design.md).

## Arti R

R = PnL bersih (sudah dikurangi fee dan funding) dibagi `risk_usdt` awal trade. Trade yang kena SL penuh kira-kira -1R; TP 2R berarti untung dua kali risiko awal. Semua statistik memakai R agar adil antar-akun walau ukuran equity berbeda.

## Kriteria evaluasi

Bot dinilai dari pertanyaan: apakah AI lebih baik daripada T1 Baseline, dan apakah manajemen posisi AI lebih baik daripada menahan posisi sampai SL/TP awal? Performance Tracker menghitung R aktual vs R jika ditahan untuk setiap trade yang dimanipulasi Position Manager. Pembanding T1 (backtest lama): PF 1.24, winrate 32%, sekitar 4.6 trade/bulan, avgR +0.165. Beri waktu cukup (minggu-bulan) dan jumlah trade memadai sebelum menyimpulkan; hasil paper tetap bukan jaminan hasil nyata.

## Jalan terus di Mac (lokal)

Lihat [`docs/deploy-local.md`](docs/deploy-local.md): `scripts/local.sh` menyiapkan `.env`, database MySQL, dan layanan launchd (auto-start, auto-restart, `caffeinate`).

## Deploy ke VPS

Lihat [`docs/deploy-vps.md`](docs/deploy-vps.md) (VPS baru) atau [`docs/deploy-vps-existing.md`](docs/deploy-vps-existing.md) (VPS yang sudah menjalankan aplikasi lain, bot di `btc-ai-bot.<IP>.sslip.io`). Port bot sama di Mac dan VPS: **8001** (BTC Trade and Investment: 8002). File contoh ada di `deploy/` (`btc-ai-bot.service`, `Caddyfile.example`).
