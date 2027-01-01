// Kalimat biasa untuk kode aksi AI dan kejadian trade (dipakai di Dashboard dan Audit).
const LABEL = {
  LONG: "Buka LONG", SHORT: "Buka SHORT", NO_TRADE: "Tidak masuk posisi",
  HOLD: "Tahan posisi", TIGHTEN_SL: "Perketat SL", PARTIAL_CLOSE: "Tutup 50%", RELEASE_TP: "Lepas TP", CLOSE_NOW: "Tutup posisi", FAILED: "Gagal menjawab",
  ADD: "Tambah posisi", REPLACE: "Rencana baru", KEEP: "Rencana dipertahankan", NONE: "Tidak ada peluang",
  PENDING: "Order dipasang", FILLED: "Posisi terisi", ADDED: "Posisi ditambah", EXPIRED: "Order kedaluwarsa", CANCELLED: "Order dibatalkan",
  SL_MOVED: "SL dipindah", TP_RELEASED: "TP dilepas, trailing stop aktif", PARTIAL: "Sebagian posisi ditutup",
  SL: "Keluar, kena SL", TP: "Keluar, kena TP", TRAIL: "Keluar, kena trailing stop", LIQUIDATION: "Terlikuidasi",
  TIME: "Keluar, batas waktu habis", AI_CLOSE: "Ditutup AI", MANUAL: "Ditutup manual", SPIKE_FLIP: "Ditutup, melawan lonjakan", PERIOD_END: "Ditutup, periode baru dimulai",
};

const TRIGGER = {
  HOUR_CLOSE: "Cek per jam", EMERGENCY_MOVE: "Darurat: harga melawan", EMERGENCY_VOLUME: "Darurat: volume melonjak",
  EMERGENCY_NEAR_SL: "Darurat: dekat SL", STOP_HUNT: "Harga pulih setelah kena SL",
  M15_CLOSE: "Cek tiap 15 menit", PLAN_MOVE: "Harga menjauh dari rencana", PLAN_START: "Rencana pertama",
};
const ROLE = { ENTRY: "Entry", REENTRY: "Entry ulang", MANAGE: "Jaga posisi", PLAN: "Rencana" };
const CATEGORY = { FIRST: "Entry pertama", REENTRY: "Entry ulang", FLIP: "Balik arah", PLAN: "Skenario", SPIKE: "Ikut lonjakan", VOLUME: "Ikut tembus volume", T1: "T1", T1L: "T1-LONG" };
const TRADE_STATUS = { PENDING: "Menunggu terisi", OPEN: "Terbuka", CLOSED: "Selesai", EXPIRED: "Kedaluwarsa", CANCELLED: "Dibatalkan" };
const ACCOUNT = { AI: "AI", AIP: "AI Perencana", SPK: "Lonjakan", T1: "T1", T1L: "T1-LONG" };

export const triggerLabel = (code) => TRIGGER[code] || code;
export const roleLabel = (code) => ROLE[code] || code;
export const categoryLabel = (code) => CATEGORY[code] || code;
export const tradeStatusLabel = (code) => TRADE_STATUS[code] || code;
// Keadaan skenario AI Perencana (plan_scenarios.state).
const SCENARIO = { WAITING: "Menunggu harga masuk zona", ARMED: "Menunggu konfirmasi 15 menit", ENTERED: "Jadi posisi",
  REJECTED: "Ditolak Risk Guard", INVALID: "Batal", EXPIRED: "Kedaluwarsa", REPLACED: "Diganti", DROPPED: "Dihapus" };
export const scenarioLabel = (code) => SCENARIO[code] || code;

/** Status rencana AI Perencana di tabel Audit: nasib skenarionya, bukan hasil pemeriksaan jawaban AI.
 * null = tidak ada skenario untuk dinilai, pakai status keputusannya. */
export function planStatus(d) {
  if (d.outcome?.state === "KEPT") {
    return { badge: "NO_ACTION", label: "Diteruskan", note: `Rencana pukul ${d.outcome.plan_at} tetap dipakai` };
  }
  if (d.status !== "ACCEPTED" || !d.outcome) return null;
  const { state, end_text: why, trade_id: id } = d.outcome;
  if (state === "ENTERED") return { badge: "ACCEPTED", label: id == null ? "Jadi posisi" : `Jadi posisi #${id}`, note: "" };
  if (state === "WAITING" || state === "ARMED") return { badge: "OPEN", label: "Menunggu", note: "" };
  return { badge: "NO_ACTION", label: "Berakhir", note: `Berakhir tanpa posisi: ${why || scenarioLabel(state).toLowerCase()}` };
}
export const accountLabel = (code) => ACCOUNT[code] || code;

// Versi pendek untuk badge "Keluar" di tabel Audit.
const EXIT = { SL: "Kena SL", TP: "Kena TP", TRAIL: "Trailing stop", LIQUIDATION: "Likuidasi", TIME: "Batas waktu", AI_CLOSE: "Ditutup AI", MANUAL: "Ditutup manual", SPIKE_FLIP: "Melawan lonjakan", PERIOD_END: "Periode baru" };

export const CLOSE_KINDS = Object.keys(EXIT);

export function exitLabel(code) {
  return EXIT[code] || code;
}

export function actionLabel(code) {
  return LABEL[code] || code;
}

/** "TIGHTEN_SL - alasan" atau "FILLED @ 95110.3" dari server jadi kalimat; teks lain (pesan Telegram) apa adanya. */
export function activityText(text) {
  const m = /^([A-Z][A-Z_]*)(?: - ([\s\S]+)| @ ([\d.]+))?$/.exec(text || "");
  if (!m || !LABEL[m[1]]) return (text || "").replace(/\(([A-Z0-9_]+)\)/, (all, code) => (TRIGGER[code] ? `(${TRIGGER[code].toLowerCase()})` : all));
  if (m[3]) return `${LABEL[m[1]]} di ${Number(m[3]).toLocaleString("en-US", { minimumFractionDigits: 1 })}`;
  return m[2] ? `${LABEL[m[1]]}. ${m[2]}` : LABEL[m[1]];
}

/** Kesimpulan rapor akun AI (performance.py `_report`) dalam satu kalimat. */
export function reportVerdict(r) {
  const text = {
    few: `Belum bisa dinilai, baru ${r.trades} dari ${r.target_trades} trade`,
    no_fee: "Belum bisa dinilai, catatan trade kurang lengkap untuk menghitung fee MEXC",
    no_peer: "Belum bisa dinilai, akun AI belum punya trade di tanggal yang sama",
    continue: "Layak dilanjutkan di paper",
    not_yet: "Belum layak dilanjutkan",
  };
  return text[r.verdict] || r.verdict;
}

/** Kesimpulan rapor keputusan (decision_report.py `summary`) dalam satu kalimat. */
export function decisionVerdict(d) {
  const ai = d.groups.ENTERED.trades, base = d.groups.BASELINE.trades;
  return {
    few: `Data belum cukup, baru ${ai} hasil AI dan ${base} hasil pembanding dari ${d.min_results}`,
    better: "Skenario AI lebih baik dari pembanding tanpa AI",
    worse: "Skenario AI belum lebih baik dari pembanding tanpa AI",
  }[d.verdict] || d.verdict;
}

/** Apa yang dilakukan AI Perencana atau Lonjakan pada satu rally atau crash. */
export function moveResult(m) {
  if (m.result === "CAUGHT") return `Tertangkap, ${m.side} #${m.trade_id}`;
  if (m.result === "WRONG_SIDE") return `Salah arah, ${m.side === "LONG" ? "SHORT" : "LONG"} #${m.trade_id}`;
  return `${m.result === "REJECTED" ? "Ditolak" : "Terlewat"}, ${m.reason || "sebabnya tidak tercatat"}`;
}

/** Trade AI Perencana sebelum dan sesudah instruksi rencana yang memuat letak harga (30 Des 2026). */
export function newPromptNote(p, total) {
  const name = "instruksi rencana baru (letak harga di rentang 24 jam)";
  const old = total > p.trades ? ` ${total - p.trades} trade memakai instruksi lama.` : "";
  if (!p.trades) return `Belum ada trade selesai dengan ${name}.${old}`;
  const r = p.avg_r_mexc;
  const avg = r == null ? "" : `, rata-rata ${r < 0 ? "−" : "+"}${Math.abs(r).toFixed(2)}R dengan fee MEXC`;
  return `${p.trades} trade memakai ${name}${avg}.${old}`;
}

/** Ukuran yang dikecilkan karena batas risiko gabungan (`reduced` di kejadian FILLED), atau kosong. */
export function reducedText(d) {
  if (!d) return "";
  return `Ukuran dikurangi, risiko ${d.risk_pct.toFixed(2)}% dari ${d.own_pct}%. Batas gabungan ${d.limit_pct}%`
    + (d.other_pct ? `, ${accountLabel(d.other)} sedang berisiko ${d.other_pct.toFixed(2)}%.` : ".");
}

/** Trade yang dibuka kode tanpa AI, keluar hanya lewat trailing stop. Sama dengan FOLLOW_CATEGORIES di bot/models.py. */
export const FOLLOW = ["SPIKE", "VOLUME"];

/** Pergeseran SL trade itu (tiap 5 menit): cukup terlihat sebagai garis SL, bukan titik dan baris satu-satu. */
export const isSpikeTrail = (e, t) => FOLLOW.includes(t.category) && e.kind === "SL_MOVED" && e.actor === "Trailing Stop";

/** Pergeseran yang berurutan jadi satu kejadian: SL pertama ke SL terakhir, dengan jumlahnya di `moves`. */
export function foldTrail(events, t) {
  const out = [];
  for (const e of events) {
    const last = out[out.length - 1];
    if (last && isSpikeTrail(e, t) && isSpikeTrail(last, t)) {
      out[out.length - 1] = { ...e, detail: { ...e.detail, old: last.detail.old }, moves: (last.moves || 1) + 1 };
    } else out.push(e);
  }
  return out;
}

/** Nomor halaman yang tampil, paling banyak 7; null berarti ada yang dilewati. */
export function pageNumbers(page, pages) {
  const range = (a, b) => Array.from({ length: b - a + 1 }, (_, i) => a + i);
  if (pages <= 7) return range(1, pages);
  if (page <= 4) return [...range(1, 5), null, pages];
  if (page >= pages - 3) return [1, null, ...range(pages - 4, pages)];
  return [1, null, page - 1, page, page + 1, null, pages];
}

/** Isi konfirmasi periode baru: posisi dan order yang akan berakhir, lalu apa yang dimulai lagi. */
export function periodSummary(state) {
  const open = Object.entries(state.positions).filter(([, t]) => t);
  const r = (v) => (v == null ? "" : `, sekarang ${v < 0 ? "\u2212" : "+"}${Math.abs(v).toFixed(2)}R`);
  const versions = [["AIP", state.planner], ["SPK", state.spike]].filter(([, x]) => x.version.trades)
    .map(([account, x]) => `${accountLabel(account)} masuk versi ${x.version.number + 1}`).join(", ");
  return [
    open.length ? "Posisi ditutup di harga live dan order yang menunggu dibatalkan:" : "Tidak ada posisi atau order yang terbuka.",
    ...open.map(([account, t]) => `${accountLabel(account)} ${t.side} #${t.id}${t.status === "PENDING" ? ", order menunggu" : r(t.unrealized_r)}`),
    `Saldo semua akun, Daily Brake, dan rencana AI mulai dari awal.${versions ? ` ${versions}.` : ""} Histori tetap tersimpan. Tidak bisa dibatalkan.`,
  ];
}
