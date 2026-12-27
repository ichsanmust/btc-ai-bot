# Kunci login bisa dipakai orang lain, dan data live tetap mengalir setelah logout

Status: Diperbaiki (2026-12-28; aktif di VPS sejak 28 Des 05:46 WIB)

- **Gejala:** (1) lima password salah mengunci akun 5 menit, termasuk untuk pemilik, dan siapa pun yang tahu username bisa mengulanginya. Jawaban "terkunci" hanya muncul untuk username yang ada, sehingga username bisa ditebak. (2) Halaman yang sudah terbuka tetap menerima harga dan posisi setelah logout atau ganti password. Keduanya ditiru dengan test, tidak ada tanda pernah dipakai orang lain.
- **Akar masalah:** kegagalan dihitung per akun di tabel user, dan sesi WebSocket hanya dicek saat tersambung.
- **Perbaikan:** kegagalan dihitung per alamat IP di memori ([`bot/auth.py`](../../../bot/auth.py)): 5 kali salah mengunci alamat itu 5 menit, sama untuk username yang ada maupun tidak. Satu jaringan IPv6 /64 dihitung satu alamat. Sesi WebSocket dicek tiap 5 detik ([`bot/web/ws.py`](../../../bot/web/ws.py)) dan soket ditutup bila sesinya sudah berakhir; halaman lalu pindah ke login.
- **Dampak ke trading:** tidak ada.
- **Batasnya:** penyerang dengan banyak alamat IP mendapat 5 percobaan per alamat, jadi password yang panjang tetap penting. Hitungan hilang saat bot restart. Kolom `failed_count` dan `locked_until` tetap ada di database tetapi tidak dipakai lagi.
- **Verifikasi:** test di `tests/test_auth.py` dan `tests/test_web.py`; seluruh test lulus. Di VPS, log server menampilkan alamat asli pengunjung di belakang Caddy; penguncian per alamat belum dicoba di sana.
- **Rollback:** `git revert` commit perbaikan ini, lalu restart bot. Database tidak berubah.
- **Pelajaran:** kunci per akun bisa dipakai untuk mengunci pemiliknya, dan koneksi yang panjang perlu dicek ulang, bukan hanya saat dibuka.
