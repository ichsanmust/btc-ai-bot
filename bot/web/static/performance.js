// Performa (spec 6.10): period picker, cumulative R curve AI vs T1, stats table, managed vs held,
// report of each AI account, LLM cost.
import { createLineChart } from "/static/chart.js";
import { accountLabel, decisionVerdict, moveResult, newPromptNote, reportVerdict } from "/static/labels.js";
import { api, connectWs, el, fmtNum, fmtR, fmtWib, initShell, PALETTE } from "/static/shell.js";

const ACTION_LABEL = { CLOSE_NOW: "Tutup sekarang", PARTIAL_CLOSE: "Tutup 50%", TIGHTEN_SL: "Perketat SL", RELEASE_TP: "Lepas TP", ADD: "Tambah posisi" };
const ACCOUNT_KEY = "btcbot.account";  // sama dengan Dashboard dan Proses

const $ = (id) => document.getElementById(id);
const curve = createLineChart($("curve"));
const view = { periods: [], token: 0, mode: "r", perf: null, equity: null, key: "current", version: null,
  account: ["AIP", "SPK"].find((a) => a === localStorage.getItem(ACCOUNT_KEY)) ?? "AI" };

function kv(rows) {
  return el("div", { class: "kv" }, rows.flatMap(([k, v]) => [
    el("span", { class: "k", text: k }),
    el("span", { class: "v num" }, v),
  ]));
}

function pct(v) {
  return v == null ? "—" : `${fmtNum(v, 1)}%`;
}

function pf(v) {
  return v == null ? "—" : fmtNum(v, 2);
}

// ---- curve -----------------------------------------------------------------------------
function withOrigin(points, startTs) {
  if (!points.length) return points;
  const origin = startTs != null && startTs < points[0][0] ? startTs : points[0][0] - 1;
  return [[origin, 0], ...points];
}

function periodStart(key) {
  if (key === "all") return null;
  const p = key === "current" ? view.periods[0] : view.periods.find((x) => String(x.id) === key);
  return p ? p.started_ts : null;
}

/** Kurva R per trade selesai, atau saldo per jam (termasuk posisi terbuka). Tanpa data: satu kalimat, bukan chart kosong. */
function renderCurve() {
  const balance = view.mode === "balance";
  const data = balance ? view.equity : view.perf && view.perf.equity_curve;
  const failed = balance && view.equity === false;
  const start = periodStart(view.key);
  const line = (points) => (balance ? points || [] : withOrigin(points || [], start));
  const empty = !data || ["AI", "AIP", "SPK", "T1", "T1L"].every((k) => !(data[k] || []).length);
  $("curve-wrap").hidden = empty;
  $("curve-legend").hidden = empty;
  $("curve-empty").hidden = !empty;
  $("curve-empty").textContent = failed ? "Gagal memuat saldo. Pilih periode lagi untuk mencoba ulang."
    : balance ? "Belum ada catatan saldo di periode ini. Saldo dicatat setiap jam."
      : "Belum ada trade selesai di periode ini. Kurva muncul setelah trade pertama ditutup.";
  $("curve-title").textContent = balance ? "Saldo per akun" : "Kurva R kumulatif";
  $("curve-unit").textContent = balance ? "USDT, termasuk posisi terbuka, waktu WIB" : "R bersih (fee + funding), waktu WIB";
  if (empty) return;
  curve.setSeries([
    { points: line(data.T1), color: PALETTE.muted, dashed: true },
    { points: line(data.T1L), color: PALETTE.manage, dashed: true },
    { points: line(data.SPK), color: PALETTE.orbitPlan },
    { points: line(data.AIP), color: PALETTE.orbitVolume },
    { points: line(data.AI), color: PALETTE.text },
  ], balance ? " USDT" : "R");
}

$("curve-mode").addEventListener("click", (ev) => {
  const mode = ev.target.dataset && ev.target.dataset.mode;
  if (!mode || mode === view.mode) return;
  view.mode = mode;
  for (const b of $("curve-mode").children) {
    b.classList.toggle("on", b.dataset.mode === mode);
    b.setAttribute("aria-pressed", String(b.dataset.mode === mode));
  }
  renderCurve();
});

// ---- tables ----------------------------------------------------------------------------
function groupRow(label, cols) {
  return el("tr", { class: "group-row" }, el("td", { colspan: String(cols), text: label }));
}

function statRow(label, s, muted = false) {
  const has = s.trades > 0;
  return el("tr", {},
    el("td", { class: muted ? "muted sub" : "", text: label }),
    el("td", { class: "r num", text: String(s.trades), "data-label": "Trade" }),
    el("td", { class: "r num", text: has ? pct(s.win_rate) : "—", "data-label": "Win" }),
    el("td", { class: muted ? "r" : "r big-r", "data-label": "Total R" }, has ? fmtR(s.total_r, "") : "—"),
    el("td", { class: "r", "data-label": "Rata-rata R" }, has ? fmtR(s.avg_r, "") : "—"),
    el("td", { class: "r num", text: pf(s.pf), "data-label": "PF" }),
    el("td", { class: "r", "data-label": "Turun terbesar (R)" }, has ? fmtR(s.max_dd_r, "") : "—"));
}

function expectedRow(e, label) {
  return el("tr", {},
    el("td", { class: "muted sub", text: label }),
    el("td", { class: "r num muted", text: `${fmtNum(e.trades_per_month, 1)}/bln`, "data-label": "Trade" }),
    el("td", { class: "r num muted", text: pct(e.win_rate), "data-label": "Win" }),
    el("td", { class: "r muted", text: "—", "data-label": "Total R" }),
    el("td", { class: "r", "data-label": "Rata-rata R" }, fmtR(e.avg_r, "")),
    el("td", { class: "r num muted", text: pf(e.pf), "data-label": "PF" }),
    el("td", { class: "r muted", text: "—", "data-label": "Turun terbesar (R)" }));
}

function renderStats(perf) {
  const st = perf.stats;
  const mexc = (label, s) => el("div", { class: "cmp-item" }, el("span", { class: "cmp-k", text: label }),
    el("span", { class: "cmp-v" }, s && s.avg_r_mexc != null ? fmtR(s.avg_r_mexc, "") : "—"));
  $("stats").replaceChildren(el("table", { class: "table-cols" },
    el("thead", {}, el("tr", {}, ["", "Trade", "Win", "Total R", "Rata-rata R", "PF", "Turun terbesar (R)"].map((h, i) =>
      el("th", { class: i ? "r" : "", text: h })))),
    el("tbody", {},
      groupRow("Akun AI (Entry Agent + Position Manager)", 7),
      statRow("AI", st.AI),
      statRow("Entry pertama", st.AI_FIRST, true),
      statRow("Entry ulang, setelah kena SL lalu harga pulih", st.AI_REENTRY, true),
      st.AIP ? groupRow("Akun AI Perencana (skenario, lalu konfirmasi 15 menit)", 7) : null,
      st.AIP ? statRow("AI Perencana", st.AIP) : null,
      st.SPK ? groupRow("Akun Lonjakan (tanpa AI, keluar lewat trailing stop)", 7) : null,
      st.SPK ? statRow("Lonjakan", st.SPK) : null,
      groupRow("Tanpa AI, aturan tetap (pembanding)", 7),
      statRow("T1 Baseline", st.T1),
      expectedRow(perf.t1_expected, "T1 ekspektasi backtest"),
      st.T1L ? statRow("T1-LONG", st.T1L) : null,
      perf.t1l_expected ? expectedRow(perf.t1l_expected, "T1-LONG ekspektasi backtest") : null)),
    el("div", { class: "cmp" },
      mexc("R per trade AI, fee API MEXC", st.AI),
      mexc("R per trade AI Perencana, fee API MEXC", st.AIP),
      mexc("R per trade Lonjakan, fee API MEXC", st.SPK)),
    el("p", { class: "note sec-body", text: "Rata-rata R bila trade yang sama kena fee order lewat API MEXC (maker 0,06%, taker 0,08%). Angka lain di halaman ini memakai fee simulasi dari Setting." }));
}

function mvhRow(label, d, muted = false) {
  const has = d.trades > 0;
  return el("tr", {},
    el("td", { class: muted ? "muted" : "", text: label }),
    el("td", { class: "r num", text: String(d.trades), "data-label": "Jumlah" }),
    el("td", { class: "r", "data-label": "R aktual" }, has ? fmtR(d.actual_r, "") : "—"),
    el("td", { class: "r", "data-label": "R jika ditahan" }, has ? fmtR(d.hold_r, "") : "—"),
    el("td", { class: "r", "data-label": "Selisih" }, has ? fmtR(d.delta_r, "") : "—"));
}

function renderMvh(m) {
  $("mvh").replaceChildren(el("table", { class: "table-cols cols-4" },
    el("thead", {}, el("tr", {}, ["Tindakan", "Jumlah", "R aktual", "R jika ditahan", "Selisih"].map((h, i) =>
      el("th", { class: i ? "r" : "", text: h })))),
    el("tbody", {},
      Object.entries(ACTION_LABEL).filter(([k]) => m.by_action[k]).map(([k, label]) => mvhRow(label, m.by_action[k], true)),
      mvhRow("Total", m.total))));
}

function progressBar(value, target) {
  const p = target ? Math.min(100, Math.max(0, (100 * value) / target)) : 0;
  return el("div", { class: "bar" }, el("i", { style: `width:${p.toFixed(1)}%` }));
}

/** Rapor akun yang dipilih. T1 dan T1-LONG tidak ikut menentukan, hanya pembanding di tabel Statistik. */
function renderReport(r, planner) {
  const enough = r.trades >= r.target_trades;
  const notes = [];
  if (planner) {
    notes.push("Layak dilanjutkan bila rata-rata R dengan fee MEXC di atas 0 dan lebih baik dari akun AI.");
  } else {
    notes.push("Layak dilanjutkan bila rata-rata R dengan fee MEXC di atas 0.");
  }
  if (r.new_prompt && r.trades) notes.push(newPromptNote(r.new_prompt, r.trades));
  if (r.before_fix) notes.push(`${r.before_fix} trade selesai sebelum perbaikan TP/SL 29 Des 2026, hasilnya bisa sedikit meleset.`);
  if (r.mexc_trades < r.trades) notes.push(`Rata-rata R dihitung dari ${r.mexc_trades} trade yang catatannya lengkap.`);
  const box = $("report");
  box.className = "sec-body report";
  box.replaceChildren(
    el("p", { class: "report-verdict", text: reportVerdict(r) }),
    enough ? null : progressBar(r.trades, r.target_trades),
    kv([
      [planner ? "Trade skenario selesai" : "Trade selesai", `${r.trades} / ${r.target_trades}`],
      ["Rata-rata R, fee MEXC", fmtR(r.avg_r_mexc)],
      planner ? ["Akun AI di tanggal yang sama", r.peer_trades ? fmtR(r.peer_avg_r_mexc) : "belum ada trade"] : null,
      ["Total R", r.trades ? fmtR(r.total_r) : "—"],
      ["Turun terbesar", r.trades ? fmtR(r.max_dd_r) : "—"],
    ].filter(Boolean)),
    ...notes.map((text) => el("p", { class: "note", text })));
}

/** Rapor Lonjakan: ikut lonjakan dan ikut tembus volume dinilai terpisah. Tanpa AI, jadi tanpa kesimpulan layak. */
function renderSpikeReport(r) {
  const avg = (k) => (k.trades ? el("span", {}, `${k.trades} trade, `, k.avg_r_mexc == null ? "\u2014" : fmtR(k.avg_r_mexc)) : "belum ada trade");
  const enough = r.trades >= r.target_trades;
  const box = $("report");
  box.className = "sec-body report";
  box.replaceChildren(
    el("p", { class: "report-verdict", text: enough ? `${r.trades} trade selesai, sudah cukup untuk dievaluasi`
      : `Belum bisa dinilai, baru ${r.trades} dari ${r.target_trades} trade` }),
    ...(enough ? [] : [progressBar(r.trades, r.target_trades)]),
    kv([
      ["Ikut lonjakan, rata-rata R fee MEXC", avg(r.spike)],
      ["Ikut tembus volume, rata-rata R fee MEXC", avg(r.volume)],
      ["Total R", r.trades ? fmtR(r.total_r) : "\u2014"],
      ["Turun terbesar", r.trades ? fmtR(r.max_dd_r) : "\u2014"],
    ]),
    el("p", { class: "note", text: "Akun ini tidak memakai AI, jadi tidak ada biaya LLM dan Position Manager." }));
}

/** Satu baris per versi akun yang dipilih, terbaru di atas. Trade ikut versi yang berjalan saat trade itu dibuka. */
function renderVersions(versions) {
  $("versions").replaceChildren(el("table", { class: "table-cols cols-4" },
    el("thead", {}, el("tr", {}, ["Versi", "Trade", "Menang", "Total R", "Rata-rata R"].map((h, i) =>
      el("th", { class: i ? "r" : "", text: h })))),
    el("tbody", {}, versions.map((v) => el("tr", {},
      el("td", { text: `Versi ${v.number}${v.started_ts ? `, sejak ${fmtWib(v.started_ts, true)}` : ""}` }),
      el("td", { class: "r num", text: String(v.trades), "data-label": "Trade" }),
      el("td", { class: "r num", text: v.trades ? pct(v.win_rate) : "\u2014", "data-label": "Menang" }),
      el("td", { class: "r", "data-label": "Total R" }, v.trades ? fmtR(v.total_r, "") : "\u2014"),
      el("td", { class: "r", "data-label": "Rata-rata R" }, v.avg_r_mexc == null ? "\u2014" : fmtR(v.avg_r_mexc, "")))))));
}

/** Daftar rally dan crash, terbaru di atas. */
function movesList(d) {
  return d.moves.length ? el("ul", { class: "moves" }, d.moves.map((m) => el("li", {},
    el("span", { class: "muted num mv-ts", text: fmtWib(m.ts, true) }),
    el("span", { class: "mv-move" }, m.side === "LONG" ? "Rally " : "Crash ", el("span", { class: "num", text: `${m.pct > 0 ? "+" : ""}${pct(m.pct)}` })),
    el("span", { class: "mv-result" }, moveResult(m), m.r == null ? null : [" ", fmtR(m.r)]))))
    : el("p", { class: "note", text: "Belum ada gerak besar di versi ini. Gerak baru muncul 4 jam setelah terdeteksi." });
}

/** Rally dan crash dari sisi akun Lonjakan: hanya posisi dan sinyal akun itu sendiri. */
function renderFollowedMoves(d) {
  $("decisions").replaceChildren(
    el("p", { class: "report-verdict", text: d.moves_total ? `Tertangkap ${d.moves_caught} dari ${d.moves_total}` : "Belum ada yang dinilai" }),
    movesList(d),
    el("p", { class: "note", text: "Gerak minimal 4% dalam 24 jam, atau lonjakan 1 jam. Dihitung sejak akun ini dinyalakan." }));
}

/** Rapor keputusan AI Perencana: skenario yang masuk, yang dibuang, dan pembanding tanpa AI, lalu rally dan crash. */
function renderDecisions(d) {
  const row = (label, g) => el("tr", {},
    el("td", { text: label }),
    el("td", { class: "r num", text: String(g.trades), "data-label": "Jumlah" }),
    el("td", { class: "r num", text: g.trades ? pct(g.win_rate) : "—", "data-label": "Menang" }),
    el("td", { class: "r", "data-label": "Rata-rata R" }, fmtR(g.avg_r, "")));
  const notes = ["Semua diukur dengan SL dan TP awal, tanpa Position Manager, dengan fee API MEXC."];
  if (d.no_entry) notes.push(`${d.no_entry} skenario tidak jadi masuk, jadi tidak dihitung.`);
  if (d.waiting) notes.push(`${d.waiting} skenario masih menunggu hasil.`);
  $("decisions").replaceChildren(
    el("p", { class: "report-verdict", text: decisionVerdict(d) }),
    el("table", { class: "table-cols cols-3" },
      el("thead", {}, el("tr", {}, ["Skenario", "Jumlah", "Menang", "Rata-rata R"].map((h, i) => el("th", { class: i ? "r" : "", text: h })))),
      el("tbody", {}, row("Yang masuk", d.groups.ENTERED), row("Ditolak atau batal", d.groups.SKIPPED), row("Pembanding tanpa AI", d.groups.BASELINE))),
    ...notes.map((text) => el("p", { class: "note", text })),
    el("h4", { text: d.moves_total ? `Rally dan crash, tertangkap ${d.moves_caught} dari ${d.moves_total}` : "Rally dan crash" }),
    movesList(d));
}

/** Pilihan versi, terbaru di atas dan terpilih sejak awal. Tersembunyi selama baru ada satu versi. */
function renderDecisionVersions(reports, spike) {
  const shown = reports.find((d) => d.version === view.version) ?? reports[0];
  const pick = $("decisions-version");
  pick.replaceChildren(...reports.map((d) => el("option", { value: String(d.version),
    text: `Versi ${d.version}, sejak ${d.since ? fmtWib(d.since, true) : "awal"}` })));
  pick.value = String(shown.version);
  pick.hidden = reports.length < 2;
  $("decisions-title").textContent = spike ? "Rally dan crash" : "Rapor keputusan";
  $("decisions-note").textContent = [spike ? "" : "simulasi", reports.length < 2 ? "sejak akun dibuat" : ""].filter(Boolean).join(", ");
  pick.setAttribute("aria-label", `Versi ${accountLabel(view.account)}`);
  (spike ? renderFollowedMoves : renderDecisions)(shown);
}

function renderLlm(l) {
  const box = $("llm");
  box.className = "sec-body";
  box.replaceChildren(kv([
    ["Panggilan", fmtNum(l.calls, 0)],
    ["Token prompt", fmtNum(l.prompt_tokens, 0)],
    ["Token jawaban", fmtNum(l.completion_tokens, 0)],
    ["Token per trade selesai", l.tokens_per_closed_trade == null ? "—" : fmtNum(l.tokens_per_closed_trade, 0)],
  ]));
}

const versionNote = (r) => (!r ? "" : r.since ? `versi ${r.version}, sejak ${fmtWib(r.since, true)}` : "sejak akun dibuat");

/** Kartu rincian untuk akun yang dipilih. */
function renderAccount() {
  const planner = view.account === "AIP";
  for (const b of $("acct").children) {
    b.classList.toggle("on", b.dataset.account === view.account);
    b.setAttribute("aria-pressed", String(b.dataset.account === view.account));
  }
  $("report-title").textContent = `Rapor ${accountLabel(view.account)}`;
  const spike = view.account === "SPK";
  const own = planner ? view.perf?.planner.report : spike ? view.perf?.spike.report : null;
  $("report-note").textContent = planner || spike ? versionNote(own) : "periode yang dipilih";
  $("account-cards").classList.toggle("only-report", spike);
  $("llm-card").hidden = $("mvh-card").hidden = spike;
  $("decisions-card").hidden = !(planner || spike) || !view.perf;
  $("versions-card").hidden = !(own?.versions.length > 1);
  if (!view.perf) return;
  if (own) renderVersions(own.versions);
  if (spike) {
    renderDecisionVersions(view.perf.spike.moves, true);
    return renderSpikeReport(own);
  }
  if (planner) renderDecisionVersions(view.perf.planner.decisions);
  const d = planner ? view.perf.planner : view.perf;
  renderMvh(d.manage_vs_hold);
  renderReport(d.report, planner);
  renderLlm(d.llm);
}

$("acct").addEventListener("click", (ev) => {
  const btn = ev.target.closest("button[data-account]");
  if (!btn || btn.dataset.account === view.account) return;
  view.account = btn.dataset.account;
  view.version = null;  // nomor versi tiap akun berbeda
  localStorage.setItem(ACCOUNT_KEY, view.account);
  renderAccount();
});
$("decisions-version").addEventListener("change", (ev) => {
  view.version = Number(ev.target.value);
  renderDecisionVersions(view.perf.planner.decisions);
});
renderAccount();

// ---- loading ---------------------------------------------------------------------------
async function loadPeriods() {
  try {
    view.periods = await api("/api/periods");
  } catch (e) {
    console.warn("periods:", e.message);
    return;
  }
  const opts = view.periods.map((p, i) => el("option", { value: i === 0 ? "current" : String(p.id),
    text: `${i === 0 ? "Periode sekarang" : "Periode"} #${p.id}, sejak ${fmtWib(p.started_ts, true)}` }));
  $("period").replaceChildren(...opts, el("option", { value: "all", text: "Semua periode" }));
}

/** `periods`: daftar periode yang masih diambil; isinya tidak menunggu daftar itu, kurvanya butuh awal periode. */
async function loadPerformance(periods = null) {
  const key = $("period").value;
  const token = ++view.token;
  const loader = $("chart-loader");
  if (loader) loader.hidden = false;
  let perf;
  try {
    let equity;
    [perf, equity] = await Promise.all([api(`/api/performance?period=${encodeURIComponent(key)}`),
      api(`/api/equity?period=${encodeURIComponent(key)}`).catch(() => false), periods]);
    if (token !== view.token) return;
    Object.assign(view, { perf, equity, key });
  } catch (e) {
    if (token === view.token && loader) loader.hidden = true;
    $("stats").replaceChildren(el("div", { class: "empty", text: e.message }));
    return;
  }
  if (token !== view.token) return;
  renderCurve();
  renderStats(perf);
  renderAccount();
  if (loader) loader.hidden = true;
}

$("period").addEventListener("change", () => loadPerformance());

async function main() {
  initShell();  // menu dan harga menyusul sendiri
  connectWs(() => {});  // nav price and status only
  await loadPerformance(loadPeriods());
}

main();
