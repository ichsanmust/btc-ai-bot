// Audit (spec 6.10): trade list + filters, trade chart with decision markers and stepped SL, decision trail,
// actual vs held, and the separate "Keputusan tanpa trade" list.
import { createCandleChart } from "/static/chart.js";
import { api, connectWs, el, fmtDuration, fmtNum, fmtPrice, fmtR, fmtWib, initShell, PALETTE } from "/static/shell.js";

const WIB_OFFSET = 7 * 3600;
const CLOSE_KINDS = ["SL", "TP", "TRAIL", "LIQUIDATION", "TIME", "AI_CLOSE"];
const ACTION_LABEL = {
  HOLD: "TAHAN", TIGHTEN_SL: "PERKETAT SL", PARTIAL_CLOSE: "TUTUP 50%", RELEASE_TP: "LEPAS TP",
  CLOSE_NOW: "TUTUP", NO_TRADE: "NO_TRADE", LONG: "LONG", SHORT: "SHORT",
};
const STATUS_LABEL = { PENDING: "menunggu Risk Guard", ACCEPTED: "diterima", REJECTED: "ditolak Risk Guard", FAILED: "gagal", NO_ACTION: "tanpa aksi" };
const ND_STATUS = { NO_ACTION: "NO_TRADE", REJECTED: "Ditolak", FAILED: "Gagal" };
const SHORT_TF_MAX = 12 * 3600;  // trades up to 12 hours get 5m candles, longer ones 15m

const $ = (id) => document.getElementById(id);
const now = () => Math.floor(Date.now() / 1000);
const chart = createCandleChart($("chart"), { step: 300 });
const view = { selected: null, token: 0 };

function sideSpan(side) {
  return el("span", { class: side === "LONG" ? "up" : "down", text: side });
}

function reasonOf(d) {
  return (d.parsed && d.parsed.reason) || "";
}

/** "YYYY-MM-DD" read as a WIB calendar date -> unix seconds of 00:00 WIB. */
function wibDate(value) {
  if (!value) return null;
  const [y, m, d] = value.split("-").map(Number);
  return Date.UTC(y, m - 1, d) / 1000 - WIB_OFFSET;
}

// ---- trade list ---------------------------------------------------------------------
function outcomeCell(t) {
  if (t.status === "CLOSED") return el("td", { class: "r c-r" }, fmtR(t.r_multiple, ""));
  return el("td", { class: "r c-r muted", text: t.status });
}

/** Enter / Space on a focused row does the same as a click (Space must not scroll the page). */
function onRowKey(ev, act) {
  if (ev.key === "Enter" || ev.key === " ") {
    ev.preventDefault();
    act();
  }
}

function tradeRow(t) {
  const open = () => selectTrade(t.id);
  return el("tr", { class: `pick${view.selected === t.id ? " sel" : ""}`, "data-id": t.id, tabindex: "0",
                    ...(view.selected === t.id ? { "aria-current": "true" } : {}), onclick: open, onkeydown: (ev) => onRowKey(ev, open) },
    el("td", { class: "c-time num", text: fmtWib(t.filled_ts || t.created_ts, true, true) }),
    el("td", { class: "c-acct", text: t.account }),
    el("td", { class: "c-side" }, sideSpan(t.side)),
    el("td", { class: "c-cat", text: t.category }),
    el("td", { class: "c-exit muted", "data-label": "Keluar", text: t.exit_reason || "—" }),
    outcomeCell(t));
}

async function loadTrades() {
  const f = $("trade-filters").elements;
  const q = new URLSearchParams({ limit: "500" });
  for (const k of ["account", "category", "outcome"]) if (f[k].value) q.set(k, f[k].value);
  const from = wibDate(f.from.value);
  const to = wibDate(f.to.value);
  if (from != null) q.set("start", from);
  if (to != null) q.set("end", to + 86400 - 1);
  const body = $("trades");
  try {
    const trades = await api(`/api/trades?${q}`);
    body.replaceChildren(...(trades.length ? trades.map(tradeRow)
      : [el("tr", {}, el("td", { colspan: 6, class: "muted", text: "Tidak ada trade untuk filter ini." }))]));
  } catch (e) {
    body.replaceChildren(el("tr", {}, el("td", { colspan: 6, class: "muted", text: e.message })));
  }
}

// ---- trade detail: chart ---------------------------------------------------------------
function span(t) {
  const start = t.filled_ts || t.created_ts;
  const active = t.status === "OPEN" || t.status === "PENDING";
  const end = t.closed_ts || (active ? now() : t.expires_ts || t.created_ts);
  return { start, end: Math.max(end, start) };
}

function decisionMarker(d) {
  if (d.agent !== "Position Manager") return null;
  const label = ACTION_LABEL[d.action] || d.action;
  return { time: d.ts, position: "aboveBar", shape: "square", color: PALETTE.text,
           text: d.status === "ACCEPTED" || d.action === "HOLD" ? label : `${label} (${STATUS_LABEL[d.status] || d.status})` };
}

function eventMarker(e, t) {
  if (e.kind === "FILLED") {
    const long = t.side === "LONG";
    return { time: e.ts, position: long ? "belowBar" : "aboveBar", shape: long ? "arrowUp" : "arrowDown",
             color: long ? PALETTE.up : PALETTE.down, text: `${t.side} ${fmtPrice(e.price)}` };
  }
  if (CLOSE_KINDS.includes(e.kind)) {
    const r = e.detail.r;
    const rText = r == null ? "" : ` ${r > 0 ? "+" : ""}${fmtNum(r, 2)}R`;
    return { time: e.ts, position: "inBar", shape: "circle", color: PALETTE.muted, text: `${e.kind}${rText}` };
  }
  return null;
}

/** SL as a staircase from fill to close; TP initial until released or closed. */
function levelLines(t, events, end) {
  const from = t.filled_ts || t.created_ts;
  const sl = [[from, t.sl_initial]];
  let tpEnd = end;
  for (const e of events) {
    if (e.kind === "SL_MOVED" && e.detail.new != null) sl.push([e.ts, e.detail.new]);
    if (e.kind === "TP_RELEASED") {
      if (e.detail.new_sl != null) sl.push([e.ts, e.detail.new_sl]);
      tpEnd = Math.min(tpEnd, e.ts);
    }
  }
  sl.push([end, sl[sl.length - 1][1]]);
  return [
    { points: sl, color: PALETTE.down, dashed: true },
    { points: [[from, t.tp_initial], [tpEnd, t.tp_initial]], color: PALETTE.up, dashed: true },
  ];
}

async function drawChart(detail, token) {
  const t = detail.trade;
  const { start, end } = span(t);
  const tf = end - start <= SHORT_TF_MAX ? "5m" : "15m";
  const step = tf === "5m" ? 300 : 900;
  const pad = Math.max(Math.round((end - start) * 0.25), 10 * step);
  const q = new URLSearchParams({ tf, start: start - pad, end: Math.min(now(), end + pad) });
  $("chart-note").textContent = `${tf} · waktu WIB`;
  let candles = [];
  try {
    candles = await api(`/api/candles?${q}`);
  } catch (e) {
    $("chart-note").textContent = `${tf} · ${e.message}`;
  }
  if (token !== view.token) return;
  chart.setCandles(candles, step);
  const markers = [...detail.decisions.map(decisionMarker), ...detail.events.map((e) => eventMarker(e, t))];
  chart.setMarkers(markers.filter(Boolean));
  const filled = t.fill_price != null;
  chart.setPriceLines({ entry: filled ? t.fill_price : t.entry_price });
  chart.setLines(filled ? levelLines(t, detail.events, end) : []);
}

// ---- trade detail: comparison and trail --------------------------------------------------
function cmpItem(label, value) {
  return el("span", {}, el("span", { class: "muted", text: `${label} ` }), value);
}

function renderCmp(t, cf) {
  const items = [];
  if (t.status === "CLOSED") {
    items.push(cmpItem("Aktual", fmtR(t.r_multiple)));
    const pnl = t.realized_pnl_usdt;
    items.push(cmpItem("PnL bersih", el("span", { class: `num ${pnl > 0 ? "up" : pnl < 0 ? "down" : ""}`, text: `${fmtNum(pnl, 2)} USDT` })));
    items.push(cmpItem("Fee + funding", el("span", { class: "num", text: `${fmtNum(t.fees_usdt + t.funding_usdt, 2)} USDT` })));
  } else {
    items.push(cmpItem("Status", el("span", { text: t.status })));
  }
  if (cf && cf.resolved) {
    items.push(cmpItem("Jika ditahan (SL/TP awal)", fmtR(cf.hold_r)));
    items.push(cmpItem("Selisih Position Manager", fmtR(cf.actual_r - cf.hold_r)));
  } else if (cf) {
    items.push(cmpItem("Jika ditahan", el("span", { class: "muted", text: "belum dihitung" })));
  } else if (t.account === "AI") {
    items.push(cmpItem("Jika ditahan", el("span", { class: "muted", text: "Position Manager tidak bertindak" })));
  }
  $("cmp").replaceChildren(...items);
}

function decisionText(d) {
  const p = d.parsed || {};
  const label = ACTION_LABEL[d.action] || d.action;
  if (d.agent === "Entry Agent" && (d.action === "LONG" || d.action === "SHORT")) {
    return `${label} ${fmtPrice(p.entry)} · SL ${fmtPrice(p.stop_loss)} · TP ${fmtPrice(p.take_profit)}`;
  }
  if (d.action === "TIGHTEN_SL" && p.new_stop_loss != null) return `${label} → ${fmtPrice(p.new_stop_loss)}`;
  if (d.action === "CLOSE_NOW" && p.reverse) return `${label} lalu balik ${p.reverse.action}`;
  return label;
}

function eventText(e) {
  const d = e.detail;
  switch (e.kind) {
    case "FILLED": return `fill ${fmtPrice(e.price)}`;
    case "SL_MOVED": return `SL ${fmtPrice(d.old)} → ${fmtPrice(d.new)}`;
    case "TP_RELEASED": return `lepas TP ${fmtPrice(d.old_tp)} · SL ${fmtPrice(d.old_sl)} → ${fmtPrice(d.new_sl)} · trailing aktif`;
    case "PARTIAL": return `tutup ${fmtNum(d.qty, 4)} BTC @ ${fmtPrice(e.price)}`;
    default:
      if (CLOSE_KINDS.includes(e.kind)) return `keluar ${e.kind} @ ${fmtPrice(e.price)}`;
      return e.price != null ? `${e.kind} @ ${fmtPrice(e.price)}` : e.kind;
  }
}

function traceRow(ts, who, main, extra = [], warn = false, tsKind = "") {
  const kindTitle = tsKind === "server" ? "jam server (keputusan AI)" : tsKind === "tick" ? "jam tick bursa" : "";
  const timeCell = el("div", { class: "trace-ts", title: `${fmtWib(ts, true, true)} WIB${kindTitle ? ` · ${kindTitle}` : ""}` },
    el("span", { class: "num muted", text: fmtWib(ts, false, true) }),
    tsKind ? el("span", { class: "ts-kind", text: tsKind }) : null);
  return el("div", { class: `trace-row${warn ? " warn" : ""}` },
    timeCell,
    el("div", { class: "txt" }, el("span", { class: "who", text: `${who} ` }), main, ...extra));
}

function decisionRow(d) {
  const meta = el("span", { class: "muted", text: ` · ${d.role} · ${d.trigger} · ` });
  const status = el("span", { class: "st", text: STATUS_LABEL[d.status] || d.status });
  const extra = [];
  if (reasonOf(d)) extra.push(el("div", { class: "reason", text: reasonOf(d) }));
  if (d.guard_reason) extra.push(el("div", { class: "reason", text: `Risk Guard: ${d.guard_reason}` }));
  return traceRow(d.ts, d.agent, el("span", {}, decisionText(d), meta, status), extra,
                  d.status === "REJECTED" || d.status === "FAILED", "server");
}

function eventRow(e) {
  const extra = [];
  if (CLOSE_KINDS.includes(e.kind) && e.detail.r != null) extra.push(" · ", fmtR(e.detail.r));
  return traceRow(e.ts, e.actor, el("span", { text: eventText(e) }), extra, false, "tick");
}

function renderTrace(detail) {
  const t = detail.trade;
  const decisionTs = new Map(detail.decisions.map((d) => [d.id, d.ts]));
  const rows = [
    ...detail.decisions.map((d) => ({ ts: d.ts, order: 0, node: decisionRow(d) })),
    ...detail.events.map((e) => {
      const parentTs = e.decision_id != null ? decisionTs.get(e.decision_id) : null;
      return { ts: parentTs != null ? Math.max(e.ts, parentTs) : e.ts, order: 1, node: eventRow(e) };
    }),
  ];
  if (!detail.decisions.length) {
    const text = `order ${t.order_type} ${t.side} ${fmtPrice(t.entry_price)} · SL ${fmtPrice(t.sl_initial)} · TP ${fmtPrice(t.tp_initial)}`;
    rows.push({ ts: t.created_ts, order: -1, node: traceRow(t.created_ts, t.account === "T1" ? "T1 Baseline" : t.account, text) });
  }
  rows.sort((a, b) => a.ts - b.ts || a.order - b.order);
  $("trace").replaceChildren(...rows.map((r) => r.node));
}

function renderHead(t) {
  const { start, end } = span(t);
  const closed = t.status === "CLOSED";
  $("detail-title").replaceChildren(sideSpan(t.side), ` · ${t.account} · ${t.category} · ${fmtWib(start, true)}`,
    closed ? ` → ${fmtWib(end, true)} (${fmtDuration(end - start)}) · ` : ` · ${t.status}`, closed ? fmtR(t.r_multiple) : "");
  $("detail-sub").textContent =
    `entry ${fmtPrice(t.fill_price ?? t.entry_price)} · SL awal ${fmtPrice(t.sl_initial)} · TP awal ${fmtPrice(t.tp_initial)}`;
}

async function selectTrade(id, scroll = true) {
  const token = ++view.token;
  view.selected = id;
  for (const tr of $("trades").querySelectorAll("tr[data-id]")) {
    const on = Number(tr.dataset.id) === id;
    tr.classList.toggle("sel", on);
    if (on) tr.setAttribute("aria-current", "true"); else tr.removeAttribute("aria-current");
  }
  history.replaceState(null, "", `#trade=${id}`);
  let detail;
  try {
    detail = await api(`/api/trades/${id}`);
  } catch (e) {
    if (token === view.token) $("trace").replaceChildren(el("div", { class: "empty", text: e.message }));
    return;
  }
  if (token !== view.token) return;
  renderHead(detail.trade);
  renderCmp(detail.trade, detail.counterfactual);
  renderTrace(detail);
  // Di bawah 1200px detail ada di bawah daftar: gulir ke sana. Di layar lebar dua kolom, tidak perlu.
  if (scroll && window.matchMedia("(max-width: 1199px)").matches) {
    $("detail-title").closest(".card").scrollIntoView({ behavior: "smooth", block: "start" });
  }
  await drawChart(detail, token);
}

// ---- decisions without a trade -------------------------------------------------------------
function ndRows(d) {
  const raw = el("tr", { class: "raw-row", hidden: true },
    el("td", { colspan: 7 }, el("pre", { class: "raw", text: d.raw_response || "(jawaban kosong)" })));
  const toggle = () => { raw.hidden = !raw.hidden; };
  const row = el("tr", { class: "pick", tabindex: "0", onclick: toggle, onkeydown: (ev) => onRowKey(ev, toggle) },
    el("td", { class: "c-time num", text: fmtWib(d.ts, true, true) }),
    el("td", { class: "c-role", text: d.role }),
    el("td", { class: "c-trig muted", text: d.trigger }),
    el("td", { class: "c-act", text: d.action }),
    el("td", { class: `c-status${d.status === "NO_ACTION" ? "" : " down"}`, text: ND_STATUS[d.status] || d.status }),
    el("td", { class: "c-reason txt" }, reasonOf(d) || "", d.guard_reason ? el("div", { class: "muted", text: `Risk Guard: ${d.guard_reason}` }) : null),
    el("td", { class: "r c-tok num muted", ...(d.prompt_tokens == null ? {} : { "data-label": "token" }), text: d.prompt_tokens == null ? "—" : String((d.prompt_tokens || 0) + (d.completion_tokens || 0)) }));
  return [row, raw];
}

async function loadNoTrade() {
  const f = $("nd-filters").elements;
  const q = new URLSearchParams({ no_trade: "true", limit: "500" });
  if (f.status.value) q.set("status", f.status.value);
  const body = $("nodecisions");
  try {
    const rows = (await api(`/api/decisions?${q}`)).filter((d) => !f.role.value || d.role === f.role.value);
    body.replaceChildren(...(rows.length ? rows.flatMap(ndRows)
      : [el("tr", {}, el("td", { colspan: 7, class: "muted", text: "Tidak ada keputusan untuk filter ini." }))]));
  } catch (e) {
    body.replaceChildren(el("tr", {}, el("td", { colspan: 7, class: "muted", text: e.message })));
  }
}

// ---- wiring ----------------------------------------------------------------------------------
function showView(name) {
  for (const b of $("view").querySelectorAll("button")) b.classList.toggle("on", b.dataset.view === name);
  $("pane-trades").hidden = name !== "trades";
  $("pane-nodecision").hidden = name !== "nodecision";
  if (name === "nodecision") loadNoTrade();
}

$("view").addEventListener("click", (ev) => {
  if (ev.target.dataset && ev.target.dataset.view) showView(ev.target.dataset.view);
});
$("trade-filters").addEventListener("change", loadTrades);
$("trade-filters").addEventListener("submit", (ev) => ev.preventDefault());
$("nd-filters").addEventListener("change", loadNoTrade);
$("nd-filters").addEventListener("submit", (ev) => ev.preventDefault());

async function main() {
  await initShell();
  connectWs(() => {});  // nav price and status only
  await loadTrades();
  const m = /^#trade=(\d+)$/.exec(location.hash);
  if (m) selectTrade(Number(m[1]), false);
}

main();
