// Isian halaman Setting: label, rentang, dan penjelasan. Dipakai juga halaman Proses untuk teks aturan.
// Ranges mirror bot/settings_store.py _RANGES and bot/env_settings.py; the server validates again (422 "<field>: ...").
// Semua grup terlipat dan menampilkan ringkasan nilainya, supaya halaman tetap pendek.
const pct = (v) => `${v}%`;
export const GROUPS = [
  { title: "Risiko", summary: (s) => `${pct(s.risk_per_trade_pct)} per trade, leverage maks ${s.max_leverage}×`, fields: [
    { key: "risk_per_trade_pct", label: "Risk per trade (%)", min: 0.1, max: 5, step: 0.1,
      info: "Berapa persen saldo akun AI yang hilang kalau satu trade kena stop loss (belum termasuk fee dan slippage). Contoh: saldo 1.000 USDT dan risk 1% berarti rugi sekitar 10 USDT. Ukuran posisi dihitung otomatis dari angka ini. AI Perencana dan Lonjakan punya angka sendiri. Akun T1 dan T1-LONG tetap memakai 1%." },
    { key: "max_leverage", label: "Maks leverage", min: 1, max: 100, int: true,
      info: "Batas leverage tertinggi untuk semua akun. Bot memilih leverage terendah yang cukup untuk ukuran posisinya. Kalau butuh lebih dari batas ini, entry dibatalkan." },
    { key: "min_rr", label: "Min R:R", min: 1, max: 5, step: 0.1,
      info: "Perbandingan minimal antara target untung dan risiko rugi. Contoh: 1,5 berarti jarak ke take profit minimal 1,5 kali jarak ke stop loss. Entry AI di bawah angka ini ditolak." },
    { key: "max_daily_loss_pct", label: "Maks rugi harian (%)", min: 1, max: 20, step: 0.1,
      info: "Kalau rugi bersih dari trade yang sudah ditutup hari ini mencapai persen ini dari saldo awal hari, AI berhenti membuka posisi baru sampai hari berganti (00.00 WIB). Posisi yang masih terbuka tidak ikut dihitung. AI Perencana dan Lonjakan memakai batas yang sama, dihitung dari akunnya sendiri." },
    { key: "max_entries_per_day", label: "Maks entry per hari", min: 1, max: 20, int: true,
      info: "Jumlah entry AI paling banyak dalam satu hari WIB. Order limit yang akhirnya tidak terisi juga dihitung. AI Perencana dan Lonjakan punya batas sendiri." },
    { key: "max_losing_streak", label: "Maks rugi berturut", min: 1, max: 10, int: true,
      info: "Kalau AI rugi sebanyak ini berturut-turut dalam satu hari WIB, entry baru dihentikan sampai hari berganti. Satu trade yang tidak rugi mengulang hitungan dari nol. AI Perencana dan Lonjakan punya batas sendiri." },
    { key: "combined_risk_pct", label: "Risiko gabungan AI Perencana + Lonjakan (%)", min: 0.1, max: 10, step: 0.1,
      info: "Batas jumlah risiko posisi yang terbuka di AI Perencana dan Lonjakan, arah apa pun. Posisi kedua dikecilkan sampai muat, dan ditolak bila sisanya di bawah 0,1%. Posisi yang SL-nya sudah di harga masuk dihitung nol. Tidak boleh lebih kecil dari risk per trade kedua akun itu. Akun AI tidak ikut dihitung." },
  ] },
  { title: "Waktu", summary: (s) => `posisi maks ${s.max_hold_hours} jam, cooldown ${s.sl_cooldown_minutes} menit`, fields: [
    { key: "max_hold_hours", label: "Maks lama posisi (jam)", min: 1, max: 72, int: true,
      info: "Posisi AI yang masih terbuka setelah selama ini ditutup otomatis di harga pasar, untung atau rugi. Berlaku juga untuk AI Perencana. Perubahan hanya berlaku untuk posisi baru." },
    { key: "sl_cooldown_minutes", label: "Cooldown setelah SL (menit)", min: 0, max: 1440, int: true,
      info: "Waktu tunggu setelah AI kena stop loss dan rugi, sebelum boleh membuka posisi baru biasa. Re-entry tidak ikut menunggu. Isi 0 untuk tanpa jeda." },
    { key: "reentry_window_minutes", label: "Jendela re-entry (menit)", min: 0, max: 720, int: true,
      info: "Setelah kena stop loss yang belum digeser melewati harga masuk, harga kadang cepat berbalik ke arah semula. Selama waktu ini, kalau harga kembali melewati level SL, AI ditanya sekali lagi apakah mau masuk lagi. Makin besar angkanya, makin lama peluang itu ditunggu." },
  ] },
  { title: "AI Perencana", summary: (s) => `${pct(s.planner_risk_pct)} per trade, maks ${s.planner_max_entries} entry`,
    note: "Hanya untuk akun AI Perencana. Leverage, R:R, rugi harian, dan lama posisi mengikuti grup Risiko dan Waktu.", fields: [
    { key: "planner_risk_pct", label: "Risk per trade AI Perencana (%)", min: 0.1, max: 5, step: 0.1,
      info: "Berapa persen saldo akun AI Perencana yang hilang kalau satu trade kena stop loss awal (belum termasuk fee dan slippage). Berlaku mulai entry berikutnya. Tidak boleh lebih besar dari risiko gabungan di grup Risiko." },
    { key: "planner_max_entries", label: "Maks entry per hari AI Perencana", min: 1, max: 20, int: true,
      info: "Jumlah entry AI Perencana paling banyak dalam satu hari WIB. Menambah posisi yang sudah terbuka tidak dihitung sebagai entry." },
    { key: "planner_max_losing_streak", label: "Maks rugi berturut AI Perencana", min: 1, max: 10, int: true,
      info: "Kalau AI Perencana rugi sebanyak ini berturut-turut dalam satu hari WIB, entry baru dihentikan sampai hari berganti. Satu trade yang tidak rugi mengulang hitungan dari nol. Akun ini tidak punya cooldown setelah stop loss, karena posisi baru selalu butuh rencana baru dan konfirmasi." },
  ] },
  { title: "Lonjakan", summary: (s) => `${pct(s.spike_risk_pct)} per trade, maks ${s.spike_max_entries} entry`,
    note: "Hanya untuk akun Lonjakan. Leverage dan rugi harian mengikuti grup Risiko. Lama posisi tetap 72 jam.", fields: [
    { key: "spike_risk_pct", label: "Risk per trade Lonjakan (%)", min: 0.1, max: 5, step: 0.1,
      info: "Berapa persen saldo akun Lonjakan yang hilang kalau satu trade kena stop loss awal (belum termasuk fee dan slippage). Berlaku mulai entry berikutnya. Tidak boleh lebih besar dari risiko gabungan di grup Risiko." },
    { key: "spike_max_entries", label: "Maks entry per hari Lonjakan", min: 1, max: 20, int: true,
      info: "Jumlah entry Lonjakan paling banyak dalam satu hari WIB, ikut lonjakan dan ikut tembus volume dijumlahkan." },
    { key: "spike_max_losing_streak", label: "Maks rugi berturut Lonjakan", min: 1, max: 10, int: true,
      info: "Kalau Lonjakan rugi sebanyak ini berturut-turut dalam satu hari WIB, entry baru dihentikan sampai hari berganti. Satu trade yang tidak rugi mengulang hitungan dari nol." },
  ] },
  { title: "Simulasi paper", summary: (s) => `taker ${pct(s.taker_fee_pct)}, maker ${pct(s.maker_fee_pct)}, slippage ${pct(s.slippage_pct)}`,
    note: "Biaya baru langsung dipakai semua akun, termasuk saat posisi yang sudah terbuka ditutup.", fields: [
    { key: "taker_fee_pct", label: "Fee taker (%)", min: 0, max: 1, step: 0.001,
      info: "Biaya simulasi untuk order yang langsung dieksekusi: entry market, stop loss, dan penutupan di harga pasar. Dihitung dari nilai posisi, bukan dari margin." },
    { key: "maker_fee_pct", label: "Fee maker (%)", min: 0, max: 1, step: 0.001,
      info: "Biaya simulasi untuk order yang menunggu di harga tertentu: entry limit dan take profit. Dihitung dari nilai posisi, bukan dari margin." },
    { key: "slippage_pct", label: "Slippage (%)", min: 0, max: 1, step: 0.001,
      info: "Selisih antara harga yang terlihat dan harga yang didapat. Simulasi membuat harga entry market, stop loss, dan penutupan pasar lebih buruk sebesar persen ini. Entry limit dan take profit tidak terkena." },
    { key: "liq_buffer_pct", label: "Jarak aman likuidasi (%)", min: 0, max: 5, step: 0.05, hint: "jarak likuidasi di luar SL",
      info: "Harga likuidasi harus berada di luar stop loss dengan jarak minimal sebesar persen ini, supaya posisi kena SL dulu sebelum terlikuidasi. Kalau tidak terpenuhi, entry dibatalkan." },
    { key: "mmr_fallback", label: "MMR cadangan", min: 0.0001, max: 0.1, step: 0.0001, restart: true,
      hint: "misalnya 0.004 = 0,4%, dipakai bila MEXC tidak menjawab",
      info: "Maintenance margin rate: margin minimal yang diminta bursa, dipakai untuk menghitung harga likuidasi. Bot mengambil angka aslinya dari MEXC saat start; nilai ini hanya dipakai kalau pengambilan itu gagal." },
    { key: "paper_start_equity", label: "Equity awal paper (USDT)", min: 100, max: 1000000, step: 1,
      hint: "dipakai saat periode paper baru dimulai",
      info: "Saldo awal akun AI, AI Perencana, Lonjakan, T1, dan T1-LONG setiap kali periode paper baru dimulai. Mengubahnya tidak mengubah saldo periode yang sedang berjalan." },
  ] },
  { title: "Telegram, MEXC & Binance", summary: (s) => `Telegram ${s.telegram_bot_token_set && s.telegram_chat_id_set ? "terisi" : "belum diisi"}, ${hostOf(s.mexc_base_url)}`, fields: [
    { key: "telegram_bot_token", label: "Token bot Telegram", secret: true, clear: "Hapus token tersimpan",
      info: "Kunci bot Telegram yang mengirim notifikasi. Didapat dari @BotFather di Telegram, bentuknya angka:huruf. Tanpa token, notifikasi tidak dikirim. Setelah disimpan, nilainya tidak ditampilkan lagi." },
    { key: "telegram_chat_id", label: "Chat ID Telegram", secret: true, clear: "Hapus chat ID tersimpan",
      info: "Tujuan notifikasi: ID chat pribadi atau grup (angka, untuk grup biasanya diawali minus), atau @nama channel. Setelah menyimpan, coba tombol Tes kirim Telegram." },
    { key: "mexc_base_url", label: "Alamat REST MEXC", scheme: "https://", restart: true,
      info: "Alamat untuk mengambil data dari MEXC, misalnya candle. Ganti hanya kalau alamat biasa tidak bisa dibuka dan Anda memakai alamat pengganti (mirror)." },
    { key: "mexc_ws_url", label: "Alamat WebSocket MEXC", scheme: "wss://", restart: true,
      info: "Alamat untuk menerima harga live dari MEXC. Kalau salah, bot tidak menerima harga langsung. Ganti hanya kalau memakai alamat pengganti (mirror)." },
    { key: "binance_base_url", label: "Alamat Binance", scheme: "https://",
      info: "Alamat data spot Binance untuk delta (CVD) di AI Perencana. Kalau tidak bisa dibuka, delta dikosongkan dan bot tetap jalan. Bila diblokir, isi alamat resmi lain yang bisa dibuka dari tempat bot berjalan, misalnya https://api.binance.com (sering ikut diblokir di Indonesia). Langsung dipakai tanpa restart." },
  ] },
];
export const FIELDS = GROUPS.flatMap((g) => g.fields);

export function hostOf(url) {
  try { return new URL(url).host; } catch { return url; }
}
