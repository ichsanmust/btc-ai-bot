# Spot Tracker (investasi BTC di Indodax) — desain

Status: Disetujui

## 1. Maksud

Pemilik investasi BTC spot di Indodax dengan pola DCA. Indodax tidak menampilkan harga rata-rata beli (avg buy), jadi pemilik mencatat transaksinya sendiri di CSV (16 transaksi, 15 Nov–15 Des 2026, di `data/indodax-spot/spot_transactions_all_20261215_1427.csv`, tidak ikut git).

Pemilik ingin satu menu **Spot** di web bot yang dipakai saat harga bergerak dan ia menimbang DCA lagi atau jual sebagian. Menu ini harus menunjukkan posisinya (avg, PnL), riwayat beli/jual di chart, dan simulasi "kalau saya beli di harga X, avg saya jadi berapa".

Ini **pencatatan investasi**, bukan mode trading. Bot tidak membaca, mengubah, atau mengeksekusi apa pun di sini. Tidak ada koneksi ke akun Indodax (tanpa API key).

Analisa data awal (metode rata-rata tertimbang, fee termasuk): hold 0,0265264384 BTC, avg Rp 973.638.552, realized −Rp 1.247.340, harga balik modal Rp 1.020.661.070. Penjualan 10 Des (#13) dicatat pemilik sebagai "TP sebagian", padahal dijual di bawah avg (rugi ±Rp 1,18 jt). Hal seperti ini yang harus langsung terlihat.

## 2. Sasaran, bukan sasaran, anti-sasaran

**Sasaran**
1. Tabel transaksi (beli/jual) yang tersimpan di database, dengan form tambah, edit, hapus.
2. Chart harga BTC dengan penanda bulatan di setiap beli (hijau) dan jual (merah). Hover atau klik/ketuk penanda → popup info transaksi.
3. Ringkasan: BTC dipegang, avg buy, modal tertanam, harga balik modal, floating PnL, realized PnL, total fee.
4. Simulasi averaging down: isi harga (default harga sekarang) dan nominal/qty → avg baru, tampil sebagai garis di chart.
5. Tampilan IDR dan USD: chart BTC/IDR atau BTC/USDT, dan avg dalam USD.
6. Import CSV (format file pemilik) dan Export CSV (format sama) untuk backup manual.

**Bukan sasaran**
- Koneksi ke akun Indodax, sinkron otomatis, atau eksekusi order.
- Koin selain BTC (kolom aset tetap disimpan agar bisa ditambah nanti).
- Pajak, laporan tahunan, atau metode FIFO/LIFO.
- Mengubah logika trading, Risk Guard, Paper Broker, atau data paper trading.

**Anti-sasaran** (gagal walaupun "jalan")
- Angka avg atau PnL yang salah atau berbeda dengan hitungan manual dari CSV. Ini uang asli.
- Import yang menggandakan transaksi bila file yang sama diimport dua kali.
- Data spot hilang karena operasi lain di bot (reset, migrasi).
- Avg USD yang dihitung dengan kurs hari ini sehingga menyesatkan.

## 3. Batasan

- Mengikuti web bot yang ada: FastAPI (`bot/web/api.py`), SQLAlchemy + Alembic (`bot/models.py`, `migrations/`), halaman statis + modul JS (`bot/web/static/`), login yang sama (`require_user`, `check_origin` untuk endpoint yang mengubah data), palet dan gaya X hitam pekat (`shell.js` `PALETTE`, `app.css`).
- Chart memakai lightweight-charts yang sudah ada di `static/vendor/` (versi dengan `series.setMarkers`).
- Nyaman di HP 393px, tablet, dan laptop (sama dengan spec UI gaya X). Popup penanda harus bisa diketuk di HP.
- Angka uang disimpan sebagai angka desimal yang tepat (IDR 2 desimal, qty BTC 10 desimal, harga 4 desimal sesuai CSV), bukan float yang membulatkan.
- Tanpa koneksi ke akun Indodax. Hanya data harga publik.

## 4. Pendekatan

Tiga cara dipertimbangkan:

- **A. Halaman baru "Spot" di web bot, tabel baru di database bot yang sama** — dipilih pemilik.
  Satu login, satu deploy, chart dan gaya ikut yang ada, bisa dibuka dari HP lewat VPS. Kekurangannya, data uang asli satu file dengan data paper trading. Risikonya kecil: tidak ada kode yang mereset atau menghapus database, logika trading tidak menyentuh tabel spot, dan Export CSV menjadi backup terpisah.
- **B. Aplikasi terpisah dengan database sendiri.** Data benar-benar terpisah, tapi login, server, deploy, dan komponen chart dibuat dan dirawat dua kali.
- **C. Halaman di web bot, file database terpisah.** Data terpisah dalam satu aplikasi, tapi ada dua koneksi database dan dua backup.

Pemilik memilih **A**.

## 5. Desain

### 5.1 Data

Tabel baru `spot_transactions` (migrasi Alembic baru):

| Kolom | Isi |
|---|---|
| `id` | kunci |
| `executed_at` | waktu transaksi (disimpan UTC, ditampilkan WIB) |
| `symbol` / `base_asset` | `BTCIDR` / `BTC` |
| `side` | `BUY` atau `SELL` |
| `price_idr` | harga per BTC |
| `quantity` | jumlah BTC |
| `total_idr` | harga × qty (nominal sebelum fee) |
| `fee_idr` | fee dalam IDR |
| `net_idr` | BUY: total + fee (uang keluar); SELL: total − fee (uang masuk) |
| `usd_rate` | kurs IDR per USD saat transaksi (lihat 5.3) |
| `exchange` | `INDODAX` |
| `notes` | catatan bebas |
| `created_at` / `updated_at` | audit |

Ini sama dengan kolom CSV pemilik, ditambah `usd_rate`. Data CSV pemilik konsisten dengan rumus di atas (dicek: `net = total ± fee` di semua baris).

### 5.2 Hitungan (satu fungsi Python, sumber angka tunggal)

Transaksi diurutkan menurut `executed_at`, lalu `id`. Metode **rata-rata tertimbang**:

- BUY: `qty += q`, `modal += net_idr`.
- SELL: `avg = modal / qty`; `realized += net_idr − avg × q`; `modal −= avg × q`; `qty −= q`.
- **Avg buy** = `modal / qty`.
- **Harga balik modal** = (total net beli − total net jual) / qty. Ini harga yang harus dicapai supaya seluruh uang kembali, termasuk rugi yang sudah terealisasi.
- **Floating PnL** = `qty × harga sekarang − modal` (belum dikurangi fee jual; ditulis jelas di UI sebagai "sebelum fee jual"), plus persennya terhadap modal.
- **Realized PnL** = jumlah `realized`. Setiap SELL juga menyimpan PnL-nya sendiri untuk tabel dan popup.
- Avg dan qty sesudah setiap transaksi ikut dikembalikan (untuk tabel dan popup).

Fungsi ini harus menghasilkan persis angka analisa di bagian 1 untuk data CSV pemilik (jadi test-nya).

Aturan validasi:
- SELL yang membuat qty negatif ditolak. Begitu juga edit, hapus, atau import yang membuat qty negatif di titik mana pun dalam urutan.
- Harga, qty, fee tidak boleh negatif; harga dan qty harus > 0.

### 5.3 Harga dan kurs USD

- **Harga sekarang dan candle BTC/IDR**: data publik Indodax (OHLC dan ticker), tanpa API key. Pilihan endpoint diserahkan ke builder.
- **Candle BTC/USDT**: sumber yang sudah dipakai bot (MEXC, `bot/market/feed.py`).
- **Kurs per transaksi** (`usd_rate`) = harga BTC/IDR transaksi ÷ harga BTC/USDT pada saat itu (candle MEXC terkecil yang tersedia untuk waktu itu). Diisi otomatis saat simpan dan saat import. Bisa diubah manual di form. Bila harga USDT tidak bisa diambil, simpan kosong dan tampilkan "—" untuk angka USD transaksi itu, plus tombol "isi kurs".
- **Avg USD** = Σ(nilai USD setiap beli, `net_idr / usd_rate`) memakai metode rata-rata tertimbang yang sama dengan 5.2, dihitung dalam USD. Jadi avg USD mencerminkan harga dolar saat benar-benar membeli, bukan avg IDR dibagi kurs hari ini.
- Floating PnL dalam USD = qty × harga BTC/USDT sekarang − modal USD.

### 5.4 Halaman Spot

Tab baru **Spot** di navigasi (`TABS` di `shell.js`), halaman `/spot`. Urutan dari atas:

```
┌ Ringkasan ─────────────────────────────────────────────────┐
│ Hold 0,02652644 BTC · Avg Rp 973,6 jt ($xx.xxx)            │
│ Floating −Rp x (−x%) · Realized −Rp 1,25 jt · BEP Rp 1.020,7 jt │
│ Modal tertanam Rp 25,83 jt · Total fee Rp 121.362          │
├ Chart  [IDR | USD]  [1h 4h 1d] ────────────────────────────┤
│  candle ··· ● beli   ● jual                                │
│  ─── avg sekarang   ─ ─ avg simulasi   ··· balik modal     │
├ Simulasi ──────────────────────────────────────────────────┤
│ Harga [harga skrg]  Nominal [Rp ____] ⇄ Qty [____ BTC]      │
│ → Avg baru Rp x (turun x%) · Hold baru x BTC · Modal baru x │
├ Transaksi  [+ Beli] [+ Jual] [Import CSV] [Export CSV] ────┤
│ waktu · B/J · harga · qty · total · fee · net · avg sesudah │
│ · PnL (untuk jual) · catatan · [edit] [hapus]               │
└────────────────────────────────────────────────────────────┘
```

- **Toggle IDR/USD** mengganti candle (BTC/IDR atau BTC/USDT), garis, ringkasan, dan simulasi ke mata uang itu. Penanda di mode USD memakai harga transaksi ÷ `usd_rate`.
- **Penanda**: bulatan di candle sesuai waktu transaksi, hijau beli, merah jual. Hover (desktop) atau ketuk (HP) → popup: tanggal WIB, Beli/Jual, harga, qty, total, fee, net, avg sesudah, PnL (jual), catatan. Beberapa transaksi di satu candle digabung dalam satu popup.
- **Garis**: avg buy sekarang (garis tegas), harga balik modal (titik-titik), avg simulasi (putus-putus, hanya bila simulasi diisi).
- **Timeframe**: default 1d agar seluruh riwayat terlihat; 1h dan 4h untuk zoom.
- **Harga sekarang** diperbarui berkala (polling, mis. tiap 30–60 detik); tidak perlu WebSocket.

### 5.5 Form transaksi dan simulasi

- Field: Beli/Jual, waktu (default sekarang, WIB), harga (default harga sekarang), **nominal IDR** dan **qty BTC**, fee, catatan.
- **Nominal ⇄ qty saling menghitung**: isi nominal → qty = nominal ÷ harga; isi qty → nominal = qty × harga. Mengubah harga menghitung ulang field yang tidak terakhir diketik. Qty dibulatkan ke 10 desimal, nominal ke rupiah.
- **Fee** terisi otomatis dari tarif default (beli 0,21%, jual 0,32%, sesuai data pemilik) dan bisa diubah. Tarif default disimpan di setting (bisa diganti dari halaman Setting atau konstanta, diserahkan ke builder).
- Net dan ringkasan "avg sesudah transaksi ini" ditampilkan langsung sebelum simpan.
- Form yang sama untuk edit. Hapus minta konfirmasi.
- **Simulasi** memakai logika nominal ⇄ qty yang sama, tanpa menyimpan apa pun. Fee simulasi memakai tarif default beli.

### 5.6 Import dan Export CSV

- **Export**: unduh semua transaksi dengan kolom persis format CSV pemilik (`id,executed_at_wib,symbol,base_asset,side,price_idr,quantity,total_idr,fee_idr,net_idr,exchange,notes`), ditambah `usd_rate` di akhir. Nama file `spot_transactions_all_YYYYMMDD_HHMM.csv`. UTF-8 dengan BOM agar terbuka rapi di Excel/Numbers.
- **Import**: unggah CSV format yang sama (`usd_rate` opsional). Sebelum disimpan, tampilkan pratinjau: jumlah baris baru, baris yang dilewati karena sudah ada, dan baris yang error dengan alasannya. Pemilik konfirmasi, baru disimpan dalam satu transaksi database (semua atau tidak sama sekali).
- **Anti-duplikat**: baris dianggap sudah ada bila waktu, side, harga, dan qty sama dengan transaksi yang tersimpan. Kolom `id` di CSV tidak dipakai sebagai kunci.
- Import yang membuat qty negatif di titik mana pun ditolak seluruhnya.

### 5.7 API

Endpoint di bawah `/api/spot/...`, semua butuh login; yang mengubah data juga `check_origin`:
- daftar transaksi + ringkasan (hasil fungsi 5.2) dalam IDR dan USD
- tambah, ubah, hapus transaksi
- candle (IDR atau USD, per timeframe) dan harga sekarang
- import (pratinjau dan konfirmasi), export

Bentuk detail endpoint diserahkan ke builder.

## 6. Keputusan tambahan (keputusan Claude dari review builder, boleh dikoreksi)

1. **Sumber BTC/USDT**: pakai feed MEXC futures yang sudah ada (`bot/market/feed.py`), tanpa client spot baru. Selisih harga perpetual dan spot biasanya di bawah 0,1%, cukup untuk kurs. Ditulis di UI: "USD = BTC/USDT (MEXC)".
2. **Lookup kurs**: coba candle 1m, lalu 1h, lalu 1d di waktu transaksi. Kalau semuanya gagal, `usd_rate` kosong. Selama ada **beli yang kursnya kosong**, avg USD dan PnL USD tampil "—" dengan peringatan "N transaksi belum punya kurs". Tidak ada angka USD setengah jadi.
3. **Presisi**: database SQLite, dan `Numeric` di SQLite diam-diam menjadi float. Karena itu angka uang disimpan sebagai TEXT desimal (atau integer berskala, pilihan builder) dan dihitung dengan `Decimal`. Tidak ada pembulatan di tengah hitungan; pembulatan hanya saat tampil (rupiah bulat) dan saat export. Target test (−64.927, −1.182.413, dst.) adalah hasil tanpa pembulatan antara, dibulatkan di akhir.
4. **Zona waktu**: kolom CSV `executed_at_wib` selalu dianggap WIB (UTC+7). Penanda ditempatkan di candle yang memuat waktu transaksi, mengikuti batas candle dari sumber datanya. Tidak perlu menyamakan batas hari ke WIB.
5. **Timeframe**: kalau Indodax tidak menyediakan 4h, builder boleh membentuknya dari candle 1h. Kalau riwayat 1h terlalu pendek, 1h hanya menampilkan yang tersedia. 1d wajib menjangkau seluruh riwayat transaksi.
6. **Duplikat di import**: perbandingannya per jumlah. Kalau file berisi k baris identik (waktu, side, harga, qty) dan database sudah punya j baris seperti itu, yang diimport adalah k − j baris. Jadi pecahan order yang kebetulan identik tidak hilang, dan import ulang tetap tidak menggandakan.
7. **Perlindungan data**: plan menyertakan test bahwa migrasi baru tidak menghapus isi `spot_transactions` (upgrade → downgrade satu langkah tidak menyentuh tabel ini kecuali migrasinya sendiri). Backup tetap lewat Export CSV manual.

## 7. Yang diserahkan ke builder

- Endpoint Indodax publik yang dipakai untuk OHLC dan ticker, serta cache-nya.
- Bentuk JSON endpoint, nama file JS/HTML, susunan komponen.
- Cara menyimpan tarif fee default.
- Detail tampilan popup dan responsif, selama mengikuti gaya X yang ada.

## 8. Verifikasi

- Test fungsi hitungan dengan data CSV pemilik: hasilnya harus sama dengan angka di bagian 1 (qty, avg, realized, harga balik modal), termasuk PnL tiap SELL (−Rp 64.927 dan −Rp 1.182.413).
- Test validasi: jual melebihi hold, edit/hapus yang membuat qty negatif, import duplikat, import dengan baris error.
- Test import → export → import ulang menghasilkan data yang sama tanpa duplikat.
- Cek di browser: penanda dan popup (desktop dan HP), toggle IDR/USD, garis simulasi, form nominal ⇄ qty.
