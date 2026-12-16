# Polish UI hasil Gemini — rencana pengerjaan

Status: Selesai, dikerjakan 2026-12-16, commit `0590d34..89aa39a`

**Goal:** Memperbaiki 9 temuan review UI atas commit Gemini `7850084..6047030` tanpa mengubah karakter tampilan (gaya X hitam pekat) dan tanpa mengubah logika trading.

**Tech Stack:** HTML/CSS/JS polos (ES modules, tanpa build), Lightweight Charts lokal, FastAPI, pytest (`.venv/bin/pytest`).

## Global Constraints

- Pakai token yang ada di `:root` `bot/web/static/app.css` (`--accent`, `--up`, `--down`, `--line`, `--line-strong`, `--text-soft`, `--muted`, `--card`, `--surface`, `--radius-sm`, `--fs-*`). Nilai baru ditambahkan sekali sebagai token, lalu dipakai lewat nama.
- Jangan ubah logika trading, Risk Guard, broker, atau sizing. Jangan ubah format data WebSocket yang sudah ada selain yang disebut di task.
- Teks UI dalam Bahasa Indonesia, singkat.
- Breakpoint yang ada: HP `max-width: 767px`, desktop `min-width: 1200px`.
- Implementer tidak commit; controller yang commit per task.

## Task 1 — Perbaikan CSS kecil
Tingkat: gampang · Model: haiku · File: `bot/web/static/app.css` saja

1. **Filter Audit di HP** (`.audit .filters-trades`): di `max-width: 767px` grid jadi `grid-template-columns: minmax(0, 1fr)` (satu kolom), supaya teks "Semua akun/kategori/hasil" tidak terpotong.
2. **Tombol `.info-btn`**: tetap tampil 22px, tapi area sentuh minimal 44×44px di HP. Cara: `position: relative` + `::after` transparan `inset: -11px` di dalam `@media (max-width: 767px)`.
3. **Reduced motion**: tambah satu blok `@media (prefers-reduced-motion: reduce)` di akhir file yang mematikan animasi berulang: `*, *::before, *::after { animation-duration: 0.01ms !important; animation-iteration-count: 1 !important; transition-duration: 0.01ms !important; scroll-behavior: auto !important; }`. Spinner `.spinner` boleh tetap berputar (kecualikan dengan `animation-duration: 700ms !important; animation-iteration-count: infinite !important;` setelahnya).
4. **Tombol timeframe di HP** (`.pills` di dalam `.chart-sec` Dashboard): di `max-width: 767px` beri `overflow-x: auto; scrollbar-width: none;` (+ `::-webkit-scrollbar { display: none }`), `.pill { flex: none }`, dan petunjuk bisa digeser berupa `mask-image: linear-gradient(to right, #000 85%, transparent)` (+ `-webkit-mask-image`). Aturan yang sama juga untuk `.audit .pills`.
5. **Token warna**: tambahkan di `:root` `--manage: #f59e0b;`, `--action: #a855f7;`, `--down-text: #ff7b82;`, `--on-accent: #ffffff;`. Ganti semua `#f59e0b`, `#a855f7`, `#ff7b82`, dan `#ffffff`/`#fff` yang dipakai sebagai warna teks di atas aksen/merah dengan `var(...)` tersebut. Jangan ubah nilai warna yang tampil.

Selesai bila: `grep -nE "#f59e0b|#a855f7|#ff7b82" bot/web/static/app.css` hanya menemukan baris definisi token.

## Task 2 — Teks legend dan kapital
Tingkat: sangat kecil · dikerjakan controller langsung · File: `index.html`, `audit.html`, `audit.js`

- Legend titik `Entry` → `Entry Agent` di Dashboard dan Audit.
- Preset date picker `Semua Waktu` → `Semua waktu` (sama dengan label tombol); preset lain diseragamkan huruf kecil setelah kata pertama.

## Task 3 — Penjelasan kode penolakan dari satu sumber
Tingkat: sedang · Model: sonnet · File: `bot/notifier.py` (atau modul baru `bot/guard_text.py`), `bot/events.py`, `bot/web/api.py`, `bot/web/static/shell.js`, `bot/web/static/audit.js` (pemakaian `fmtGuardReason`), `tests/`

- Satu dict Python berisi penjelasan semua kode (pindahkan isi yang sekarang ada di `bot/notifier.py`; isinya tetap sama). Fungsi `explain_guard_reason(raw: str) -> str` dengan perilaku sama dengan `fmtGuardReason` di `shell.js` sekarang (termasuk awalan `reverse: ` → `Balik arah ditolak: ...`, kode tak dikenal dikembalikan apa adanya).
- Notifier Telegram memakai fungsi itu (teks pesan tidak berubah).
- Setiap tempat yang mengirim `guard_reason` ke web (`activity()` di `bot/events.py`, `_decision_activity` dan data trade/keputusan di `bot/web/api.py`) juga mengirim `guard_text` berisi hasil `explain_guard_reason`.
- `shell.js`: hapus dict `GUARD_REASON`; `fmtGuardReason(raw, text)` mengembalikan `text` bila ada, jika tidak `raw`.
- Test pytest: `explain_guard_reason` untuk kode dikenal, `reverse: `, dan kode tak dikenal; `activity(... guard_reason=...)` berisi `guard_text`; data keputusan dari API berisi `guard_text`.

Catatan: T3 **tidak** menyentuh `dashboard.js`/`audit.js` (dikerjakan paralel oleh T4/T6). Pemanggil `fmtGuardReason(d.guard_reason, d.guard_text)` di kedua file itu disambungkan controller setelah T4 dan di T6.

## Task 4 — Keyboard date picker dan tooltip sentuh
Tingkat: sedang · Model: sonnet · File: `bot/web/static/audit.js`, `bot/web/static/chart.js`

- Date picker Audit (`.drp-pop`, `role="dialog"`): saat dibuka fokus pindah ke tombol preset yang aktif (atau tombol pertama). Tombol tanggal punya `aria-label` tanggal lengkap (mis. "16 Desember 2026"). Panah kiri/kanan pindah 1 hari, atas/bawah 7 hari, Enter/Spasi memilih (pakai logika klik yang ada). Tab tetap di dalam dialog (fokus berputar). Escape sudah ada: tetap kembalikan fokus ke tombol.
- Titik chart (`.chart-dot` di `chart.js`): tambah handler `click` yang menampilkan/menyembunyikan tooltip untuk titik itu (untuk layar sentuh); klik di luar titik menyembunyikan tooltip.

## Task 5 — Layout Dashboard desktop tanpa ruang kosong
Tingkat: sedang · Model: sonnet · File: `bot/web/static/app.css` (blok `.dash` dan `@media (min-width: 1200px)`)

Di desktop ≥1200px saat ini: kartu Posisi AI ditarik setinggi Aktivitas terbaru (kosong ±400px), Ringkasan periode membentang 2 baris (kosong di bawah tabel), dan Status sistem punya celah besar sebelum PANTAUAN (`margin-top: auto`). Perbaiki supaya kartu yang isinya pendek tidak ditarik tinggi: kolom kanan memakai tinggi sesuai isi (`align-self: start`) dan, bila perlu, kolom kanan disusun sebagai tumpukan (Status, Posisi AI, T1, Daily Brake) sementara kolom kiri (harga, chart, Aktivitas, Ringkasan). PANTAUAN tetap di bawah isi Status tanpa celah besar. Tinggi chart minimal 420px tetap. Urutan di HP dan tablet (<1200px) tidak berubah. Cek dengan browser di 1440×900 bila tersedia.

## Task 6 — Label penolakan langsung di Aktivitas
Tingkat: sedang · Model: sonnet · File: `bot/web/static/dashboard.js` (`activityRow`), `bot/web/static/app.css`

- Baris dengan `guard_reason`: tampilkan di bawah teks baris satu label pendek `Ditolak Risk Guard: <guard_text>` (selalu terlihat, gaya `.feed-guard` yang sudah ada). Tombol `i` dan kotak tersembunyi dihapus karena tidak lagi perlu.
- Baris `level === "warn"` tanpa `guard_reason` (AI gagal/FAILED): pakai gaya berbeda dari penolakan, mis. kelas `.feed-row.fail` dengan garis kiri `--line-strong` dan label `Gagal`, bukan merah.
- Hapus CSS `.info-btn` yang tak terpakai.

## Task 7 — Changelog
Tingkat: gampang · Model: haiku · File: `docs/CHANGELOG.md`, status plan ini, tabel `docs/superpowers/README.md`
