# Filter tren di kode sebelum Entry Agent

Status: Disetujui (2026-12-17)

## Maksud

Varian entry-tighten (aktif di lokal sejak 17 Des 17:07) meminta AI menilai sendiri apakah tren 4h dan 1d searah. Jawaban AI berbeda 16–21% untuk prompt yang sama, dan Entry Agent dipanggil setiap jam walaupun tren jelas tidak searah. Filter di kode membuat penilaian tren konsisten dan melewati panggilan LLM yang pasti berakhir NO_TRADE.

## Tujuan dan batas

- Tujuan: penilaian tren 4h+1d deterministik; jam dengan tren tidak searah tidak memanggil LLM; token prompt per run turun.
- Bukan tujuan: mengubah Position Manager, Daily Brake, atau syarat level jelas (tetap dinilai AI).
- Gagal walaupun jalan: rata-rata R turun jelas dibanding entry-tighten, atau bot berhenti trade berhari-hari di tren yang jelas.

## Pendekatan

- **Dipilih: B — tren 1d dari struktur harian.** Candle harian tertutup terakhir dibanding 2 hari sebelumnya: high dan low sama-sama lebih tinggi = naik, sama-sama lebih rendah = turun, selain itu datar. Paling dekat dengan bunyi prompt entry-tighten ("high dan low beberapa hari terakhir naik"). Scan data 4 jendela: jam yang dilewati naik 39%, turun 40%, sideways 81%, volatil 70%; hemat token ±45%.
- A — close harian vs EMA20 1d: lebih longgar (jam dilewati 5/20/55/58%, hemat ±28%), hampir tidak menyaring di tren naik. Tidak dipilih.
- Filter hanya lewat prompt (keadaan sekarang): tidak konsisten dan tidak hemat.

## Desain

- **Tren 4h** (sama dengan prompt sekarang): naik bila harga > ema20_4h > ema50_4h; turun bila harga < ema20_4h < ema50_4h; selain itu datar.
- **Tren 1d**: aturan B di atas, dari candle 1d yang sudah tertutup.
- **Arah diizinkan**: LONG bila keduanya naik, SHORT bila keduanya turun, selain itu tidak ada.
- Konteks pasar memuat hasilnya (mis. `trend_filter`: tren 4h, tren 1d, arah diizinkan), dihitung di `build_market_context` supaya bot live dan replay sama.
- **Tidak ada arah diizinkan** → Entry Agent tidak dipanggil. Keputusan NO_TRADE tetap dicatat di `ai_decisions` (0 token, alasan berisi tren 4h/1d) supaya audit NO_TRADE replay dan Dashboard tetap lengkap. Aktivitas/Telegram tidak dibanjiri: cukup saat status filter berubah (keputusan builder).
- **Ada arah diizinkan** → Entry Agent dipanggil seperti biasa; prompt menyebut tren sudah dicek kode dan hanya arah `trend_filter` yang boleh. Syarat level jelas dan sasaran 1–2 trade/hari tetap. Berlaku juga untuk REENTRY.
- **AI memilih arah lain** → ditolak dengan alasan guard baru (teks jelas di `guard_text`), dicatat seperti penolakan Risk Guard lain.
- Tidak ada setting baru; filter selalu aktif. Rollback = revert commit.

## Uji

- Replay 2 seed, 4 jendela yang sama, dibandingkan dengan run entry-tighten (`data/replay/20261217-143135-entry-tighten-s1`, `...143138-entry-tighten-s2`). Patokan lama tidak dijalankan ulang.
- Kriteria menang (keputusan saya, boleh dikoreksi): token prompt per seed turun ≥ 30%, rata-rata R dua seed tidak lebih rendah dari entry-tighten (−0,004R) lebih dari 0,09R, dan max drawdown tidak lebih buruk dari 8,4R.
- Test unit: aturan tren 4h/1d (naik, turun, datar, data kurang), jalur lewati LLM mencatat NO_TRADE tanpa memanggil agent, penolakan arah berlawanan, prompt menyebut `trend_filter`.

## Diserahkan ke builder

Nama field dan fungsi, letak modul aturan tren, isi teks alasan, cara menghindari spam aktivitas, perilaku saat candle 1d kurang dari 3 (anggap datar).
