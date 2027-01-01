// Audit (spec 6.10): trade list + filters, trade chart with decision markers and stepped SL, decision trail,
// actual vs held, and the separate "Keputusan tanpa trade" list.
import { bindDotsToggle, createCandleChart } from "/static/chart.js";
import { CLOSE_KINDS, accountLabel, actionLabel, categoryLabel, exitLabel, foldTrail, isSpikeTrail, pageNumbers, planStatus, reducedText, roleLabel, scenarioLabel, tradeStatusLabel, triggerLabel } from "/static/labels.js";
import { api, connectWs, el, fmtDuration, fmtGuardReason, fmtNum, fmtPrice, fmtR, fmtWib, initShell, marginUsdt, PALETTE } from "/static/shell.js";

const WIB_OFFSET = 7 * 3600;
const STATUS_LABEL = { PENDING: "menunggu Risk Guard", ACCEPTED: "diterima", REJECTED: "ditolak Risk Guard", FAILED: "gagal", NO_ACTION: "tanpa aksi" };
const ND_STATUS = { PENDING: "Menunggu", ACCEPTED: "Diterima", NO_ACTION: "Tanpa trade", REJECTED: "Ditolak", FAILED: "Gagal" };
const SHORT_TF_MAX = 12 * 3600;  // trades up to 12 hours default to 5m candles, longer ones 15m
const STEP = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400 };

const $ = (id) => document.getElementById(id);
const now = () => Math.floor(Date.now() / 1000);
const chart = createCandleChart($("chart"), { step: 300 });
const PAGE = 100;  // keputusan tanpa trade, per "Muat lebih lama"
const TRADES_PER_PAGE = 20;
const view = { page: 1, selected: null, token: 0, tf: null, detail: null };

function sideSpan(side) {
  return el("span", { class: side === "LONG" ? "up" : "down", text: side });
}

function reasonOf(d) {
  return (d.parsed && d.parsed.reason) || "";
}

// Position Manager ada di dua akun AI: sebut akunnya supaya tidak tertukar.
function agentName(d) {
  return d.agent === "Position Manager" && d.account === "AIP" ? `${d.agent} (${accountLabel(d.account)})` : d.agent;
}

/** Harga acuan R: entry pertama. fill_price berubah jadi rata-rata bila posisi ditambah. */
function firstEntry(t) {
  return t.base_price ?? t.fill_price ?? t.entry_price;
}

/** "YYYY-MM-DD" read as a WIB calendar date -> unix seconds of 00:00 WIB. */
function wibDate(value) {
  if (!value) return null;
  const [y, m, d] = value.split("-").map(Number);
  return Date.UTC(y, m - 1, d) / 1000 - WIB_OFFSET;
}

// ---- trade list ---------------------------------------------------------------------
function exitBadge(t) {
  if (!t.exit_reason) return "—";
  const r = t.exit_reason;
  const cls = r === "TP" ? "st-accepted"
    : (r === "SL" || r === "LIQUIDATION") ? "st-rejected"
    : (r === "AI_CLOSE" || r === "MANUAL" || r === "SPIKE_FLIP" || r === "PERIOD_END" || r === "TRAIL") ? (t.r_multiple > 0 ? "st-accepted" : t.r_multiple < 0 ? "st-rejected" : "st-none")
    : "st-none";
  return el("span", { class: `st-badge ${cls}`, text: exitLabel(r) });
}

function outcomeCell(t) {
  if (t.status === "CLOSED") {
    const n = Number(t.r_multiple);
    const has = t.r_multiple != null && Number.isFinite(n);
    const cls = !has ? "st-none" : n > 0 ? "st-accepted" : n < 0 ? "st-rejected" : "st-none";
    const text = !has ? "—" : `${n > 0 ? "+" : ""}${fmtNum(n, 2)}R`;
    return el("td", { class: "r c-r" }, el("span", { class: `st-badge num ${cls}`, text }));
  }
  return el("td", { class: "r c-r" }, statusBadge(t.status, tradeStatusLabel(t.status)));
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
    el("td", { class: "c-id num muted", text: `#${t.id}` }),
    el("td", { class: "c-time num", text: fmtWib(t.filled_ts || t.created_ts, true, true) }),
    el("td", { class: "c-acct", text: accountLabel(t.account) }),
    el("td", { class: "c-side" }, sideSpan(t.side)),
    el("td", { class: `c-cat${t.category === t.account ? " same" : ""}`, text: categoryLabel(t.category) }),
    el("td", { class: "c-exit", "data-label": "Keluar" }, exitBadge(t)),
    outcomeCell(t));
}

/** Baris terakhir tabel: tombol untuk memuat halaman berikutnya. */
function moreRow(load) {
  const row = el("tr", { class: "more-row" }, el("td", { colspan: 7 },
    el("button", { class: "btn", type: "button", text: "Muat lebih lama", onclick: async (ev) => {
      ev.currentTarget.disabled = true;
      await load(row);
    } })));
  return row;
}

/** Isi tabel per halaman. `after` = baris tombol yang diganti, atau kosong untuk memuat dari awal. */
async function fillTable(body, load, q, rowsOf, emptyText, after = null) {
  const token = after ? body.dataset.token : String(Math.random());
  body.dataset.token = token;
  let items;
  try {
    items = await load(q);
  } catch (e) {
    if (body.dataset.token !== token) return null;
    const row = el("tr", {}, el("td", { colspan: 7, class: "muted", text: `Gagal memuat: ${e.message}` }));
    if (after) after.replaceWith(row, moreRow((r) => { row.remove(); return fillTable(body, load, q, rowsOf, emptyText, r); }));
    else body.replaceChildren(row);
    return null;
  }
  if (body.dataset.token !== token) return null;  // filter sudah berubah
  const rows = items.flatMap(rowsOf);
  if (items.length === PAGE) {
    const next = new URLSearchParams(q);
    next.set("before", items[items.length - 1].id);
    rows.push(moreRow((r) => fillTable(body, load, next, rowsOf, emptyText, r)));
  }
  if (after) after.replaceWith(...rows);
  else body.replaceChildren(...(rows.length ? rows : [el("tr", {}, el("td", { colspan: 7, class: "muted", text: emptyText }))]));
  return items;
}

/** Halaman daftar trade: jumlahnya, nomor halaman, sebelumnya dan berikutnya. */
function renderPager(total) {
  const pages = Math.max(1, Math.ceil(total / TRADES_PER_PAGE));
  const go = (page) => async () => {
    await loadTrades(page);
    const list = $("trades").closest(".scroll");
    list.scrollTop = 0;
    if (list.getBoundingClientRect().top < 0) list.scrollIntoView({ block: "start" });
    $("trade-pager").querySelector("[aria-current]")?.focus({ preventScroll: true });
  };
  const step = (text, page) => el("button", { class: "btn", type: "button", text, onclick: go(page),
                                              ...(page < 1 || page > pages ? { disabled: "" } : {}) });
  const first = (view.page - 1) * TRADES_PER_PAGE + 1;
  $("trade-pager").hidden = total === 0;
  $("trade-pager").replaceChildren(
    el("span", { class: "muted num pg-count", text: `${first}–${Math.min(total, first + TRADES_PER_PAGE - 1)} dari ${total} trade` }),
    ...(pages === 1 ? [] : [el("div", { class: "pg-nav" },
      step("Sebelumnya", view.page - 1),
      el("div", { class: "pg-nums" }, pageNumbers(view.page, pages).map((n) => (n == null
        ? el("span", { class: "muted", text: "…" })
        : el("button", { class: `pg num${n === view.page ? " on" : ""}`, type: "button", text: String(n), "aria-label": `Halaman ${n}`,
                         ...(n === view.page ? { "aria-current": "page" } : {}), onclick: go(n) })))),
      step("Berikutnya", view.page + 1))]));
}

async function loadTrades(page = 1) {
  const f = $("trade-filters").elements;
  const body = $("trades");
  const q = new URLSearchParams({ limit: String(TRADES_PER_PAGE), page: String(page) });
  for (const k of ["account", "category", "outcome"]) if (f[k].value) q.set(k, f[k].value);
  const from = wibDate(f.from.value);
  const to = wibDate(f.to.value);
  if (from != null) q.set("start", from);
  if (to != null) q.set("end", to + 86400 - 1);
  const token = String(Math.random());
  body.dataset.token = token;
  let items, total;
  try {
    ({ items, total } = await api(`/api/trades?${q}`));
  } catch (e) {
    if (body.dataset.token !== token) return null;
    body.replaceChildren(el("tr", {}, el("td", { colspan: 7, class: "muted", text: `Gagal memuat: ${e.message}` })));
    return null;  // tombol halaman tetap ada untuk mencoba lagi
  }
  if (body.dataset.token !== token) return null;  // filter atau halaman sudah berubah
  if (!items.length && page > 1) return loadTrades(1);  // halaman itu sudah tidak ada
  view.page = page;
  body.replaceChildren(...(items.length ? items.map(tradeRow)
    : [el("tr", {}, el("td", { colspan: 7, class: "muted", text: "Tidak ada trade untuk filter ini." }))]));
  renderPager(total);
  return items;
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
  const st = STATUS_LABEL[d.status] || d.status;
  const p = d.parsed || {};
  const price = p.new_stop_loss ?? p.price ?? null;
  return {
    time: d.ts, price, kind: "manage",
    who: agentName(d), timeText: `${fmtWib(d.ts, true, true)} WIB`,
    title: `${decisionText(d)}, ${st} (${triggerLabel(d.trigger).toLowerCase()})`,
    tone: d.status === "REJECTED" || d.status === "FAILED" ? "down" : "",
    body: reasonOf(d) || (d.guard_reason ? `Risk Guard: ${fmtGuardReason(d.guard_reason, d.guard_text)}` : ""),
  };
}

function eventDot(e, t) {
  if (e.kind === "FILLED") {
    return {
      time: e.ts, price: e.price ?? firstEntry(t), kind: "entry",
      who: e.actor, timeText: `${fmtWib(e.ts, true, true)} WIB`,
      title: `Entry ${t.side} @ ${fmtPrice(e.price ?? firstEntry(t))}`,
      tone: t.side === "LONG" ? "up" : "down",
      body: [t.ai_reason || `SL ${fmtPrice(t.sl_initial)} dan TP ${fmtPrice(t.tp_initial)}`, reducedText(e.detail?.reduced)].filter(Boolean).join(" "),
    };
  }
  if (CLOSE_KINDS.includes(e.kind)) {
    const r = e.detail.r;
    const rText = r == null ? "" : ` (${r > 0 ? "+" : ""}${fmtNum(r, 2)}R)`;
    const kind = r == null ? "exit" : r >= 0 ? "exit-up" : "exit-down";
    return {
      time: e.ts, price: e.price, kind,
      who: e.actor, timeText: `${fmtWib(e.ts, true, true)} WIB`,
      title: `${actionLabel(e.kind)} @ ${fmtPrice(e.price)}${rText}`,
      tone: r == null ? "" : r > 0 ? "up" : r < 0 ? "down" : "",
      body: "",
    };
  }
  if (e.kind === "ADDED" || e.kind === "PARTIAL" || e.kind === "SL_MOVED" || e.kind === "TP_RELEASED") {
    return {
      time: e.ts, price: e.price ?? e.detail.new ?? e.detail.new_sl ?? null, kind: "action",
      who: agentName({ agent: e.actor, account: t.account }), timeText: `${fmtWib(e.ts, true, true)} WIB`,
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
    if (e.kind === "ADDED" && e.detail.new_sl != null) sl.push([e.ts, e.detail.new_sl]);
    if (e.kind === "TP_RELEASED") {
      if (e.detail.new_sl != null) sl.push([e.ts, e.detail.new_sl]);
      tpEnd = Math.min(tpEnd, e.ts);
    }
  }
  sl.push([end, sl[sl.length - 1][1]]);
  const stop = { points: sl, color: PALETTE.down, dashed: true };
  return t.tp_initial == null ? [stop] : [
    stop,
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
  $("chart-note").textContent = `${tf === "1d" ? "1D" : tf}, waktu WIB`;
  let candles = [];
  try {
    candles = await api(`/api/candles?${q}`);
  } catch (e) {
    $("chart-note").textContent = `${tf === "1d" ? "1D" : tf}: ${e.message}`;
  }
  if (token !== view.token) return;
  chart.setCandles(candles, step);
  chart.setMarkers([]);
  const dots = [...detail.events.filter((e) => !isSpikeTrail(e, t)).map((e) => eventDot(e, t)), ...detail.decisions.map(decisionDot)].filter(Boolean);
  chart.setDots(dots);
  const filled = t.fill_price != null;
  const entryPrice = firstEntry(t);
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
    trailing: !!tpRel || t.tp_initial == null,
    tpTitle: rr != null ? `TP (${fmtNum(rr, 2)}R)` : "TP",
  });
  chart.setLines(filled ? levelLines(t, detail.events, end) : []);
  if (loader) loader.hidden = true;
}

// ---- trade detail: comparison and trail --------------------------------------------------
function statusBadge(status, label) {
  const cls = status === "ACCEPTED" ? "st-accepted"
    : (status === "REJECTED" || status === "FAILED") ? "st-rejected"
    : status === "PENDING" ? "st-pending"
    : status === "OPEN" ? "st-open"
    : "st-none";
  return el("span", { class: `st-badge ${cls}`, text: label });
}

function cmpItem(label, value) {
  return el("div", { class: "cmp-item" },
    el("span", { class: "cmp-k", text: label }),
    el("span", { class: "cmp-v" }, value));
}

function renderCmp(t, cf) {
  const items = [];
  if (t.status === "CLOSED") {
    items.push(cmpItem("Hasil aktual", fmtR(t.r_multiple)));
    const pnl = t.realized_pnl_usdt;
    items.push(cmpItem("PnL bersih", el("span", { class: `num ${pnl > 0 ? "up" : pnl < 0 ? "down" : ""}`, text: `${fmtNum(pnl, 2)} USDT` })));
    items.push(cmpItem("Fee + funding", el("span", { class: "num", text: `${fmtNum(t.fees_usdt + t.funding_usdt, 2)} USDT` })));
    items.push(cmpItem(`${exitLabel(t.exit_reason)} di`, el("span", { class: "num", text: fmtPrice(t.exit_price) })));
  } else {
    items.push(cmpItem("Status posisi", statusBadge(t.status, tradeStatusLabel(t.status))));
  }
  items.push(cmpItem("Leverage", el("span", { class: "num", text: `${t.leverage}x` })));
  items.push(cmpItem("Size", el("span", { class: "num", text: `${fmtNum(t.qty, 4)} BTC` })));
  items.push(cmpItem("Margin", el("span", { class: "num", text: `${fmtNum(marginUsdt(t, t.qty), 2)} USDT` })));
  if (t.added_ts != null) {
    items.push(cmpItem("Posisi ditambah", el("span", { class: "num", text: `${fmtWib(t.added_ts, true)} WIB` })));
  }
  if (cf && cf.resolved) {
    items.push(cmpItem("Jika ditahan (SL/TP awal)", fmtR(cf.hold_r)));
    items.push(cmpItem("Selisih Position Manager", fmtR(cf.actual_r - cf.hold_r)));
  } else if (cf) {
    items.push(cmpItem("Simulasi jika ditahan", el("span", { class: "muted", text: "menunggu trade selesai" })));
  } else if (t.account === "AI") {
    const note = t.status === "CLOSED"
      ? "sama dengan aktual (tanpa intervensi Position Manager)"
      : "belum ada intervensi Position Manager";
    items.push(cmpItem("Simulasi jika ditahan", el("span", { class: "muted", text: note })));
  }
  $("cmp").replaceChildren(...items);
}

function decisionText(d) {
  const p = d.parsed || {};
  const label = d.action === "FAILED" ? "Gagal menjawab" : actionLabel(d.action);
  if (d.agent === "Entry Agent" && (d.action === "LONG" || d.action === "SHORT")) {
    return `${label} ${fmtPrice(p.entry)} dengan SL ${fmtPrice(p.stop_loss)} dan TP ${fmtPrice(p.take_profit)}`;
  }
  if (d.action === "TIGHTEN_SL" && p.new_stop_loss != null) return `${label} ke ${fmtPrice(p.new_stop_loss)}`;
  return label;
}

function eventText(e) {
  const d = e.detail;
  switch (e.kind) {
    case "FILLED": return `Terisi di ${fmtPrice(e.price)}${d?.reduced ? `. ${reducedText(d.reduced)}` : ""}`;
    case "SL_MOVED": return `SL ${fmtPrice(d.old)} → ${fmtPrice(d.new)}${d.asked == null ? "" : ` (AI meminta ${fmtPrice(d.asked)}, terlalu dekat dengan harga)`}${e.moves ? `, digeser ${e.moves} kali` : ""}`;
    case "TP_RELEASED": return `lepas TP ${fmtPrice(d.old_tp)}, lalu SL ${fmtPrice(d.old_sl)} → ${fmtPrice(d.new_sl)}, trailing aktif`;
    case "ADDED": return `${actionLabel(e.kind)} ${fmtNum(d.qty, 4)} BTC di ${fmtPrice(e.price)}, SL dari ${fmtPrice(d.old_sl)} ke ${fmtPrice(d.new_sl)}`;
    case "PARTIAL": return `tutup ${fmtNum(d.qty, 4)} BTC @ ${fmtPrice(e.price)}`;
    default:
      return e.price != null ? `${actionLabel(e.kind)} @ ${fmtPrice(e.price)}` : actionLabel(e.kind);
  }
}

function traceRow(ts, who, main, extra = [], warn = false) {
  return el("div", { class: `trace-row${warn ? " warn" : ""}` },
    el("span", { class: "num muted", title: `${fmtWib(ts, true, true)} WIB`, text: fmtWib(ts, false, true) }),
    el("div", { class: "txt" }, el("span", { class: "who", text: `${who} ` }), main, ...extra));
}

/** Lipatan yang isinya diambil dari /api/decisions/{id} saat pertama dibuka. */
function lazyDetails(d, title, render) {
  const body = el("div", {});
  const box = el("details", { class: "full-answer" }, el("summary", { text: title }), body);
  box.addEventListener("toggle", async () => {
    if (!box.open || body.dataset.done) return;
    body.replaceChildren(el("p", { class: "muted", text: "Memuat…" }));
    try {
      const full = await api(`/api/decisions/${d.id}`);
      body.dataset.done = "1";
      body.replaceChildren(...render(full));
    } catch (e) {
      body.replaceChildren(el("p", { class: "error", text: `Gagal memuat: ${e.message}` }));
    }
  });
  return box;
}

/** Prompt dan jawaban lengkap, diambil saat dibuka saja karena teksnya panjang. */
function fullAnswer(d) {
  return lazyDetails(d, "Prompt dan jawaban lengkap", (full) => [
    el("p", { class: "muted", text: "Jawaban AI" }), el("pre", { class: "raw", text: full.raw_response || "(kosong)" }),
    el("p", { class: "muted", text: "Prompt" }), el("pre", { class: "raw", text: full.prompt || "(AI tidak dipanggil)" })]);
}

function scenarioBlock(s) {
  const badge = s.state === "ENTERED" ? "ACCEPTED" : s.state === "REJECTED" ? "REJECTED"
    : (s.state === "WAITING" || s.state === "ARMED") ? "OPEN" : "NO_ACTION";
  const price = (v) => el("span", { class: "num", text: fmtPrice(v) });
  const zone = cmpItem("Zona", el("span", { class: "num", text: `${fmtPrice(s.zone_low)} sampai ${fmtPrice(s.zone_high)}` }));
  zone.style.gridColumn = "span 2";  // dua harga, tidak muat di satu kolom
  const touched = s.touched_ts == null ? "Zona belum disentuh" : `Zona disentuh ${fmtWib(s.touched_ts, true)} WIB`;
  return el("div", { style: "margin-bottom:20px" },
    el("p", {}, sideSpan(s.side), " ", statusBadge(badge, scenarioLabel(s.state))),
    el("div", { class: "cmp", style: "padding-left:0;padding-right:0" },
      zone,
      cmpItem("Konfirmasi", price(s.confirm_price)),
      cmpItem("SL", price(s.stop_loss)),
      cmpItem("TP", price(s.take_profit)),
      cmpItem("Harga batal", price(s.invalid_price))),
    el("p", { text: s.reason }),
    el("p", { class: "muted", text: s.end_text ? `${touched}. Berakhir: ${s.end_text}` : touched }),
    s.trade_id == null ? null : el("p", {}, el("a", { class: "pos-badge num", href: `#trade=${s.trade_id}`,
      text: `Lihat trade #${s.trade_id}`, onclick: (ev) => {
        ev.preventDefault();
        showView("trades");
        selectTrade(s.trade_id);
      } })));
}

/** Isi lipatan sebuah keputusan: skenario (khusus rencana baru AI Perencana), lalu prompt dan jawaban. */
function decisionDetails(d) {
  if (d.role !== "PLAN" || d.action !== "REPLACE") return [fullAnswer(d)];
  return [lazyDetails(d, "Skenario yang ditulis", (full) => (full.scenarios.length ? full.scenarios.map(scenarioBlock)
    : [el("p", { class: "muted", text: "Tidak ada skenario tersimpan." })])), fullAnswer(d)];
}

function decisionRow(d) {
  const meta = el("span", { class: "muted", text: ` ${triggerLabel(d.trigger).toLowerCase()} ` });
  const status = statusBadge(d.status, STATUS_LABEL[d.status] || d.status);
  const extra = [];
  if (reasonOf(d)) extra.push(el("div", { class: "reason", text: reasonOf(d) }));
  if (d.guard_reason) extra.push(el("div", { class: "feed-guard" },
    el("span", { class: "guard-tag", text: "Risk Guard: " }), fmtGuardReason(d.guard_reason, d.guard_text)));
  extra.push(...decisionDetails(d));
  return traceRow(d.ts, agentName(d), el("span", {}, decisionText(d), meta, status), extra,
                  d.status === "REJECTED" || d.status === "FAILED");
}

function eventRow(e, account) {
  const extra = [];
  if (CLOSE_KINDS.includes(e.kind) && e.detail.r != null) extra.push(" ", fmtR(e.detail.r));
  return traceRow(e.ts, agentName({ agent: e.actor, account }), el("span", { text: eventText(e) }), extra);
}

function renderTrace(detail) {
  const t = detail.trade;
  const decisionTs = new Map(detail.decisions.map((d) => [d.id, d.ts]));
  const rows = [
    ...detail.decisions.map((d) => ({ ts: d.ts, order: 0, node: decisionRow(d) })),
    ...foldTrail(detail.events, t).map((e) => {
      const parentTs = e.decision_id != null ? decisionTs.get(e.decision_id) : null;
      return { ts: parentTs != null ? Math.max(e.ts, parentTs) : e.ts, order: 1, node: eventRow(e, t.account) };
    }),
  ];
  if (!detail.decisions.length) {
    const text = `order ${t.order_type} ${t.side} ${fmtPrice(t.entry_price)} dengan SL ${fmtPrice(t.sl_initial)}${t.tp_initial == null ? ", tanpa TP" : ` dan TP ${fmtPrice(t.tp_initial)}`}`;
    rows.push({ ts: t.created_ts, order: -1, node: traceRow(t.created_ts, accountLabel(t.account), text) });
  }
  rows.sort((a, b) => a.ts - b.ts || a.order - b.order);
  $("trace").replaceChildren(...rows.map((r) => r.node));
}

function renderHead(t) {
  const { start, end } = span(t);
  const closed = t.status === "CLOSED";
  $("leg-entry").textContent = ["AIP", "SPK"].includes(t.account) ? accountLabel(t.account) : "Entry Agent";
  $("detail-title").replaceChildren(
    el("span", { class: "pos-badge num", text: `#${t.id}` }), " ",
    sideSpan(t.side), ` ${accountLabel(t.account)} `, closed ? fmtR(t.r_multiple) : "",
    el("span", { class: "head-meta" }, closed
      ? `${categoryLabel(t.category)}, ${fmtWib(start, true)} sampai ${fmtWib(end, true)} (${fmtDuration(end - start)})`
      : `${categoryLabel(t.category)}, ${fmtWib(start, true)}, ${tradeStatusLabel(t.status).toLowerCase()}`));
  const entries = t.added_ts == null ? [["Entry", firstEntry(t)]]
    : [["Entry pertama", firstEntry(t)], ["Entry rata-rata", t.fill_price]];
  $("detail-sub").replaceChildren(
    ...[...entries, ["SL awal", t.sl_initial], ["TP awal", t.tp_initial]]
      .map(([k, v]) => el("span", { class: "num", text: v == null ? "Tanpa TP" : `${k} ${fmtPrice(v)}` })));
}

async function selectTrade(id, scroll = true) {
  const token = ++view.token;
  view.selected = id;
  for (const tr of $("trades").querySelectorAll("tr[data-id]")) {
    const on = Number(tr.dataset.id) === id;
    tr.classList.toggle("sel", on);
    if (on) tr.setAttribute("aria-current", "true"); else tr.removeAttribute("aria-current");
  }
  $("detail-card").classList.remove("no-trade");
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
  const plan = planStatus(d);
  const raw = el("tr", { class: "raw-row", hidden: true },
    el("td", { colspan: 7 }, decisionDetails(d)));
  const toggle = () => { raw.hidden = !raw.hidden; raw.querySelector("details").open = !raw.hidden; };
  const row = el("tr", { class: "pick", tabindex: "0", onclick: toggle, onkeydown: (ev) => onRowKey(ev, toggle) },
    el("td", { class: "c-time num", text: fmtWib(d.ts, true, true) }),
    el("td", { class: "c-role", text: d.role === "PLAN" ? d.agent : roleLabel(d.role) }),
    el("td", { class: "c-trig muted", text: triggerLabel(d.trigger) }),
    el("td", { class: "c-act", text: d.action === "FAILED" ? "Gagal menjawab" : actionLabel(d.action) }),
    el("td", { class: "c-status" }, plan ? statusBadge(plan.badge, plan.label) : statusBadge(d.status, ND_STATUS[d.status] || d.status)),
    el("td", { class: "c-reason txt" }, plan?.note ? el("div", { class: "muted", text: plan.note }) : null, reasonOf(d) || "", d.guard_reason
      ? el("div", { class: "feed-guard" }, el("span", { class: "guard-tag", text: "Risk Guard: " }), fmtGuardReason(d.guard_reason, d.guard_text))
      : null),
    el("td", { class: "r c-tok num muted", ...(d.prompt_tokens == null ? {} : { "data-label": "token" }), text: d.prompt_tokens == null ? "—" : String((d.prompt_tokens || 0) + (d.completion_tokens || 0)) }));
  return [row, raw];
}

/** Entry Agent tanpa trade (akun AI) dan semua rencana AI Perencana, digabung urut waktu. Kursor `before` berlaku
 * untuk keduanya karena urutannya sama di server. */
async function fetchDecisions(q) {
  const account = q.get("account");
  const role = q.get("role");
  const sources = [];
  if (account !== "AIP" && role !== "PLAN") sources.push({ account: "AI", no_trade: "true" });
  if (account !== "AI" && (!role || role === "PLAN")) sources.push({ account: "AIP", agent: "AI Perencana" });
  const lists = await Promise.all(sources.map((extra) =>
    api(`/api/decisions?${new URLSearchParams({ ...Object.fromEntries(q), ...extra })}`)));
  return lists.flat().sort((a, b) => b.ts - a.ts || b.id - a.id).slice(0, PAGE);
}

async function loadNoTrade() {
  const f = $("nd-filters").elements;
  const q = new URLSearchParams({ limit: String(PAGE) });
  if (!f.skipped.checked) q.set("skipped", "false");
  for (const k of ["account", "role", "status"]) if (f[k].value) q.set(k, f[k].value);
  await fillTable($("nodecisions"), fetchDecisions, q, ndRows, "Tidak ada keputusan untuk filter ini.");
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
    focusIso: null,  // day button that keeps keyboard focus across renderPop()
  };

  const pop = el("div", { class: "drp-pop", role: "dialog", "aria-label": "Pilih rentang tanggal", hidden: true });
  document.body.append(pop);

  function rangeText(a, b) {
    if (!a && !b) return "Semua waktu";
    if (a && !b) return `${fmtIso(a)} – …`;
    return `${fmtIso(a)} – ${fmtIso(b)}`;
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
      { id: "month", label: "Bulan ini", from: isoDate(cur.y, cur.m, 1), to: today },
      { id: "today", label: "Hari ini", from: today, to: today },
      { id: "7d", label: "7 hari terakhir", from: addDays(cur.y, cur.m, cur.d, -6), to: today },
      { id: "prev_month", label: "Sebulan lalu",
        from: isoDate(prevStart.getUTCFullYear(), prevStart.getUTCMonth(), 1),
        to: isoDate(prevEnd.getUTCFullYear(), prevEnd.getUTCMonth(), prevEnd.getUTCDate()) },
      { id: "3m", label: "3 bulan lalu", from: addDays(cur.y, cur.m, cur.d, -89), to: today },
      { id: "all", label: "Semua waktu", from: "", to: "" },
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
    if (foot) foot.textContent = drp.picking ? "Klik tanggal akhir untuk menyelesaikan rentang." : "Pilih tanggal mulai, lalu tanggal akhir.";
    for (const d of pop.querySelectorAll(".drp-day")) {
      const iso = d.dataset.iso;
      const out = d.classList.contains("out");
      d.classList.toggle("edge", !out && (iso === lo || iso === hi));
      d.classList.toggle("in", !out && !!(lo && hi && iso > lo && iso < hi));
    }
  }

  const DRP_MONTHS_FULL = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"];
  function fullDateLabel(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    return `${d} ${DRP_MONTHS_FULL[m - 1]} ${y}`;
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
        "aria-label": fullDateLabel(iso),
        class: `drp-day num${out ? " out" : ""}${isEdge ? " edge" : ""}${inRange ? " in" : ""}`,
        text: String(cd),
        onmouseenter: () => {
          if (drp.picking && drp.hover !== iso) {
            drp.hover = iso;
            syncSelectionUi();
          }
        },
        onfocus: () => { if (!out) drp.focusIso = iso; },
        onclick: () => {
          drp.focusIso = iso;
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
    const arrow = pop.querySelectorAll(".drp-arrow")[delta < 0 ? 0 : 1];
    if (arrow) arrow.focus();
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
          el("span", { class: "drp-k", text: "Rentang terpilih" }),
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
      el("div", { class: "drp-foot", text: drp.picking ? "Klik tanggal akhir untuk menyelesaikan rentang." : "Pilih tanggal mulai, lalu tanggal akhir." }));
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

  function focusables() {
    return [...pop.querySelectorAll("button")].filter((b) => !b.disabled && b.offsetParent !== null);
  }

  // After renderPop() replaced the DOM: put focus back on the day (or fallback button) the user was on.
  function restoreFocus() {
    let target = null;
    if (drp.focusIso) target = pop.querySelector(`.drp-day[data-iso="${drp.focusIso}"]:not(.out)`);
    if (!target) target = pop.querySelector(".drp-presets .pill.on") || pop.querySelector(".drp-presets .pill");
    if (target) target.focus();
  }

  function moveFocusDay(delta) {
    const cur = drp.focusIso || (document.activeElement && document.activeElement.dataset && document.activeElement.dataset.iso);
    if (!cur) return;
    const [y, m, d] = cur.split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d + delta));
    const ny = dt.getUTCFullYear();
    const nm = dt.getUTCMonth();
    drp.focusIso = isoDate(ny, nm, dt.getUTCDate());
    // Make sure the target month is one of the visible calendars; shift view if not.
    const narrow = window.matchMedia("(max-width: 639px)").matches;
    const idx = (ny * 12 + nm) - (drp.viewY * 12 + drp.viewM);  // 0 = right/only cal, -1 = left cal
    if (idx > 0 || idx < (narrow ? 0 : -1)) {
      drp.viewY = ny;
      drp.viewM = nm;
    }
    renderPop();
    restoreFocus();
  }

  function onPopKeydown(ev) {
    if (!drp.open) return;
    if (ev.key === "Tab") {
      const f = focusables();
      if (!f.length) return;
      const first = f[0];
      const last = f[f.length - 1];
      if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); }
      else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
      else if (!pop.contains(document.activeElement)) { ev.preventDefault(); first.focus(); }
      return;
    }
    const ae = document.activeElement;
    if (!ae || !ae.classList || !ae.classList.contains("drp-day")) return;
    const deltas = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
    if (ev.key in deltas) {
      ev.preventDefault();
      if (ae.classList.contains("out")) drp.focusIso = ae.dataset.iso;
      moveFocusDay(deltas[ev.key]);
      if (drp.picking) {
        const cur = document.activeElement;
        if (cur && cur.dataset && cur.dataset.iso && drp.hover !== cur.dataset.iso) { drp.hover = cur.dataset.iso; syncSelectionUi(); }
      }
    }
    // Enter / Space on a focused button triggers its native click (same handler as mouse).
  }

  function openPop() {
    drp.open = true;
    drp.picking = null;
    drp.hover = null;
    drp.focusIso = null;
    renderPop();
    pop.hidden = false;
    btn.setAttribute("aria-expanded", "true");
    positionPop();
    restoreFocus();
  }

  function closePop() {
    if (!drp.open) return;
    drp.open = false;
    drp.picking = null;
    drp.hover = null;
    const hadFocus = pop.contains(document.activeElement);
    pop.hidden = true;
    if (hadFocus) btn.focus();
    btn.setAttribute("aria-expanded", "false");
  }

  pop.addEventListener("click", (ev) => ev.stopPropagation());
  pop.addEventListener("keydown", onPopKeydown);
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
  window.addEventListener("resize", () => { if (drp.open) { const had = pop.contains(document.activeElement); renderPop(); positionPop(); if (had) restoreFocus(); } });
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
bindDotsToggle($("dots-toggle"), $("chart"));
$("chart-reset").addEventListener("click", () => chart.resetView());
$("trade-filters").addEventListener("change", () => loadTrades());
$("trade-filters").addEventListener("submit", (ev) => ev.preventDefault());
$("nd-filters").addEventListener("change", loadNoTrade);
$("nd-filters").addEventListener("submit", (ev) => ev.preventDefault());

async function main() {
  initShell();  // menu dan harga menyusul sendiri
  connectWs(() => {});  // nav price and status only
  const trades = await loadTrades();
  const m = /^#trade=(\d+)$/.exec(location.hash);
  if (m) selectTrade(Number(m[1]), false);
  else if (trades && trades.length) selectTrade(trades[0].id, false);
  else if (trades) {  // belum ada trade sama sekali: tanpa chart kosong
    $("detail-card").classList.add("no-trade");
    $("detail-title").textContent = "Belum ada trade";
    $("trace").replaceChildren(el("div", { class: "empty", text: "Chart dan jejak keputusan muncul setelah trade pertama." }));
  }
}

main();
