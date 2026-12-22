// Performa (spec 6.10): period picker, cumulative R curve AI vs T1, stats table, managed vs held,
// progress toward the evaluation criteria, LLM cost.
import { createLineChart } from "/static/chart.js";
import { api, connectWs, el, fmtNum, fmtR, fmtWib, initShell, PALETTE } from "/static/shell.js";

const ACTION_LABEL = { CLOSE_NOW: "Tutup sekarang", PARTIAL_CLOSE: "Tutup 50%", TIGHTEN_SL: "Perketat SL", RELEASE_TP: "Lepas TP" };

const $ = (id) => document.getElementById(id);
const curve = createLineChart($("curve"));
const view = { periods: [], token: 0 };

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

function renderCurve(perf, key) {
  const start = periodStart(key);
  curve.setSeries([
    { points: withOrigin(perf.equity_curve.T1, start), color: PALETTE.muted, dashed: true },
    ...(perf.equity_curve.T1L ? [{ points: withOrigin(perf.equity_curve.T1L, start), color: PALETTE.accent, dashed: true }] : []),
    { points: withOrigin(perf.equity_curve.AI, start), color: PALETTE.text },
  ]);
}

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
    el("td", { class: "r", "data-label": "Avg R" }, has ? fmtR(s.avg_r, "") : "—"),
    el("td", { class: "r num", text: pf(s.pf), "data-label": "PF" }),
    el("td", { class: "r", "data-label": "Max DD R" }, has ? fmtR(s.max_dd_r, "") : "—"));
}

function expectedRow(e, label) {
  return el("tr", {},
    el("td", { class: "muted sub", text: label }),
    el("td", { class: "r num muted", text: `${fmtNum(e.trades_per_month, 1)}/bln`, "data-label": "Trade" }),
    el("td", { class: "r num muted", text: pct(e.win_rate), "data-label": "Win" }),
    el("td", { class: "r muted", text: "—", "data-label": "Total R" }),
    el("td", { class: "r", "data-label": "Avg R" }, fmtR(e.avg_r, "")),
    el("td", { class: "r num muted", text: pf(e.pf), "data-label": "PF" }),
    el("td", { class: "r muted", text: "—", "data-label": "Max DD R" }));
}

function renderStats(perf) {
  const st = perf.stats;
  $("stats").replaceChildren(el("table", { class: "table-blocks" },
    el("thead", {}, el("tr", {}, ["", "Trade", "Win", "Total R", "Avg R", "PF", "Max DD R"].map((h, i) =>
      el("th", { class: i ? "r" : "", text: h })))),
    el("tbody", {},
      groupRow("Akun AI · Entry Agent + Position Manager", 7),
      statRow("AI", st.AI),
      statRow("FIRST · entry biasa", st.AI_FIRST, true),
      statRow("REENTRY · masuk lagi setelah stop hunt", st.AI_REENTRY, true),
      statRow("FLIP · Position Manager balik arah", st.AI_FLIP, true),
      st.AI_BREAKOUT ? statRow("BREAKOUT · masuk saat harga meledak", st.AI_BREAKOUT, true) : null,
      groupRow("Tanpa AI · aturan tetap (pembanding)", 7),
      statRow("T1 Baseline", st.T1),
      expectedRow(perf.t1_expected, "T1 ekspektasi backtest"),
      st.T1L ? statRow("T1-LONG", st.T1L) : null,
      perf.t1l_expected ? expectedRow(perf.t1l_expected, "T1-LONG ekspektasi backtest") : null)));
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
  $("mvh").replaceChildren(el("table", { class: "table-blocks" },
    el("thead", {}, el("tr", {}, ["Tindakan", "Jumlah", "R aktual", "R jika ditahan", "Selisih"].map((h, i) =>
      el("th", { class: i ? "r" : "", text: h })))),
    el("tbody", {},
      Object.entries(ACTION_LABEL).map(([k, label]) => mvhRow(label, m.by_action[k], true)),
      mvhRow("Total", m.total))));
}

function progressBar(value, target) {
  const p = target ? Math.min(100, Math.max(0, (100 * value) / target)) : 0;
  return el("div", { class: "bar" }, el("i", { style: `width:${p.toFixed(1)}%` }));
}

function renderProgress(p) {
  const beats = p.beats_t1 == null ? "belum bisa dinilai" : p.beats_t1 ? "ya" : "belum";
  const box = $("progress");
  box.className = "sec-body";
  box.replaceChildren(
    kv([
      [`Trade AI (≥ ${p.target_trades})`, `${p.ai_trades} / ${p.target_trades}`],
      [`PF R AI (> ${fmtNum(p.target_pf, 1)})`, pf(p.ai_pf)],
      ["Lebih baik dari T1 (PF)", beats],
    ]),
    progressBar(p.ai_trades, p.target_trades));
}

function renderLlm(l) {
  const box = $("llm");
  box.className = "sec-body";
  box.replaceChildren(kv([
    ["Panggilan", fmtNum(l.calls, 0)],
    ["Token prompt", fmtNum(l.prompt_tokens, 0)],
    ["Token jawaban", fmtNum(l.completion_tokens, 0)],
    ["Token per trade AI closed", l.tokens_per_closed_trade == null ? "—" : fmtNum(l.tokens_per_closed_trade, 0)],
  ]));
}

// ---- loading ---------------------------------------------------------------------------
async function loadPeriods() {
  try {
    view.periods = await api("/api/periods");
  } catch (e) {
    console.warn("periods:", e.message);
    return;
  }
  const opts = view.periods.map((p, i) => el("option", { value: i === 0 ? "current" : String(p.id),
    text: `${i === 0 ? "Periode sekarang" : "Periode"} #${p.id} · sejak ${fmtWib(p.started_ts, true)}` }));
  $("period").replaceChildren(...opts, el("option", { value: "all", text: "Semua periode" }));
}

async function loadPerformance() {
  const key = $("period").value;
  const token = ++view.token;
  const loader = $("chart-loader");
  if (loader) loader.hidden = false;
  let perf;
  try {
    perf = await api(`/api/performance?period=${encodeURIComponent(key)}`);
  } catch (e) {
    if (token === view.token && loader) loader.hidden = true;
    $("stats").replaceChildren(el("div", { class: "empty", text: e.message }));
    return;
  }
  if (token !== view.token) return;
  renderCurve(perf, key);
  renderStats(perf);
  renderMvh(perf.manage_vs_hold);
  renderProgress(perf.progress);
  renderLlm(perf.llm);
  if (loader) loader.hidden = true;
}

$("period").addEventListener("change", loadPerformance);

async function main() {
  await initShell();
  connectWs(() => {});  // nav price and status only
  await loadPeriods();
  await loadPerformance();
}

main();
