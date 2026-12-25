// Dashboard (spec 6.10): live chart, AI / T1 / Daily Brake cards, recent activity, period summary.
import { bindDotsToggle, createCandleChart } from "/static/chart.js";
import { onStatusMessage, startStatusCard } from "/static/status-card.js";
import { api, connectWs, el, fmtDuration, fmtGuardReason, fmtNum, fmtPrice, fmtR, fmtWib, initShell, marginUsdt, PALETTE } from "/static/shell.js";

const STEP = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400 };
const TF_KEY = "btcbot.tf";
const MAX_ACTIVITY = 50;
const STATE_POLL_MS = 30000;
const ACTION_LABEL = {
  HOLD: "TAHAN", TIGHTEN_SL: "PERKETAT SL", PARTIAL_CLOSE: "TUTUP 50%", RELEASE_TP: "LEPAS TP",
  CLOSE_NOW: "TUTUP", SL_MOVED: "SL", TP_RELEASED: "LEPAS TP", PARTIAL: "TUTUP 50%", AI_CLOSE: "TUTUP",
};
const STATUS_LABEL = { PENDING: "menunggu Risk Guard", ACCEPTED: "diterima", REJECTED: "ditolak Risk Guard", FAILED: "gagal", NO_ACTION: "tanpa aksi" };
const CLOSE_KINDS = ["SL", "TP", "TRAIL", "LIQUIDATION", "TIME", "AI_CLOSE"];

const $ = (id) => document.getElementById(id);
const now = () => Math.floor(Date.now() / 1000);

const view = {
  tf: STEP[localStorage.getItem(TF_KEY)] ? localStorage.getItem(TF_KEY) : "15m",
  last: null,          // last candle on the chart
  firstTime: null,
  chartToken: 0,
  state: null,
  price: null,
  rBase: { AI: null, T1: null, T1L: null },  // {r0, p0, dir, qty, risk}: R is linear in price
  posId: { AI: null, T1: null, T1L: null },  // last seen active trade id per account
  base24: null,        // close of the 1h candle 24 candles back (for the 24h change)
};
const chart = createCandleChart($("chart"), { step: STEP[view.tf] });

function debounce(fn, ms) {
  let t = null;
  return () => {
    clearTimeout(t);
    t = setTimeout(fn, ms);
  };
}

// Leading-edge throttle: runs at once, then ignores calls for `ms` (a per-tick caller cannot starve it).
function throttle(fn, ms) {
  let last = -Infinity;
  return () => {
    const t = Date.now();
    if (t - last < ms) return;
    last = t;
    fn();
  };
}

function sideSpan(side) {
  return el("span", { class: side === "LONG" ? "up" : "down", text: side });
}

function kv(rows) {
  return el("div", { class: "kv" }, rows.flatMap(([k, v]) => [
    el("span", { class: "k", text: k }),
    el("span", { class: "v num" }, v),
  ]));
}

// ---- header price -------------------------------------------------------------------
function renderPrice() {
  if (view.price == null) return;
  $("price-big").textContent = fmtPrice(view.price);
  const chg = $("price-chg");
  const b = view.base24;
  if (b == null || !(b > 0)) {
    chg.textContent = "";
    chg.className = "price-chg num";
    return;
  }
  const pct = ((view.price - b) / b) * 100;
  chg.textContent = `${pct > 0 ? "+" : ""}${fmtNum(pct, 2)}% 24j`;
  chg.className = ["price-chg", "num", pct > 0 ? "up" : pct < 0 ? "down" : ""].filter(Boolean).join(" ");
}

async function loadChange24h() {
  try {
    const c = await api("/api/candles?tf=1h");
    view.base24 = c.length >= 25 ? c[c.length - 25].close : null;
  } catch (e) {
    console.warn("24h:", e.message);
  }
  renderPrice();
}

// ---- chart ------------------------------------------------------------------------
function decisionDot(d) {
  if (d.agent !== "Position Manager") return null;
  const p = d.parsed || {};
  const label = ACTION_LABEL[d.action] || d.action;
  const st = STATUS_LABEL[d.status] || d.status;
  const text = d.action === "TIGHTEN_SL" && p.new_stop_loss != null ? `${label} → ${fmtPrice(p.new_stop_loss)}` : label;
  const price = p.new_stop_loss ?? p.price ?? null;
  const reason = (p && p.reason) || "";
  return {
    time: d.ts, price, kind: "manage",
    who: d.agent, timeText: `${fmtWib(d.ts, true, true)} WIB`,
    title: `${text} · ${d.trigger} · ${st}`,
    tone: d.status === "REJECTED" || d.status === "FAILED" ? "down" : "",
    body: reason || (d.guard_reason ? `Risk Guard: ${fmtGuardReason(d.guard_reason, d.guard_text)}` : ""),
  };
}

function eventDot(e, t) {
  const timeText = `${fmtWib(e.ts, true, true)} WIB`;
  if (e.kind === "FILLED") {
    return {
      time: e.ts, price: e.price ?? t.fill_price ?? t.entry_price, kind: "entry",
      who: e.actor, timeText,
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
      time: e.ts, price: e.price, kind, who: e.actor, timeText,
      title: `Keluar ${e.kind} @ ${fmtPrice(e.price)}${rText}`,
      tone: r == null ? "" : r > 0 ? "up" : r < 0 ? "down" : "", body: "",
    };
  }
  if (e.kind === "PARTIAL" || e.kind === "SL_MOVED" || e.kind === "TP_RELEASED") {
    const d = e.detail || {};
    const title = e.kind === "SL_MOVED" ? `SL ${fmtPrice(d.old)} → ${fmtPrice(d.new)}`
      : e.kind === "TP_RELEASED" ? `lepas TP ${fmtPrice(d.old_tp)} · SL ${fmtPrice(d.old_sl)} → ${fmtPrice(d.new_sl)}`
      : `tutup ${fmtNum(d.qty, 4)} BTC @ ${fmtPrice(e.price)}`;
    return {
      time: e.ts, price: e.price ?? d.new ?? d.new_sl ?? null, kind: "action",
      who: e.actor, timeText, title, tone: "", body: "",
    };
  }
  return null;
}

async function loadMarkers() {
  const activeId = view.posId.AI;
  if (view.firstTime == null || activeId == null) {
    chart.setMarkers([]);
    chart.setDots([]);
    return;
  }
  try {
    const detail = await api(`/api/trades/${activeId}`);
    const t = detail.trade;
    const dots = [
      ...detail.events.map((e) => eventDot(e, t)),
      ...detail.decisions.map(decisionDot),
    ].filter(Boolean);
    chart.setMarkers([]);
    chart.setDots(dots);
  } catch (e) {
    console.warn("markers:", e.message);
  }
}
const refreshMarkers = debounce(loadMarkers, 1000);

async function loadChart() {
  const token = ++view.chartToken;
  const tf = view.tf;
  for (const b of $("tf").querySelectorAll("button")) b.classList.toggle("on", b.dataset.tf === tf);
  $("chart-note").textContent = "";
  const loader = $("chart-loader");
  if (loader) loader.hidden = false;
  view.last = null;  // no live updates until this timeframe's history is in
  let candles;
  try {
    candles = await api(`/api/candles?tf=${tf}`);
  } catch (e) {
    if (token !== view.chartToken) return;
    $("chart-note").textContent = `· ${e.message}`;
    candles = [];
  }
  if (token !== view.chartToken) return;  // a newer timeframe was picked meanwhile
  chart.setCandles(candles, STEP[tf]);
  view.last = candles.length ? candles[candles.length - 1] : null;
  view.firstTime = candles.length ? candles[0].time : null;
  await loadMarkers();
  if (token === view.chartToken && loader) loader.hidden = true;
}

function onTick(price, ts) {
  view.price = price;
  renderPrice();
  const step = STEP[view.tf];
  const t = Math.floor(ts / step) * step;
  const last = view.last;
  if (last && t === last.time) {
    view.last = { ...last, close: price, high: Math.max(last.high, price), low: Math.min(last.low, price) };
  } else if (last && t > last.time) {
    view.last = { time: t, open: price, high: price, low: price, close: price, volume: 0 };
  } else {
    return renderLiveR();
  }
  chart.updateCandle(view.last);
  renderLiveR();
}

function onKline({ tf, candle }) {
  if (tf !== view.tf || (view.last && candle.time < view.last.time)) return;
  view.last = candle;
  chart.updateCandle(candle);
}

// ---- cards ------------------------------------------------------------------------
function setBase(account, trade, r0, p0) {
  view.rBase[account] = trade && trade.status === "OPEN" && r0 != null && p0 != null && trade.risk_usdt
    ? { r0, p0, dir: trade.side === "LONG" ? 1 : -1, qty: trade.qty_open, risk: trade.risk_usdt } : null;
}

function liveR(account) {
  const b = view.rBase[account];
  if (!b || view.price == null) return null;
  return b.r0 + (b.dir * (view.price - b.p0) * b.qty) / b.risk;
}

function renderLiveR() {
  const positions = view.state ? view.state.positions : {};
  for (const account of ["AI", "T1", "T1L"]) {
    const t = positions[account];
    if (t && t.status === "OPEN" && !view.rBase[account] && view.price != null) refreshState();  // no base yet
    const slot = document.querySelector(`[data-live-r="${account}"]`);
    if (slot) slot.replaceChildren(fmtR(liveR(account)));
    const live = document.querySelector(`[data-live-usdt="${account}"]`);  // hanya ada kalau TP dilepas
    if (live && t) live.replaceChildren(resultSpan(resultAt(t, account, view.price)));
  }
}

/** Perkiraan hasil USDT kalau posisi ditutup di `price`: sudah termasuk bagian yang ditutup, fee, dan funding
 *  sejauh ini; belum termasuk fee dan slippage saat keluar. Order yang belum terisi dihitung dari harga limit. */
function resultAt(t, account, price) {
  if (price == null) return null;
  if (t.status === "PENDING") return (t.side === "LONG" ? 1 : -1) * (price - t.entry_price) * t.qty_open;
  const b = view.rBase[account];
  return b ? b.r0 * b.risk + b.dir * (price - b.p0) * b.qty : null;
}

function resultSpan(v) {
  if (v == null) return "—";
  return el("span", { class: v > 0 ? "up" : v < 0 ? "down" : "", text: `≈ ${usd(v, true)} USDT` });
}

function tradeRows(t, account) {
  const pending = t.status === "PENDING";
  const rows = [
    [pending ? `Entry (${t.order_type.toLowerCase()})` : "Entry", fmtPrice(pending ? t.entry_price : t.fill_price)],
    ["SL", t.sl_current !== t.sl_initial ? `${fmtPrice(t.sl_current)} / awal ${fmtPrice(t.sl_initial)}` : fmtPrice(t.sl_current)],
    ["TP", t.tp == null ? (t.tp_initial != null ? `trailing / awal ${fmtPrice(t.tp_initial)}` : "trailing") : fmtPrice(t.tp)],
    ["Size · Lev", `${fmtNum(t.qty_open, 4)} BTC · ${t.leverage}x`],
    ["Margin", `${fmtNum(marginUsdt(t, t.qty_open), 2)} USDT`],
    ["Hasil di SL", resultSpan(resultAt(t, account, t.sl_current))],
    t.tp == null ? ["Hasil di harga live", el("span", { "data-live-usdt": account })]
      : ["Hasil di TP", resultSpan(resultAt(t, account, t.tp))],
  ];
  if (pending) {
    rows.push(["Kedaluwarsa", t.expires_ts ? fmtWib(t.expires_ts, true) : "—"]);
  } else {
    rows.push(["R berjalan", el("span", { class: "r-strong", "data-live-r": account })]);
    const limit = t.deadline_ts && t.filled_ts ? t.deadline_ts - t.filled_ts : null;
    rows.push(["Umur", `${fmtDuration(now() - t.filled_ts)} / ${limit ? fmtDuration(limit) : "—"}`]);
  }
  return rows;
}

function ageBar(t) {
  if (t.status !== "OPEN" || !t.deadline_ts || !t.filled_ts) return null;
  const pct = Math.min(100, Math.max(0, (100 * (now() - t.filled_ts)) / (t.deadline_ts - t.filled_ts)));
  return el("div", { class: "bar" }, el("i", { style: `width:${pct.toFixed(1)}%` }));
}

function renderAI(t) {
  const head = $("ai-head");
  const body = $("ai-body");
  if (!t) {
    head.replaceChildren("tanpa posisi");
    body.className = "empty";
    body.replaceChildren("Entry Agent menunggu setup.");
    chart.setPriceLines({});
    chart.setSetupBox(null);
    return;
  }
  head.replaceChildren(sideSpan(t.side), ` · ${t.category}`, t.status === "PENDING" ? " · menunggu fill" : "");
  body.className = "sec-body";
  const reason = t.ai_reason
    ? el("div", { class: "reason" }, el("span", { class: "who", text: "Entry Agent" }), el("div", { text: t.ai_reason })) : null;
  body.replaceChildren(...[kv(tradeRows(t, "AI")), ageBar(t), reason].filter(Boolean));  // null akan tampil sebagai teks
  const entryPrice = t.status === "PENDING" ? t.entry_price : t.fill_price;
  const trailing = t.trail_active || t.tp == null;
  const slLocked = t.sl_current != null && (t.side === "LONG" ? t.sl_current >= entryPrice : t.sl_current <= entryPrice);
  const slRef = t.sl_initial ?? t.sl_current;
  const risk = slRef != null ? Math.abs(entryPrice - slRef) : 0;
  const rr = risk > 0 && t.tp != null ? Math.abs(t.tp - entryPrice) / risk : null;
  chart.setSetupBox({
    start: t.filled_ts || t.created_ts, end: now(), entry: entryPrice, sl: t.sl_current, tp: t.tp, slLocked,
  });
  chart.setPriceLines({
    entry: entryPrice, sl: t.sl_current, tp: t.tp, trailing,
    tpTitle: rr != null ? `TP (${fmtNum(rr, 2)}R)` : "TP",
  });
}

function renderT1(t, arm, account = "T1") {
  const longOnly = account === "T1L";
  const prefix = longOnly ? "t1l" : "t1";
  const head = $(`${prefix}-head`);
  const body = $(`${prefix}-body`);
  if (!head || !body) return;
  if (t) {
    head.replaceChildren(sideSpan(t.side));
    body.className = "sec-body";
    body.replaceChildren(kv(tradeRows(t, account)));
    return;
  }
  head.replaceChildren("tanpa posisi");
  if (!arm) {
    body.className = "empty";
    body.replaceChildren("Level stop belum terpasang (menunggu close 4h).");
    return;
  }
  body.className = "sec-body";
  body.replaceChildren(kv(longOnly ? [["Stop beli (kanal 55 · 4h)", fmtPrice(arm.hi)]]
    : [["Stop beli (kanal 55 · 4h)", fmtPrice(arm.hi)], ["Stop jual", fmtPrice(arm.lo)]]));
}

function usd(v, sign = false) {
  const s = sign && v > 0 ? "+" : v < 0 ? "−" : "";
  return `${s}${fmtNum(Math.abs(v), 2)}`;
}

/** Paper balance of one account this period, with inflow (winning closes) and outflow (losing closes). */
function renderWallet(account, a) {
  const box = $(`${account.toLowerCase()}-wallet`);
  if (!box || !a) return;
  const chg = a.balance - a.start;
  const pct = a.start ? (100 * chg) / a.start : 0;
  const cls = chg > 0 ? "up" : chg < 0 ? "down" : "";
  box.replaceChildren(kv([
    ["Saldo paper", el("span", {}, `${usd(a.balance)} USDT `,
      el("span", { class: cls, text: `(${pct > 0 ? "+" : ""}${fmtNum(pct, 2)}%)` }))],
    ["Modal awal periode", `${usd(a.start)} USDT`],
    ["Inflow / Outflow", el("span", {},
      el("span", { class: a.inflow > 0 ? "up" : "", text: `+${fmtNum(a.inflow, 2)}` }), " / ",
      el("span", { class: a.outflow > 0 ? "down" : "", text: `−${fmtNum(a.outflow, 2)}` }))],
    ["Fee · funding", `${usd(a.fees)} · ${usd(a.funding)} (${a.closed} trade tutup)`],
  ]));
}

function renderBrake(b) {
  $("brake-head").textContent = `reset ${fmtWib(b.reset_ts)} WIB`;
  const pnl = b.realized_today_pct;
  const body = $("brake-body");
  body.className = "sec-body";
  body.replaceChildren(kv([
    ["Entry hari ini", `${b.entries} / ${b.max_entries}`],
    ["Rugi berturut", `${b.losing_streak} / ${b.max_losing_streak}`],
    ["PnL hari ini", el("span", {},
      el("span", { class: pnl > 0 ? "up" : pnl < 0 ? "down" : "", text: `${pnl > 0 ? "+" : ""}${fmtNum(pnl, 2)}%` }),
      ` / ${fmtNum(-b.max_daily_loss_pct, 0)}%`)],
  ]), el("div", { class: "brake-actions" },
    el("button", { class: "btn", type: "button", text: "Reset Daily Brake", onclick: resetBrake }),
    el("span", { id: "brake-msg", class: "error", role: "alert" })));
}

async function resetBrake(ev) {
  const btn = ev.currentTarget;
  if (!confirm("Reset Daily Brake? Entry, rugi berturut, rugi harian, dan cooldown SL dihitung ulang dari sekarang. "
    + "Setting dan riwayat trade tidak berubah.")) return;
  btn.disabled = true;
  try {
    renderBrake(await api("/api/brakes/reset", { body: {} }));
  } catch (e) {
    btn.disabled = false;
    const msg = $("brake-msg");
    msg.className = "error";
    msg.textContent = `Gagal: ${e.message}`;
  }
}

function applyState(state) {
  if (!state) return;
  view.state = state;
  if (state.price != null) view.price = state.price;
  renderPrice();
  const { AI, T1, T1L } = state.positions;
  view.posId = { AI: AI ? AI.id : null, T1: T1 ? T1.id : null, T1L: T1L ? T1L.id : null };
  setBase("AI", AI, AI && AI.unrealized_r, state.price);
  setBase("T1", T1, T1 && T1.unrealized_r, state.price);
  setBase("T1L", T1L, T1L && T1L.unrealized_r, state.price);
  renderAI(AI);
  renderT1(T1, state.t1_arm);
  renderT1(T1L, state.t1l_arm, "T1L");
  renderWallet("AI", state.accounts && state.accounts.AI);
  renderWallet("T1", state.accounts && state.accounts.T1);
  renderWallet("T1L", state.accounts && state.accounts.T1L);
  renderBrake(state.brakes);
  renderLiveR();
}

async function loadState() {
  try {
    applyState(await api("/api/state"));
  } catch (e) {
    console.warn("state:", e.message);
  }
}
const refreshState = throttle(loadState, 2000);

// ---- activity and summary -----------------------------------------------------------
const AI_AGENTS = new Set(["Entry Agent", "Position Manager"]);
function activityRow(a) {
  const guarded = Boolean(a.guard_reason);
  const failed = !guarded && a.level === "warn";
  // Warn tanpa guard_reason: AI gagal menjawab (Entry Agent / Position Manager) atau peringatan lain (mis. Daily Brake).
  const failTag = AI_AGENTS.has(a.actor) ? "Gagal" : "Peringatan";
  const cls = guarded ? " warn" : failed ? " fail" : "";
  return el("div", { class: `feed-row${cls}` },
    el("div", { class: "feed-top" },
      el("span", { class: "who", text: a.actor }),
      el("span", { class: "num muted", title: `${fmtWib(a.ts, true, true)} WIB`,
        text: ` · ${fmtWib(a.ts, false, true)}` }),
      failed ? el("span", { class: "fail-tag", text: failTag }) : null),
    el("div", { class: "txt", text: a.text }),
    guarded
      ? el("div", { class: "feed-guard" },
          el("span", { class: "guard-tag", text: "Ditolak Risk Guard: " }),
          fmtGuardReason(a.guard_reason, a.guard_text))
      : null);
}

function renderActivity(items) {
  const box = $("activity");
  box.replaceChildren(...(items.length ? items.map(activityRow) : [el("div", { class: "empty", text: "Belum ada aktivitas." })]));
}

function pushActivity(a) {
  const box = $("activity");
  if (box.querySelector(".empty")) box.replaceChildren();
  box.prepend(activityRow(a));
  while (box.children.length > MAX_ACTIVITY) box.lastElementChild.remove();
}

async function loadActivity() {
  try {
    renderActivity(await api(`/api/activity?limit=${MAX_ACTIVITY}`));
  } catch (e) {
    console.warn("activity:", e.message);
  }
}

function statRow(label, s) {
  return el("tr", {},
    el("td", { class: "who", text: label }),
    el("td", { class: "r num", "data-label": "Trade", text: String(s.trades) }),
    el("td", { class: "r num", "data-label": "Win", text: s.trades ? `${fmtNum(s.win_rate, 0)}%` : "—" }),
    el("td", { class: "r", "data-label": "Total R" }, s.trades ? fmtR(s.total_r, "") : "—"),
    el("td", { class: "r num", "data-label": "PF", text: s.pf == null ? "—" : fmtNum(s.pf, 2) }));
}

async function loadSummary() {
  let perf;
  try {
    perf = await api("/api/performance?period=current");
  } catch (e) {
    console.warn("performance:", e.message);
    return;
  }
  const mvh = perf.manage_vs_hold.total;
  $("summary").replaceChildren(el("table", { class: "table-blocks" },
    el("thead", {}, el("tr", {},
      el("th", {}), el("th", { class: "r", text: "Trade" }), el("th", { class: "r", text: "Win" }),
      el("th", { class: "r", text: "Total R" }), el("th", { class: "r", text: "PF" }))),
    el("tbody", {},
      el("tr", { class: "group-row" }, el("td", { colspan: "5", text: "Akun AI" })),
      statRow("AI", perf.stats.AI),
      el("tr", {},
        el("td", { class: "muted sub", text: "Position Manager vs tahan" }),
        el("td", { class: "r num", "data-label": "Trade", text: String(mvh.trades) }),
        el("td", {}),
        el("td", { class: "r", "data-label": "Selisih R", title: `aktual ${fmtNum(mvh.actual_r)}R, jika ditahan ${fmtNum(mvh.hold_r)}R` },
          mvh.trades ? fmtR(mvh.delta_r, "") : "—"),
        el("td", {})),
      el("tr", { class: "group-row" }, el("td", { colspan: "5", text: "Tanpa AI · pembanding" })),
      statRow("T1 Baseline", perf.stats.T1),
      perf.stats.T1L ? statRow("T1-LONG", perf.stats.T1L) : null)));
}

let summaryDue = false;
const refreshAfterTrade = debounce(() => {
  loadState();
  loadMarkers();
  if (summaryDue) {
    summaryDue = false;
    loadSummary();
  }
}, 500);

function onPosition({ account, trade }) {
  const prev = view.posId[account];
  const cur = trade ? trade.id : null;
  view.posId[account] = cur;
  if (cur == null || (prev != null && prev !== cur)) summaryDue = true;  // a trade closed (or expired)
  refreshAfterTrade();
}

// ---- wiring -------------------------------------------------------------------------
$("tf").addEventListener("click", (ev) => {
  const tf = ev.target.dataset && ev.target.dataset.tf;
  if (!tf || tf === view.tf) return;
  view.tf = tf;
  localStorage.setItem(TF_KEY, tf);
  loadChart();
});
bindDotsToggle($("dots-toggle"), $("chart"));
$("chart-reset").addEventListener("click", () => chart.resetView());

let opened = false;
function onMessage({ type, data }) {
  onStatusMessage(type, data);
  switch (type) {
    case "open":  // after a reconnect, refill whatever was missed
      if (opened) {
        loadChart();
        loadState();
        loadActivity();
      }
      opened = true;
      break;
    case "tick":
      onTick(data.price, data.ts);
      break;
    case "kline":
      onKline(data);
      break;
    case "activity":
      pushActivity(data);
      refreshMarkers();
      break;
    case "position":
      onPosition(data);
      break;
    default:
      break;
  }
}

async function main() {
  const state = await initShell();
  applyState(state);
  await Promise.all([loadChart(), loadActivity(), loadSummary(), loadChange24h()]);
  startStatusCard();
  connectWs(onMessage);
  setInterval(loadState, STATE_POLL_MS);
  setInterval(loadChange24h, 5 * 60 * 1000);
}

main();
