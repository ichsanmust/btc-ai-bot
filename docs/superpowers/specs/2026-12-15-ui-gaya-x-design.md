# Tampilan baru gaya X (hitam pekat) — desain

Status: Selesai, dikerjakan 2026-12-15, commit `7c17360..edf26db`

Mengganti §6.11 "Tampilan" di [spec utama](2026-12-14-btc-ai-bot-design.md). Bagian lain spec utama tidak berubah.

## 1. Maksud

Pemilik ingin web BTC AI Bot terasa **modern, simple, dan elegan**, dan tidak "AI slop". Yang dimaksud AI slop: neon, glow, dan gradasi berlebihan. Acuannya aplikasi **X (Twitter)**. Dari 3 mockup (`.superpowers/brainstorm/25901-*/content/visual-style-v2.html`), pemilik memilih **B: gaya X hitam pekat**.

Pemilik memantau bot dari **laptop, tablet Lenovo Legion Tab Gen 3, dan iPhone 15 Pro**. Karena itu ketiga ukuran layar harus nyaman dipakai, bukan cuma "tidak rusak".

## 2. Sasaran, bukan sasaran, anti-sasaran

**Sasaran**
- Keempat halaman (Dashboard, Audit, Performa, Setting) dan Login memakai gaya baru.
- Nyaman dipakai di 393px (iPhone 15 Pro), sekitar 800px (tablet tegak), sekitar 1280px (tablet mendatar atau laptop), dan 1600px (laptop lebar).
- Semua warna diatur dari satu tempat. Ganti palet nanti cukup di satu file CSS dan satu objek JS.

**Bukan sasaran**
- Fitur, data, endpoint API, WebSocket, atau logika bot tidak diubah.
- Tidak ada mode terang dan tidak ada pilihan tema.
- Tidak menyalin X persis: tidak ada logo X, font Chirp, ikon X, atau susunan timeline X.

**Anti-sasaran** (gagal walaupun "jalan")
- Ada neon, glow, gradien, glassmorphism, bayangan tebal, badge warna-warni, atau emoji sebagai ikon.
- Live update (harga, posisi, aktivitas, status) atau chart jadi rusak atau melambat.
- Di HP perlu geser ke samping untuk membaca tabel, atau tombol terlalu kecil untuk disentuh.
- Angka (harga, R, PnL) jadi lebih sulit dibaca daripada sekarang.

## 3. Batasan

- HTML/CSS/JS polos tanpa build step dan tanpa framework, seperti sekarang.
- Tidak ada font atau aset dari CDN. Font memakai font sistem.
- Lightweight Charts tetap dipakai dari `bot/web/static/vendor/`.
- `tests/test_web.py` mengecek bahwa file statis dan halaman tersaji. Nama file tetap sama.
- Teks UI tetap Bahasa Indonesia, waktu tetap WIB.

## 4. Pendekatan

| | Cara | Untung | Rugi |
|---|---|---|---|
| **1 (dipilih)** | Ganti tampilan di file yang ada: tulis ulang `app.css`, ubah HTML/JS seperlunya untuk bentuk tampilan | Perubahan kecil, logika data tidak disentuh, risiko rendah | Elemen mirip masih ditulis di beberapa file |
| 2 | Bikin komponen JS bersama dulu, lalu keempat halaman memakainya | Lebih seragam, lebih gampang diubah nanti | JS 4 halaman berubah banyak, risiko merusak live update lebih besar |
| — | Pindah ke React atau Tailwind | — | Butuh build step, bertentangan dengan batasan, tidak membuat tampilan lebih bagus. Tidak ditawarkan |

Pemilik memilih **cara 1** karena tujuannya mengganti tampilan, bukan merombak kode.

## 5. Gaya (keputusan pemilik: mockup B)

### 5.1 Warna

| Token | Nilai | Dipakai untuk |
|---|---|---|
| `--bg` | `#000000` | latar halaman dan panel |
| `--surface` | `#16181c` | hover baris, baris terpilih, isian form, menu |
| `--line` | `#2f3336` | garis pemisah |
| `--text` | `#e7e9ea` | teks utama |
| `--muted` | `#71767b` | teks redup, label |
| `--up` | `#00ba7c` | naik, LONG, PnL/R positif |
| `--down` | `#f4212e` | turun, SHORT, PnL/R negatif, error |
| `--accent` | `#1d9bf0` | hanya tab aktif, fokus, tombol utama |

Aturannya tetap seperti spec lama: warna hanya untuk naik/turun, LONG/SHORT, dan PnL/R. Biru hanya untuk tab aktif, fokus, dan tombol utama. `--surface` adalah usulan saya. Nilai lain diambil dari mockup B.

### 5.2 Bentuk

- **Tanpa kotak berbingkai.** Bagian dipisah garis tipis 1px `--line`, seperti di X. Di laptop, kolom kanan dipisah garis vertikal dari kolom utama.
- **Judul bagian:** 15px tebal (800), seperti "Posisi AI" di mockup.
- **Angka utama besar:** harga BTC di Dashboard sekitar 26–28px tebal, dengan perubahan % kecil berwarna di sebelahnya. Angka ringkasan di Performa juga dibuat menonjol.
- **Pil:** pilihan timeframe, tombol, dan pilihan tampilan Audit berbentuk pil (`border-radius: 999px`). Pil aktif: latar `--text`, teks `--bg`, tebal.
- **Tab aktif:** teks tebal dengan garis biru 4px yang ujungnya membulat di bawahnya.
- **Huruf:** dasar 15px (sekarang 13px), label kecil 13px. Font `system-ui, -apple-system, "Segoe UI", Roboto, sans-serif` dengan `tabular-nums` untuk semua angka.
- **Jarak:** padding bagian sekitar 12–16px, lebih lega dari sekarang.
- **Feed aktivitas:** gaya X, yaitu nama komponen tebal + "· jam" redup di baris pertama, isi di baris kedua.
- **Chart:** warna mengikuti palet baru. Latar `#000`, grid sangat tipis atau tanpa grid vertikal. Pilihan ini diserahkan ke builder, dengan syarat harga tetap mudah dibaca.

### 5.3 Ukuran layar

| Lebar | Perangkat | Susunan |
|---|---|---|
| ≥ 1200px | laptop, tablet mendatar | seperti sekarang: kolom utama + kolom kanan (Dashboard, Setting), dua kolom (Audit) |
| 768–1199px | tablet tegak | satu kolom, chart di atas. Bagian kecil (Posisi AI, T1, Daily Brake) boleh dua per baris |
| < 768px | iPhone | satu kolom. Menu pindah ke **bar bawah** tetap dengan 4 tab. Header atas tipis: nama bot, harga, titik status |

Urutan Dashboard di HP (keputusan pemilik: posisi dulu): harga besar → Posisi AI → Daily Brake → chart → Aktivitas terbaru → T1 Baseline → Status sistem → Ringkas periode ini. Di tablet tegak urutannya sama, dengan bagian kecil boleh dua per baris.

Di HP:
- **Tabel jadi blok bertumpuk.** Tiap trade atau keputusan jadi blok 2–3 baris, misalnya "Waktu · Akun" di atas dan "Arah · Jenis · Keluar · R" di bawah. Tidak ada geser ke samping.
- Chart Dashboard sekitar 300px tingginya, dengan pil timeframe yang bisa digeser kalau tidak muat.
- Detail trade di Audit tampil di bawah daftar setelah baris diketuk, dan halaman otomatis menggulir ke detail itu.
- Target sentuh minimal 44px, dan konten tidak tertutup bar bawah maupun home indicator iPhone (`env(safe-area-inset-bottom)`).
- Status bot dan feed tampil sebagai titik kecil berwarna netral, bukan badge.

### 5.4 Detail yang diputuskan saat review (usulan saya, boleh dikoreksi)

- **Garis dan penanda chart:** pemetaan warna sekarang dipertahankan dengan palet baru. Entry `--text` garis penuh, SL `--down` putus-putus, TP `--up` putus-putus, entry Entry Agent ▲/▼ hijau/merah, aksi Position Manager ■ `--text`, exit ● `--muted`. Ini termasuk aturan "warna = naik/turun": SL = sisi rugi, TP = sisi untung.
- **Status:** titik netral seperti sekarang (penuh = oke, kosong = tidak oke). Satu-satunya merah: pesan error dan status berhenti yang sudah merah sekarang (misalnya Daily Brake aktif atau feed putus di aktivitas). Tidak ada warna baru untuk status.
- **Harga di header HP:** semua halaman sudah membuka WebSocket dan menampilkan harga di nav (`connectWs` di keempat halaman), jadi header HP menampilkan harga di semua halaman. Di Dashboard versi HP, harga besar di isi halaman tetap ada; harga di header disembunyikan supaya tidak dobel.
- **Tabel keputusan tanpa trade (Audit) di HP:** baris 1 "Waktu · Peran · Status", baris 2 "Pemicu → Aksi", baris 3 Alasan (dipotong 2 baris, ketuk untuk jawaban mentah seperti sekarang), token di kanan baris 1 dalam teks redup.
- **Performa:** statistik dan "manajemen vs tahan" yang berbentuk tabel ikut aturan blok di HP.
- **Halaman lain:** mockup hanya menunjukkan Dashboard. Audit, Performa, Setting, dan Login mengikuti aturan §5.1–5.3 tanpa mockup terpisah; screenshot tiap halaman ditunjukkan ke pemilik di tahap verifikasi.
- **Test:** `tests/test_web.py` hanya mengecek file tersaji dan tipe kontennya, jadi nama kelas bebas diubah.

## 6. Teknis (keputusan pemilik: cara 1)

- `bot/web/static/app.css` ditulis ulang: token §5.1, komponen §5.2, dan aturan ukuran layar §5.3.
- Warna di JS (`chart.js`, `dashboard.js`, `audit.js`, `performance.js`) diambil dari satu objek bersama, misalnya `PALETTE` di `shell.js` atau dibaca dari variabel CSS, supaya tidak ada lagi nilai hex yang tersebar.
- `shell.js`: nav dibuat ulang (header atas, plus bar bawah untuk HP).
- HTML/JS per halaman hanya diubah untuk bentuk tampilan: kelas, urutan elemen, dan header harga besar di Dashboard. Fungsi pengambilan data, WebSocket, dan penanganan event tetap sama.
- Spec utama §6.11 diberi catatan bahwa bagian itu sudah diganti oleh dokumen ini.

## 7. Diserahkan ke builder

- Kelas CSS dan cara mengubah tabel jadi blok di HP: CSS saja (`display: grid` per `td` dengan `data-label`), atau markup kedua dari JS.
- Detail grid chart, ukuran persis padding dan jarak, dan bentuk titik status.
- Breakpoint persis boleh digeser ±50px kalau hasil di 4 lebar uji lebih bagus.
- Susunan detail kecil yang tidak disebut di atas, selama mengikuti §5.

## 8. Verifikasi

- `.venv/bin/pytest` lulus.
- Setiap halaman dibuka dengan data demo (`scripts/seed_demo.py`) di lebar 393, 800, 1280, dan 1600px. Screenshot tiap lebar ditunjukkan ke pemilik.
- Di tiap lebar: tidak ada geser ke samping, live update harga dan aktivitas tetap jalan, chart tampil, dan login, simpan setting, serta logout tetap berfungsi.
- Kontras teks redup `#71767b` di atas `#000` sekitar 4.6:1, lolos WCAG AA untuk teks biasa.
