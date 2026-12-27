# Funding saat bot mati, harga exit pemulihan, dan panggilan AI yang tidak perlu

Status: Diperbaiki di branch (2026-12-28; belum di-merge, belum aktif)

- **Gejala:** ditemukan saat pemeriksaan kode 28 Des, bukan dari kejadian live. Seberapa sering terjadi di VPS belum diketahui.
  - Funding yang jatuh saat bot mati tidak pernah dicatat, dan rate yang dipakai bisa berumur 8 jam (L13).
  - Saat pemulihan, SL yang dilewati harga pembukaan candle tetap dicatat di harga SL, jadi ruginya terlihat lebih kecil (L16).
  - "R jika ditahan" di Performa tidak menghitung funding, sedangkan hasil asli menghitungnya (L14).
  - Position Manager dipanggil darurat tepat saat order limit terisi, karena harga sebelum posisi ada ikut dihitung (L10).
  - Position Manager dipanggil dua kali di pergantian jam: volume 5 menit dan cek per jam (L11).
  - AI yang gagal (429, 5xx) langsung ditanya lagi tanpa jeda, dan tidak ada kabar saat AI pulih (L17).
- **Akar masalah:** jadwal funding hanya dimuat sekali dan pemulihan tidak meminta riwayatnya; exit pemulihan mengabaikan harga pembukaan; hitungan pembanding dibuat tanpa komponen funding; daftar harga 15 menit tidak dipotong di waktu terisi; dua jadwal di menit yang sama tidak saling tahu.
- **Perbaikan:**
  - [`bot/engine/runner.py`](../../../bot/engine/runner.py), [`bot/market/feed.py`](../../../bot/market/feed.py): riwayat funding diambil dari MEXC saat pemulihan dan dibebankan di candle yang tepat; rate dimuat ulang tiap menit sampai jatuh tempo.
  - [`bot/broker.py`](../../../bot/broker.py): exit SL pemulihan memakai harga pembukaan bila lebih buruk; posisi yang terisi setelah funding jatuh tidak ikut membayar.
  - [`bot/performance.py`](../../../bot/performance.py): funding ikut dihitung di "R jika ditahan".
  - [`bot/engine/ai_runner.py`](../../../bot/engine/ai_runner.py): hanya harga sejak posisi terisi yang dihitung; darurat volume di 5 menit pertama tiap jam diserahkan ke cek per jam.
  - [`bot/ai/agents.py`](../../../bot/ai/agents.py): jeda 5 detik sebelum bertanya lagi, dan Telegram "menjawab lagi" saat pulih.
- **Dampak ke trading:** hasil paper sedikit lebih jujur (biasanya sedikit lebih buruk). Aturan entry, SL, TP, dan risiko tidak berubah. Panggilan AI sedikit berkurang. Di pergantian jam, lonjakan volume dinilai dengan aturan cek per jam, jadi SL hanya boleh digeser bila posisi sudah +1R.
- **Batas yang diketahui:** bila riwayat funding MEXC terlambat beberapa detik tepat setelah restart, satu funding masih bisa terlewat. Ingatan "AI sedang gagal" hilang saat restart, jadi kabar pulih tidak terkirim setelah restart. "R jika ditahan" yang sudah tersimpan tidak dihitung ulang.
- **Verifikasi:** test baru untuk tiap kasus, dan review terpisah yang menemukan 5 celah funding; 4 ditutup, 1 dicatat di atas. Format riwayat funding dicek ke MEXC asli.
- **Rollback:** `git revert f7ea114 adf7230`, lalu restart bot.
- **Pelajaran:** semua biaya yang bergantung waktu harus punya jalur pemulihan sendiri, bukan hanya SL dan TP.
