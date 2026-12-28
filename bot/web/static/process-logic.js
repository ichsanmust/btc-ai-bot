// Logika murni halaman Proses, tanpa DOM, supaya bisa diuji dengan node (tests/test_process_js.py).
import { actionLabel, activityText } from "./labels.js";

export const MAX_ROWS = 50;
const PRICE_ROWS = 5;
const PAST_GAP_MS = 5000;

/**
 * Baris linimasa, terbaru dulu. Menit-menit harga yang tidak diselingi kejadian lain digabung jadi satu baris, dan
 * baris harga dibatasi sendiri, supaya tidak mendesak keluar kejadian dan pengecekan.
 */
export function timelineList(rows, prices) {
  const sorted = [...rows].sort((a, b) => b.ts - a.ts);
  const groups = [];
  let at = 0;  // kejadian yang lebih baru daripada menit harga yang sedang dilihat
  let open = null;
  for (const p of [...prices].sort((a, b) => b.ts - a.ts)) {
    while (at < sorted.length && sorted[at].ts > p.ts) {
      at += 1;
      open = null;
    }
    if (!open) {
      if (groups.length === PRICE_ROWS) break;
      open = { ts: p.ts, count: 0 };
      groups.push(open);
    }
    open.count += p.count;
    open.key = `p${p.minute}`;  // menit tertua: tetap saat menit baru ikut bergabung
  }
  const priceRows = groups.map((g) => ({ key: g.key, ts: g.ts, tone: "price", title: `${g.count} harga diterima`, sub: "" }));
  return [...sorted, ...priceRows].sort((a, b) => b.ts - a.ts).slice(0, MAX_ROWS);
}

/** Menandai apakah pesan run atau tahap datang selagi sebuah pengambilan data berjalan. */
export function messageTracker() {
  let count = 0;
  return {
    note() { count += 1; },
    since() {
      const at = count;
      return () => count !== at;
    },
  };
}

/** Jawaban yang disusul pesan bisa berisi run lama: run yang sekarang dipertahankan. */
export const pickRun = (current, fetched, overtaken) => (overtaken && current ? current : fetched);

/** Ambil ulang karena jadwalnya sudah lewat: berjarak, tidak selagi tersembunyi atau masih ada yang berjalan. */
export const mayRefetchPast = ({ now, fetchedAt, hidden, inFlight }) =>
  !hidden && !inFlight && now - fetchedAt >= PAST_GAP_MS;

/**
 * Pengecekan yang sama bisa datang dua kali sesudah server restart: dari pesan langsung, lalu disusun dari database
 * dengan waktu keputusan AI.
 */
function sameCheck(a, b) {
  if (a.account !== b.account || a.kind !== b.kind || a.trigger !== b.trigger || !a.from_db === !b.from_db) return false;
  const [db, live] = a.from_db ? [a, b] : [b, a];
  return db.started_ts >= live.started_ts - 5 && db.started_ts <= live.ended_ts + 60;
}

/** Simpan run yang sudah selesai untuk linimasa; yang dari pesan langsung lebih lengkap, jadi itu yang dipertahankan. */
export function rememberRun(runs, run, max = 10) {
  if (!run || run.ended_ts == null) return;
  for (const [key, other] of runs) {
    if (!sameCheck(run, other)) continue;
    if (run.from_db) return;
    runs.delete(key);
  }
  runs.set(`${run.account || "AI"}|${run.kind}|${run.started_ts}`, run);
  while (runs.size > max) runs.delete(runs.keys().next().value);
}

// Sama dengan TRIGGER_LABEL di bot/web/process.py.
export const TRIGGER_LABEL = { HOUR_CLOSE: "cek per jam", EMERGENCY_MOVE: "harga berbalik cepat",
  EMERGENCY_VOLUME: "volume melonjak", EMERGENCY_NEAR_SL: "dekat stop loss", STOP_HUNT: "re-entry setelah stop loss",
  M15_CLOSE: "cek tiap 15 menit", PLAN_MOVE: "harga bergerak jauh dari rencana", PLAN_START: "rencana pertama" };
// Hanya kata kode yang utuh: "ADDED" atau "KEEPER" bukan kode.
const CODES = new RegExp("\\b(NO_TRADE|HOLD|TIGHTEN_SL|PARTIAL_CLOSE|RELEASE_TP|CLOSE_NOW|REPLACE|KEEP|NONE|ADD"
  + "|HOUR_CLOSE|EMERGENCY_[A-Z_]+|STOP_HUNT|M15_CLOSE|PLAN_MOVE|PLAN_START)\\b", "g");

/** Berhenti yang wajar: AI memilih tidak masuk atau tidak melihat peluang, atau tren tidak searah. Bukan error dan
 *  bukan penolakan. */
export const isCalmStop = (stage) => stage.state === "stop"
  && ((stage.id === "entry" && stage.text === "NO_TRADE") || (stage.id === "plan" && stage.text === "NONE") || (stage.id === "trend" && /tidak searah/.test(stage.text)));

/** Teks dari server tanpa kode mentah; kata-kata aksinya sama dengan Dashboard dan Audit (labels.js). */
export function plain(text) {
  if (actionLabel(text) !== text) return actionLabel(text);
  return activityText(text).replace(CODES, (code) => TRIGGER_LABEL[code] || actionLabel(code));
}
