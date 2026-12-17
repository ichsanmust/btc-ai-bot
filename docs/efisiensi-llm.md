# Efisiensi panggilan LLM (token dan cache)

Catatan dasar supaya pemanggilan AI hemat token **tanpa mengurangi informasi yang dipakai AI untuk memutuskan**. Ditulis 2026-12-17. Yang sudah diterapkan: format candle minimal (lihat Hasil uji).

## Kondisi sekarang

- Provider: **NanoGPT (langganan)**, model `qwen/qwen3.5-397b-a17b`, endpoint OpenAI-compatible (`bot/ai/llm.py`), `temperature: 0.2`.
- Data 14–17 Des 2026: 56 panggilan, **426.761 token input vs 6.747 token output**. Input ±98% dari total.
- Satu prompt ±7.700 token (Entry) / ±8.100 (Manage), ±24 panggilan per hari. Hampir semua panggilan rutin berjarak 1 jam (HOUR_CLOSE).
- Isi prompt Entry: candle 1h/4h/1d **67%**, aturan (system) 18%, status bot 6%, indikator dan level 7%.
- Karena langganan, penghematan di NanoGPT berarti kuota dan kecepatan, bukan uang. Di provider yang bayar per token, penghematan langsung jadi uang.

## Prinsip yang berlaku di provider mana pun

1. **Fokus ke input.** Output sudah kecil (±120 token) dan `reason` dibatasi 3 kalimat.
2. **Ringkas format, jangan kurangi isi.** Candle sekarang ditulis `["2026-12-14T23:00:00Z", 45305.8, …, 49125904.0]`: tanggal lengkap diulang 92 kali, plus kurung dan `.0` yang tidak perlu. Format tabel memotong lebih banyak, tapi terbukti menggeser keputusan AI dan ditolak. Yang dipakai adalah versi minimal: struktur JSON sama, hanya tanggal candle dipendekkan dan `.0` dibuang (lihat Hasil uji).
3. **Jangan mengurangi informasi** (jumlah candle, indikator) demi hemat token. Itu mengubah keputusan, jadi harus diukur sebagai perubahan strategi.
4. **Urutkan dari yang paling stabil ke yang paling berubah**: aturan (system) → candle 1d → candle 4h → candle 1h → status, posisi, harga sekarang. Cache provider bekerja dengan *prefix match*: satu byte yang berbeda membatalkan semua yang ada sesudahnya.
5. **Serialisasi harus deterministik.** Urutan key JSON tetap. Jangan ada timestamp, ID acak, atau jam sekarang di bagian depan prompt.
6. **Buktikan bahwa keputusan tidak berubah.** Kirim ulang prompt asli yang tersimpan di `ai_decisions.prompt`: format lama 2× (untuk mengukur variasi alami LLM) dan format baru 1×. Format baru aman kalau beda keputusan baru-vs-lama tidak lebih besar dari lama-vs-lama. Setelah alat replay ada, pakai `compare`.
7. **Panggilan yang hasilnya sudah dipastikan kode tidak perlu dikirim.** Ini sudah dilakukan: saat Daily Brake aktif, AI tidak dipanggil.

## NanoGPT (sekarang)

- Cache aktif otomatis untuk provider yang mendukung. NanoGPT berusaha mengarahkan permintaan yang mirip ke provider yang sama, tapi hit tidak dijamin. Field `caching: true` di body meminta provider yang mendukung cache.
- Cek hit dari `usage.prompt_tokens_details.cached_tokens` atau `cache_read_input_tokens` di respons. `bot/ai/llm.py` sekarang hanya menyimpan `prompt_tokens` dan `completion_tokens`, jadi perlu ditambah kalau mau mengukur.
- Batasan: cache provider umumnya hanya bertahan beberapa menit. Panggilan rutin bot berjarak 1 jam, jadi cache hampir tidak membantu live. Yang terbantu adalah pemicu darurat yang muncul tidak lama setelah HOUR_CLOSE, dan **replay** (panggilannya berdekatan).
- Sumber: https://docs.nano-gpt.com/api-reference/miscellaneous/prompt-caching

## Kalau pindah ke Claude API (platform.claude.com)

Dicek 2026-12-17. Cek ulang dokumentasi terbaru saat benar-benar pindah.

**Cara kerja prompt caching**
- Prefix match, dengan urutan render `tools` → `system` → `messages`. Bagian yang stabil diletakkan di depan, lalu dipasang `cache_control` di blok terakhir bagian stabil itu.
- Dua cara: **otomatis** (field `cache_control: {"type": "ephemeral"}` di level atas request) atau **manual** (`cache_control` di blok tertentu). Maksimal 4 breakpoint per request.
- Minimal prefix yang bisa di-cache tergantung model: **512 token** untuk model terbaru (Opus 5.5, Sonnet 5.5, Haiku 5.5). Di bawah itu tidak ter-cache dan tidak ada error.
- Biaya: **tulis cache 1.25×** harga input (TTL 5 menit) atau **2×** (TTL 1 jam). **Baca cache ~0.1×** (Opus 5.5 dan Sonnet 5.5: 0.05×). Membaca cache memperpanjang umurnya tanpa biaya.
- Cek hit: `usage.cache_read_input_tokens` (> 0 berarti hit), `cache_creation_input_tokens`, dan `input_tokens`.

**Pola untuk bot ini**
- Breakpoint di akhir bagian stabil: system prompt + candle 1d + candle 4h. Candle 1h, status, posisi, dan harga ditaruh sesudahnya. Candle 1h tidak bisa ikut di-cache, karena jendela 48 candle bergeser setiap jam dan barisan pertamanya berubah.
- **Live (jarak 1 jam):** TTL 5 menit sudah kedaluwarsa sebelum panggilan berikutnya. TTL 1 jam diukur dari *awal* request, jadi jarak tepat 60 menit bisa meleset. Harus diukur dulu apakah cache 1 jam benar-benar kena. Kalau tidak, cache hanya menguntungkan untuk pemicu darurat yang menyusul HOUR_CLOSE dalam 5 menit.
- **Replay:** panggilannya berdekatan, jadi TTL 5 menit cukup dan hampir selalu kena. Replay juga tidak butuh jawaban cepat, jadi bisa memakai **Message Batches API (biaya 50%)**. Hasil batch datang dalam urutan acak, jadi dicocokkan lewat `custom_id`. Catatan: replay memakai mesin bot yang menunggu setiap keputusan sebelum tick berikutnya, jadi batch hanya cocok untuk bagian yang tidak bergantung pada keputusan sebelumnya (misalnya uji ulang prompt tersimpan).

**Yang harus diubah saat migrasi (di luar cache)**
- Pakai SDK resmi `anthropic` (Python), bukan endpoint OpenAI-compatible.
- **`temperature` harus dihapus.** Bot sekarang mengirim `temperature: 0.2`. Di API Claude versi `2026-10-21`, `temperature` / `top_p` / `top_k` ditolak (400) di semua model.
- Di Opus 5.5, thinking selalu aktif. Kedalamannya diatur lewat `output_config.effort` (default `medium`), dan token thinking dihitung sebagai output. Effort harus diukur supaya biaya output tidak membengkak.
- Pilihan model (Opus/Sonnet/Haiku) diputuskan pemilik. Model yang berbeda bisa memberi keputusan trading yang berbeda, jadi diuji dulu lewat replay.
- Format jawaban JSON yang sekarang diminta lewat prompt bisa diganti dengan structured outputs (`output_config.format`), supaya jawaban tidak pernah gagal dibaca.

## Hasil uji format (2026-12-17)

56 prompt asli di `ai_decisions` dikirim ulang dengan `scripts/llm_format_check.py`: format lama 2× dan format baru 1×, system prompt asli tetap. Hasil mentah ada di `data/llm_format_check/` (tidak masuk git).

| | Versi tabel (candle di luar JSON, JSON tanpa spasi, urutan 1d→4h→1h) | Versi minimal (struktur JSON sama, hanya tanggal candle dipendekkan dan `.0` dibuang) |
|---|---|---|
| Hemat token input | 23,9% | 15,9% (7.662 → 6.442) |
| Aksi sama, lama vs lama | 84% | 79% |
| Aksi sama, lama vs baru | 63–71% | 70–71% |
| Sinyal trade Entry dari 39 (lama di uji yang sama) | 3 (14 dan 19) | 12 (17 dan 15) |

- **Versi tabel ditolak.** Keputusan AI bergeser jelas ke NO_TRADE (11 kasus SHORT jadi NO_TRADE) dan muncul lagi "Daily Brake aktif" yang palsu. Bagi model ini, susunan dan urutan data mengubah cara membaca pasar.
- **Versi minimal dipakai atas keputusan pemilik.** Pergeserannya jauh lebih kecil tapi masih sedikit ke arah hati-hati (12 sinyal trade vs 14–19 di format lama). Dengan 56 sampel, ini belum pasti nyata. Pantau jumlah trade setelah aktif. Rollback cukup `git revert` commit-nya.
- **Variasi alami LLM besar.** Prompt yang sama persis memberi aksi berbeda di 16–21% kasus (temperature 0.2). Setiap perbandingan prompt, termasuk replay, perlu diulang beberapa kali.
- Pelajaran: perubahan format prompt adalah perubahan strategi, bukan sekadar penghematan. Selalu uji dengan skrip ini atau replay sebelum dipakai.

## Status

| Langkah | Status |
|---|---|
| Format candle minimal (−15,9% token) | Dipakai, di branch `feat/prompt-candle-ringkas` |
| Format tabel (−23,9% token) | Ditolak: menggeser keputusan ke NO_TRADE |
| Catat `cached_tokens` dari respons NanoGPT | Belum |
| Urutan prompt stabil → berubah | Belum |
| Migrasi ke Claude API | Rencana, belum diputuskan |
