// Kalimat biasa untuk kode aksi AI dan kejadian trade (dipakai di Dashboard dan Audit).
const LABEL = {
  LONG: "Buka LONG", SHORT: "Buka SHORT", NO_TRADE: "Tidak masuk posisi",
  HOLD: "Tahan posisi", TIGHTEN_SL: "Perketat SL", PARTIAL_CLOSE: "Tutup 50%", RELEASE_TP: "Lepas TP", CLOSE_NOW: "Tutup posisi",
  PENDING: "Order dipasang", FILLED: "Posisi terisi", EXPIRED: "Order kedaluwarsa", CANCELLED: "Order dibatalkan",
  SL_MOVED: "SL dipindah", TP_RELEASED: "TP dilepas, trailing stop aktif", PARTIAL: "Sebagian posisi ditutup",
  SL: "Keluar, kena SL", TP: "Keluar, kena TP", TRAIL: "Keluar, kena trailing stop", LIQUIDATION: "Terlikuidasi",
  TIME: "Keluar, batas waktu habis", AI_CLOSE: "Ditutup AI",
};

// Versi pendek untuk badge "Keluar" di tabel Audit.
const EXIT = { SL: "Kena SL", TP: "Kena TP", TRAIL: "Trailing stop", LIQUIDATION: "Likuidasi", TIME: "Batas waktu", AI_CLOSE: "Ditutup AI" };

export function exitLabel(code) {
  return EXIT[code] || code;
}

export function actionLabel(code) {
  return LABEL[code] || code;
}

/** "TIGHTEN_SL - alasan" atau "FILLED @ 95110.3" dari server jadi kalimat; teks lain (pesan Telegram) apa adanya. */
export function activityText(text) {
  const m = /^([A-Z][A-Z_]*)(?: - ([\s\S]+)| @ ([\d.]+))?$/.exec(text || "");
  if (!m || !LABEL[m[1]]) return text;
  if (m[3]) return `${LABEL[m[1]]} di ${Number(m[3]).toLocaleString("en-US", { minimumFractionDigits: 1 })}`;
  return m[2] ? `${LABEL[m[1]]}. ${m[2]}` : LABEL[m[1]];
}
