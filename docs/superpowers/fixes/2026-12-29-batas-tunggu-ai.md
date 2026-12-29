# AI gagal menjawab karena batas tunggu 60 detik

Status: Diperbaiki di branch `fix/batas-tunggu-ai` (`2ffcd49`), belum di-merge dan belum aktif di VPS

## Gejala

- 29 Des 2026, AI Perencana di VPS: rencana 06:33 dan 06:47 WIB tercatat FAILED, `[LLMError] LLM request failed: ReadTimeout`. Masing-masing dua percobaan.
- Rencana 07:00 baru berhasil di percobaan kedua: 53 detik, 8.630 token output. Biasanya 8 sampai 13 detik, 1.200 sampai 2.100 token.
- Dashboard NanoGPT mencatat dua panggilan Haiku 5.5 berstatus Cancelled pukul 09:16:11 dan 09:17:16. Jaraknya 65 detik, sama dengan batas 60 detik ditambah jeda 5 detik di bot.

## Akar masalah

Batas tunggu 120 detik untuk model yang berpikir hanya dipakai bila thinking diatur `on`. Setelan `auto` memakai 60 detik, padahal `auto` berarti bawaan model dan Haiku 5.5 berpikir secara bawaan. Permintaan tidak memakai streaming, jadi selama model berpikir tidak ada data yang datang dan bot memutus sendiri.

Belum pasti: kenapa panggilan itu lebih dari 60 detik. Bisa Haiku berpikir sangat lama, bisa NanoGPT sedang lambat. Panggilan yang diputus tidak meninggalkan jumlah token output.

## Perbaikan

- `bot/ai/llm.py`: `auto` dan `on` menunggu 120 detik, hanya `off` yang 60 detik. Berlaku untuk koneksi OpenAI-compatible dan Anthropic.
- `bot/rules.py`: batas tunggu ditampilkan di aturan "Jawaban AI gagal".

## Dampak ke trading

- Prompt, model, dan aturan entry tidak berubah. Rencana yang butuh 60 sampai 120 detik sekarang terpakai, tidak hilang.
- Berlaku untuk semua agen. Bila AI benar-benar macet, satu keputusan bisa menunggu sampai sekitar 4 menit (sebelumnya 2). Selama itu pemicu darurat akun yang sama tidak memanggil AI lagi. SL, TP, dan pemantauan skenario tetap jalan.
- Percobaan yang diputus hanya ditagih input-nya, sekitar $0,001 per percobaan (dari dashboard NanoGPT).

## Verifikasi

- `tests/test_llm.py::test_request_waits_longer_unless_thinking_is_off`: gagal sebelum perbaikan (60, seharusnya 120), lolos sesudahnya.
- Semua test: 1127 lolos, 26 dilewati.
- Belum diuji dengan panggilan NanoGPT asli. Setelah aktif di VPS, lihat jumlah baris FAILED dan `latency_ms` AI Perencana selama beberapa hari.

## Rollback

`git revert 2ffcd49`, lalu restart bot.

## Pelajaran

Setelan "bawaan model" tidak boleh dianggap "tidak berpikir". Bila 120 detik masih sering terlewati, langkah berikutnya mengatur `reasoning_effort` di NanoGPT, tetapi itu mengubah cara AI menilai dan perlu diuji.
