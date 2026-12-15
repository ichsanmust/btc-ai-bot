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
const GUARD_REASON = {
  invalid_number: "angka harga atau indikator tidak valid",
  sl_wrong_side: "posisi SL berada di sisi yang salah terhadap entry",
  tp_wrong_side: "posisi TP berada di sisi yang salah terhadap entry",
  limit_wrong_side: "harga limit tidak di sisi pullback terhadap harga sekarang",
  sl_too_close: "jarak SL terlalu dekat (< 0.5× ATR 1h)",
  sl_too_far: "jarak SL terlalu lebar (> 3× ATR 1h)",
  rr_too_low: "rasio R:R di bawah batas minimum setting",
  leverage_impossible: "leverage melebihi batas atau terlalu dekat likuidasi",
  not_tighter: "SL baru tidak lebih ketat dari SL sekarang (tidak boleh melebar)",
  wrong_side: "SL baru melewati harga sekarang (salah sisi)",
  too_close_to_price: "SL baru terlalu dekat dengan harga sekarang (< 0.3× ATR 1h)",
  bep_zone: "area BEP — pada cek rutin, SL baru harus mengunci profit > +0.25R",
  already_released: "TP sudah dilepas sebelumnya (trailing stop sudah aktif)",
  not_enough_profit: "profit berjalan belum mencapai +1.5R untuk melepas TP",
  partial_done: "tutup 50% hanya boleh sekali per posisi",
  trade_closed: "posisi sudah tertutup sebelum aksi dijalankan",
  max_entries: "batas maksimal entry harian sudah tercapai",
  losing_streak: "batas rugi berturut-turut sudah tercapai",
  daily_loss: "batas rugi harian sudah tercapai",
  sl_cooldown: "masih dalam masa cooldown setelah kena SL",
  bot_disabled: "bot sedang dinonaktifkan di Setting",
  atr_unavailable: "data ATR 1h belum tersedia",
  trade_active: "masih ada posisi atau order aktif",
};

function fmtGuardReason(raw) {
  if (!raw) return "";
  if (raw.startsWith("reverse: ")) {
    const inner = raw.slice(9);
    const desc = GUARD_REASON[inner];
    return desc ? `Balik arah ditolak: ${desc} (${inner})` : raw;
  }
  const desc = GUARD_REASON[raw];
  return desc ? `${desc} (${raw})` : raw;
}
const SHORT_TF_MAX = 12 * 3600;  // trades up to 12 hours default to 5m candles, longer ones 15m
const STEP = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400 };

const $ = (id) => document.getElementById(id);
const now = () => Math.floor(Date.now() / 1000);
const chart = createCandleChart($("chart"), { step: 300 });
const view = { selected: null, token: 0, tf: null, detail: null };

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

function decisionDot(d) {
  if (d.agent !== "Position Manager") return null;
  const label = ACTION_LABEL[d.action] || d.action;
  const st = STATUS_LABEL[d.status] || d.status;
  const p = d.parsed || {};
  const price = p.new_stop_loss ?? p.price ?? null;
  return {
    time: d.ts, price, kind: "manage",
    who: d.agent, timeText: `${fmtWib(d.ts, true, true)} WIB`,
    title: `${decisionText(d)} · ${d.trigger} · ${st}`,
    tone: d.status === "REJECTED" || d.status === "FAILED" ? "down" : "",
    body: reasonOf(d) || (d.guard_reason ? `Risk Guard: ${fmtGuardReason(d.guard_reason)}` : ""),
  };
}

function eventDot(e, t) {
  if (e.kind === "FILLED") {
    return {
      time: e.ts, price: e.price ?? t.fill_price ?? t.entry_price, kind: "entry",
      who: e.actor, timeText: `${fmtWib(e.ts, true, true)} WIB`,
      title: `Entry ${t.side} @ ${fmtPrice(e.price ?? t.fill_price)}`,
      tone: t.side === "LONG" ? "up" : "down",
      body: t.ai_reason || `SL ${fmtPrice(t.sl_initial)} · TP ${fmtPrice(t.tp_initial)}`,
    };
  }
  if (CLOSE_KINDS.includes(e.kind)) {
    const r = e.detail.r;
    const rText = r == null ? "" : ` · ${r > 0 ? "+" : ""}${fmtNum(r, 2)}R`;
    const kind = r == null ? "exit" : r >= 0 ? "exit-up" : "exit-down";
    return {
      time: e.ts, price: e.price, kind,
      who: e.actor, timeText: `${fmtWib(e.ts, true, true)} WIB`,
      title: `Keluar ${e.kind} @ ${fmtPrice(e.price)}${rText}`,
      tone: r == null ? "" : r > 0 ? "up" : r < 0 ? "down" : "",
      body: "",
    };
  }
  if (e.kind === "PARTIAL" || e.kind === "SL_MOVED" || e.kind === "TP_RELEASED") {
    return {
      time: e.ts, price: e.price ?? e.detail.new ?? e.detail.new_sl ?? null, kind: "action",
      who: e.actor, timeText: `${fmtWib(e.ts, true, true)} WIB`,
      title: eventText(e), tone: "", body: "",
    };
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
  const loader = $("chart-loader");
  if (loader) loader.hidden = false;
  const t = detail.trade;
  const { start, end } = span(t);
  const tf = view.tf || (end - start <= SHORT_TF_MAX ? "5m" : "15m");
  for (const b of $("audit-tf").querySelectorAll("button")) b.classList.toggle("on", b.dataset.tf === tf);
  const step = STEP[tf];
  const padBefore = Math.max(Math.round((end - start) * 0.5), 120 * step);
  const padAfter = Math.max(Math.round((end - start) * 0.25), 60 * step);
  const q = new URLSearchParams({ tf, start: start - padBefore, end: Math.min(now(), end + padAfter) });
  $("chart-note").textContent = `${tf === "1d" ? "1D" : tf} · waktu WIB`;
  let candles = [];
  try {
    candles = await api(`/api/candles?${q}`);
  } catch (e) {
    $("chart-note").textContent = `${tf === "1d" ? "1D" : tf} · ${e.message}`;
  }
  if (token !== view.token) return;
  chart.setCandles(candles, step);
  chart.setMarkers([]);
  const dots = [...detail.events.map((e) => eventDot(e, t)), ...detail.decisions.map(decisionDot)].filter(Boolean);
  chart.setDots(dots);
  const filled = t.fill_price != null;
  const entryPrice = filled ? t.fill_price : t.entry_price;
  const risk = t.sl_initial != null ? Math.abs(entryPrice - t.sl_initial) : 0;
  const rr = risk > 0 && t.tp_initial != null ? Math.abs(t.tp_initial - entryPrice) / risk : null;
  const tpRel = detail.events.find((e) => e.kind === "TP_RELEASED");
  chart.setSetupBox({
    start, end, tpEnd: tpRel ? tpRel.ts : end, entry: entryPrice, sl: t.sl_initial, tp: t.tp_initial,
  });
  chart.setPriceLines({
    entry: entryPrice,
    sl: t.sl_initial,
    tp: t.tp_initial,
    trailing: !!tpRel,
    tpTitle: rr != null ? `TP (${fmtNum(rr, 2)}R)` : "TP",
  });
  chart.setLines(filled ? levelLines(t, detail.events, end) : []);
  if (loader) loader.hidden = true;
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

function traceRow(ts, who, main, extra = [], warn = false) {
  return el("div", { class: `trace-row${warn ? " warn" : ""}` },
    el("span", { class: "num muted", title: `${fmtWib(ts, true, true)} WIB`, text: fmtWib(ts, false, true) }),
    el("div", { class: "txt" }, el("span", { class: "who", text: `${who} ` }), main, ...extra));
}

function decisionRow(d) {
  const meta = el("span", { class: "muted", text: ` · ${d.role} · ${d.trigger} · ` });
  const status = el("span", { class: "st", text: STATUS_LABEL[d.status] || d.status });
  const extra = [];
  if (reasonOf(d)) extra.push(el("div", { class: "reason", text: reasonOf(d) }));
  if (d.guard_reason) extra.push(el("div", { class: "reason", text: `Risk Guard: ${fmtGuardReason(d.guard_reason)}` }));
  return traceRow(d.ts, d.agent, el("span", {}, decisionText(d), meta, status), extra,
                  d.status === "REJECTED" || d.status === "FAILED");
}

function eventRow(e) {
  const extra = [];
  if (CLOSE_KINDS.includes(e.kind) && e.detail.r != null) extra.push(" · ", fmtR(e.detail.r));
  return traceRow(e.ts, e.actor, el("span", { text: eventText(e) }), extra);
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
  view.detail = detail;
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
    el("td", { class: "c-reason txt" }, reasonOf(d) || "", d.guard_reason ? el("div", { class: "muted", text: `Risk Guard: ${fmtGuardReason(d.guard_reason)}` }) : null),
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

// ---- date range picker (WIB) -----------------------------------------------------------------
const DRP_MONTHS = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"];
const DRP_DAYS = ["Mg", "Sn", "Sl", "Rb", "Km", "Jm", "Sb"];

function wibToday() {
  const d = new Date((Date.now() / 1000 + WIB_OFFSET) * 1000);
  return { y: d.getUTCFullYear(), m: d.getUTCMonth(), d: d.getUTCDate() };
}

function isoDate(y, m, d) {
  return `${y}-${String(m + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

function addDays(y, m, d, delta) {
  const dt = new Date(Date.UTC(y, m, d + delta));
  return isoDate(dt.getUTCFullYear(), dt.getUTCMonth(), dt.getUTCDate());
}

function fmtIso(iso) {
  if (!iso) return "";
  const [y, m, d] = iso.split("-").map(Number);
  return `${d} ${DRP_MONTHS[m - 1]} ${y}`;
}

function initDateRangePicker() {
  const btn = $("drp-btn");
  const label = $("drp-label");
  const form = $("trade-filters");
  const fromIn = form.elements.from;
  const toIn = form.elements.to;
  const t = wibToday();

  const drp = {
    open: false,
    from: "",
    to: "",
    picking: null,
    hover: null,
    // Right calendar shows current month, left shows previous month
    viewY: t.y,
    viewM: t.m,
    preset: "all",
  };

  const pop = el("div", { class: "drp-pop", role: "dialog", "aria-label": "Pilih rentang tanggal", hidden: true });
  document.body.append(pop);

  function rangeText(a, b) {
    if (!a && !b) return "Semua waktu";
    if (a && !b) return `${fmtIso(a)} → …`;
    return `${fmtIso(a)} → ${fmtIso(b)}`;
  }

  function applyRange(from, to, presetId = null, closeAfter = true) {
    drp.from = from;
    drp.to = to;
    drp.picking = null;
    drp.hover = null;
    drp.preset = presetId;
    fromIn.value = from;
    toIn.value = to;
    label.textContent = rangeText(from, to);
    btn.classList.toggle("active", !!(from || to));
    loadTrades();
    if (closeAfter) closePop();
    else renderPop();
  }

  function presets() {
    const cur = wibToday();
    const today = isoDate(cur.y, cur.m, cur.d);
    const prevStart = new Date(Date.UTC(cur.y, cur.m - 1, 1));
    const prevEnd = new Date(Date.UTC(cur.y, cur.m, 0));
    return [
      { id: "month", label: "Bulan Ini", from: isoDate(cur.y, cur.m, 1), to: today },
      { id: "today", label: "Hari Ini", from: today, to: today },
      { id: "7d", label: "7 Hari Terakhir", from: addDays(cur.y, cur.m, cur.d, -6), to: today },
      { id: "prev_month", label: "Sebulan Lalu",
        from: isoDate(prevStart.getUTCFullYear(), prevStart.getUTCMonth(), 1),
        to: isoDate(prevEnd.getUTCFullYear(), prevEnd.getUTCMonth(), prevEnd.getUTCDate()) },
      { id: "3m", label: "3 Bulan Lalu", from: addDays(cur.y, cur.m, cur.d, -89), to: today },
      { id: "all", label: "Semua Waktu", from: "", to: "" },
    ];
  }

  function syncSelectionUi() {
    const a = drp.picking ? drp.picking : drp.from;
    const b = drp.picking ? (drp.hover || drp.picking) : drp.to;
    const lo = a && b ? (a <= b ? a : b) : a;
    const hi = a && b ? (a <= b ? b : a) : a;
    const headVal = pop.querySelector(".drp-v");
    if (headVal) headVal.textContent = drp.picking ? rangeText(drp.picking, drp.hover) : rangeText(drp.from, drp.to);
    const foot = pop.querySelector(".drp-foot");
    if (foot) foot.textContent = drp.picking ? "Klik tanggal akhir untuk menyelesaikan rentang." : "Klik tanggal mulai lalu klik tanggal akhir.";
    for (const d of pop.querySelectorAll(".drp-day")) {
      const iso = d.dataset.iso;
      const out = d.classList.contains("out");
      d.classList.toggle("edge", !out && (iso === lo || iso === hi));
      d.classList.toggle("in", !out && !!(lo && hi && iso > lo && iso < hi));
    }
  }

  function monthGrid(y, m) {
    const firstDow = new Date(Date.UTC(y, m, 1)).getUTCDay();
    const startDt = new Date(Date.UTC(y, m, 1 - firstDow));
    const cells = [];
    const a = drp.picking ? drp.picking : drp.from;
    const b = drp.picking ? (drp.hover || drp.picking) : drp.to;
    const lo = a && b ? (a <= b ? a : b) : a;
    const hi = a && b ? (a <= b ? b : a) : a;

    for (let i = 0; i < 42; i++) {
      const dt = new Date(Date.UTC(startDt.getUTCFullYear(), startDt.getUTCMonth(), startDt.getUTCDate() + i));
      const cy = dt.getUTCFullYear();
      const cm = dt.getUTCMonth();
      const cd = dt.getUTCDate();
      const iso = isoDate(cy, cm, cd);
      const out = cm !== m;
      const isEdge = !out && (iso === lo || iso === hi);
      const inRange = !out && lo && hi && iso > lo && iso < hi;
      cells.push(el("button", {
        type: "button",
        "data-iso": iso,
        class: `drp-day num${out ? " out" : ""}${isEdge ? " edge" : ""}${inRange ? " in" : ""}`,
        text: String(cd),
        onmouseenter: () => {
          if (drp.picking && drp.hover !== iso) {
            drp.hover = iso;
            syncSelectionUi();
          }
        },
        onclick: () => {
          if (!drp.picking) {
            drp.picking = iso;
            drp.hover = iso;
            drp.preset = null;
            for (const p of pop.querySelectorAll(".drp-presets .pill")) p.classList.remove("on");
            syncSelectionUi();
          } else {
            const f = drp.picking <= iso ? drp.picking : iso;
            const e = drp.picking <= iso ? iso : drp.picking;
            applyRange(f, e, null, true);
          }
        },
      }));
    }
    return el("div", { class: "drp-cal" },
      el("div", { class: "drp-mtitle", text: `${DRP_MONTHS[m]} ${y}` }),
      el("div", { class: "drp-dows" }, DRP_DAYS.map((d) => el("span", { text: d }))),
      el("div", { class: "drp-days" }, cells));
  }

  function shiftMonth(delta) {
    const dt = new Date(Date.UTC(drp.viewY, drp.viewM + delta, 1));
    drp.viewY = dt.getUTCFullYear();
    drp.viewM = dt.getUTCMonth();
    renderPop();
  }

  function renderPop() {
    const narrow = window.matchMedia("(max-width: 639px)").matches;
    const prev = new Date(Date.UTC(drp.viewY, drp.viewM - 1, 1));
    const headText = drp.picking ? rangeText(drp.picking, drp.hover) : rangeText(drp.from, drp.to);
    const cals = narrow
      ? [monthGrid(drp.viewY, drp.viewM)]
      : [monthGrid(prev.getUTCFullYear(), prev.getUTCMonth()), monthGrid(drp.viewY, drp.viewM)];
    pop.replaceChildren(
      el("div", { class: "drp-head" },
        el("div", { class: "drp-selected" },
          el("span", { class: "drp-k", text: "RENTANG TERPILIH" }),
          el("span", { class: "drp-v num", text: headText })),
        el("button", { type: "button", class: "drp-close", "aria-label": "Tutup", text: "×", onclick: closePop })),
      el("div", { class: "drp-presets" }, presets().map((p) =>
        el("button", {
          type: "button",
          class: `pill${drp.preset === p.id ? " on" : ""}`,
          text: p.label,
          onclick: () => applyRange(p.from, p.to, p.id, true),
        }))),
      el("div", { class: "drp-nav" },
        el("button", { type: "button", class: "drp-arrow", "aria-label": "Bulan sebelumnya", text: "‹", onclick: () => shiftMonth(-1) }),
        el("div", { class: "drp-cals" }, cals),
        el("button", { type: "button", class: "drp-arrow", "aria-label": "Bulan berikutnya", text: "›", onclick: () => shiftMonth(1) })),
      el("div", { class: "drp-foot", text: drp.picking ? "Klik tanggal akhir untuk menyelesaikan rentang." : "Klik tanggal mulai lalu klik tanggal akhir." }));
  }

  function positionPop() {
    const r = btn.getBoundingClientRect();
    const pw = pop.offsetWidth;
    const ph = pop.offsetHeight;
    let left = r.left;
    if (left + pw > window.innerWidth - 12) left = Math.max(12, window.innerWidth - pw - 12);
    let top = r.bottom + 8;
    if (top + ph > window.innerHeight - 12) top = Math.max(12, r.top - ph - 8);
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }

  function openPop() {
    drp.open = true;
    drp.picking = null;
    drp.hover = null;
    renderPop();
    pop.hidden = false;
    btn.setAttribute("aria-expanded", "true");
    positionPop();
  }

  function closePop() {
    if (!drp.open) return;
    drp.open = false;
    drp.picking = null;
    drp.hover = null;
    pop.hidden = true;
    btn.setAttribute("aria-expanded", "false");
  }

  pop.addEventListener("click", (ev) => ev.stopPropagation());
  btn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    if (drp.open) closePop(); else openPop();
  });
  document.addEventListener("click", (ev) => {
    if (drp.open && !pop.contains(ev.target) && !btn.contains(ev.target)) closePop();
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && drp.open) { closePop(); btn.focus(); }
  });
  window.addEventListener("resize", () => { if (drp.open) { renderPop(); positionPop(); } });
}

// ---- wiring ----------------------------------------------------------------------------------
initDateRangePicker();
function showView(name) {
  for (const b of $("view").querySelectorAll("button")) b.classList.toggle("on", b.dataset.view === name);
  $("pane-trades").hidden = name !== "trades";
  $("pane-nodecision").hidden = name !== "nodecision";
  if (name === "nodecision") loadNoTrade();
}

$("view").addEventListener("click", (ev) => {
  if (ev.target.dataset && ev.target.dataset.view) showView(ev.target.dataset.view);
});
$("audit-tf").addEventListener("click", (ev) => {
  const tf = ev.target.dataset && ev.target.dataset.tf;
  if (!tf || !STEP[tf]) return;
  view.tf = tf;
  for (const b of $("audit-tf").querySelectorAll("button")) b.classList.toggle("on", b.dataset.tf === tf);
  if (view.detail) drawChart(view.detail, ++view.token);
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
