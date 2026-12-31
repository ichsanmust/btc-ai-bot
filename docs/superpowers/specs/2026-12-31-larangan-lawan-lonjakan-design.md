# AI Perencana: tidak masuk melawan lonjakan harga selama 4 jam

Status: Selesai di branch `feat/larangan-lawan-lonjakan` (`4174f7f`), belum aktif

## 1. Masalah

31 Des 2026 harga naik dari 48.205 ke 51.723. Dari 10 skenario AI Perencana sejak pukul 04:00, 7 adalah SHORT melawan rally. SHORT #32 masuk pukul 06:00 (−0,55R), padahal bot sudah mendeteksi lonjakan naik pukul 05:15.

## 2. Aturan

- **Lonjakan** memakai pendeteksi yang sudah ada (`bot/engine/spike.py`): gerak lebih dari 3× ATR dalam 1 jam dan menembus rentang 24 jam, dihitung saat candle 15 menit tutup.
- Selama 4 jam sejak lonjakan terakhir, skenario yang melawan arahnya ditolak dengan kode `against_spike`: SHORT setelah lonjakan naik, LONG setelah lonjakan turun. Hanya lonjakan terbaru yang dihitung, jadi tidak pernah dua arah sekaligus terlarang.
- Diperiksa di dua tempat: saat AI menulis rencana, dan tiap candle 15 menit tutup sebelum konfirmasi diperiksa. Skenario yang terkena langsung berakhir, dan rencana baru diminta bila tidak ada skenario lain.
- Lonjakan dihitung ulang dari candle setiap 15 menit, jadi tidak hilang saat bot restart. Bila candle gagal diambil, hasil terakhir dipakai; entry tidak ditahan.
- AI diberi tahu lewat `spike` pada Status bot, dengan kalimat netral. Memberi tahu arah yang boleh pernah dianggap ajakan masuk (replay −0,25R).

Tidak berubah: akun AI, T1, T1-LONG, Position Manager, posisi yang sudah terbuka, dan database. Skenario yang ditolak tetap dinilai Rapor keputusan, jadi manfaat aturan ini bisa diukur.

## 3. Pilihan lain

- **Masuk otomatis mengikuti lonjakan:** tidak dipilih, hasilnya sekitar impas dan jalur breakout AI pernah gagal replay.
- **Hanya memberi tahu AI:** tidak dipilih, AI sudah melihat candle rally dan tetap memilih SHORT.

## 4. Bukti dan batasnya

Pengukuran cepat, candle Binance 2020 sampai November 2025, fee API MEXC, bukan replay AI:

| Cara masuk | Melawan lonjakan | Pembanding |
|---|---|---|
| Langsung setelah lonjakan (590 kejadian) | −0,14 sampai −0,57R | searah: −0,16 sampai +0,21R |
| Candle konfirmasi berbalik, jam ke-1 sampai 4 | −0,34 sampai −0,53R | entry acak dengan cara yang sama: −0,31R |

- Dengan cara masuk yang mirip AI Perencana, melawan lonjakan hanya sedikit lebih buruk daripada entry acak, dan pada jam pertama tidak lebih buruk. Jadi aturan ini mengurangi trade rugi, bukan sumber untung.
- Lonjakan jarang: sekitar 100 per tahun. Dari 12 trade pertama akun ini hanya #32 yang terkena.
- Aturan ini tidak membuat AI Perencana pasti ikut rally.

## 5. Cara menilai

Setelah ada 20 skenario yang ditolak `against_spike` dan punya hasil: bila rata-ratanya tidak lebih buruk dari skenario yang masuk, aturan dicabut.

## 6. Ikut lonjakan dengan trailing stop (ide pemilik, belum dipasang)

Langsung masuk searah lonjakan, tanpa TP, keluar hanya lewat trailing stop. 589 lonjakan, simulasi per candle 5 menit, fee API MEXC, maksimal 72 jam. Rata-rata R per trade:

| SL awal, jarak trailing | 2020–23 naik / turun | 2024–25 naik / turun | Entry acak |
|---|---|---|---|
| 1× ATR, 1× ATR | −0,36 / −0,21 | −0,55 / −0,43 | −0,33 / −0,38 |
| 1,5× ATR, 1,5× ATR | −0,17 / −0,08 | −0,33 / −0,17 | −0,22 / −0,23 |
| 2× ATR, 2× ATR | −0,03 / −0,04 | −0,26 / −0,16 | −0,18 / −0,17 |
| 3× ATR, 3× ATR | +0,05 / +0,04 | −0,01 / −0,00 | −0,13 / −0,09 |
| 2× ATR, 4× ATR | +0,22 / +0,06 | +0,07 / +0,14 | −0,18 / −0,13 |

Dua varian lain, trailing baru mulai setelah +1R (SL 1,5× ATR): trailing 1,5× ATR rugi di semua potongan; trailing 3× ATR untung di 2020–23 tetapi rugi di 2024–25.

- Trailing ketat rugi: lonjakan biasanya bergoyang dulu sebelum lanjut.
- Hanya varian paling longgar yang positif di keempat potongan, tetapi itu yang terbaik dari 7 percobaan, ketidakpastiannya ±0,14 sampai ±0,20R, dan tiga dari empat potongan menjadi rugi tanpa 5 trade terbaiknya. Belum cukup untuk dipasang; perlu uji resmi dengan satu aturan yang ditetapkan di depan.
