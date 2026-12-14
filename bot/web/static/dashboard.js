// Dashboard (spec 6.10): live chart, AI / T1 / Daily Brake cards, recent activity, period summary.
import { createCandleChart } from "/static/chart.js";
import { onStatusMessage, startStatusCard } from "/static/status-card.js";
import { api, connectWs, el, fmtDuration, fmtNum, fmtPrice, fmtR, fmtWib, initShell } from "/static/shell.js";

const STEP = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400 };
const TF_KEY = "btcbot.tf";
const MAX_ACTIVITY = 50;
const STATE_POLL_MS = 30000;
const COLORS = { up: "#26a69a", down: "#ef5350", text: "#d1d4dc", muted: "#787b86" };
const ACTION_LABEL = { SL_MOVED: "SL", TP_RELEASED: "LEPAS TP", PARTIAL: "TUTUP 50%", AI_CLOSE: "TUTUP" };

const $ = (id) => document.getElementById(id);
const now = () => Math.floor(Date.now() / 1000);

const view = {
  tf: STEP[localStorage.getItem(TF_KEY)] ? localStorage.getItem(TF_KEY) : "15m",
  last: null,          // last candle on the chart
  firstTime: null,
  chartToken: 0,
  state: null,
  price: null,
  rBase: { AI: null, T1: null },  // {r0, p0, dir, qty, risk}: R is linear in price
  posId: { AI: null, T1: null },  // last seen active trade id per account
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

// ---- chart ------------------------------------------------------------------------
function markerFrom(m) {
  const kind = (m.text.split(": ")[1] || "").split(" @")[0];
  if (m.kind === "ENTRY") {
    const long = m.side === "LONG";
    return { time: m.time, position: long ? "belowBar" : "aboveBar", shape: long ? "arrowUp" : "arrowDown",
             color: long ? COLORS.up : COLORS.down, text: m.side };
  }
  if (m.kind === "EXIT") return { time: m.time, position: "inBar", shape: "circle", color: COLORS.muted, text: kind };
  if (!m.text.startsWith("Position Manager:")) return null;  // actions: Position Manager only
  return { time: m.time, position: "aboveBar", shape: "square", color: COLORS.text, text: ACTION_LABEL[kind] || kind };
}

async function loadMarkers() {
  if (view.firstTime == null) return;
  try {
    const rows = await api(`/api/markers?account=AI&start=${view.firstTime}&end=${now()}`);
    chart.setMarkers(rows.map(markerFrom).filter(Boolean));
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
}

function onTick(price, ts) {
  view.price = price;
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
  for (const account of ["AI", "T1"]) {
    const t = positions[account];
    if (t && t.status === "OPEN" && !view.rBase[account] && view.price != null) refreshState();  // no base yet
    const slot = document.querySelector(`[data-live-r="${account}"]`);
    if (slot) slot.replaceChildren(fmtR(liveR(account)));
  }
}

function tradeRows(t, account) {
  const pending = t.status === "PENDING";
  const rows = [
    [pending ? `Entry (${t.order_type.toLowerCase()})` : "Entry", fmtPrice(pending ? t.entry_price : t.fill_price)],
    ["SL", t.sl_current !== t.sl_initial ? `${fmtPrice(t.sl_current)} / awal ${fmtPrice(t.sl_initial)}` : fmtPrice(t.sl_current)],
    ["TP", t.tp == null ? "trailing" : fmtPrice(t.tp)],
    ["Size · Lev", `${fmtNum(t.qty_open, 4)} · ${t.leverage}x`],
  ];
  if (pending) {
    rows.push(["Kedaluwarsa", t.expires_ts ? fmtWib(t.expires_ts, true) : "—"]);
  } else {
    rows.push(["R berjalan", el("span", { "data-live-r": account })]);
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
    return;
  }
  head.replaceChildren(sideSpan(t.side), ` · ${t.category}`, t.status === "PENDING" ? " · menunggu fill" : "");
  body.className = "card-body";
  body.replaceChildren(kv(tradeRows(t, "AI")), ageBar(t),
    t.ai_reason ? el("div", { class: "reason" }, el("span", { class: "who", text: "Entry Agent: " }), t.ai_reason) : null);
  chart.setPriceLines({ entry: t.status === "PENDING" ? t.entry_price : t.fill_price, sl: t.sl_current, tp: t.tp,
                        trailing: t.trail_active || t.tp == null });
}

function renderT1(t, arm) {
  const head = $("t1-head");
  const body = $("t1-body");
  if (t) {
    head.replaceChildren(sideSpan(t.side));
    body.className = "card-body";
    body.replaceChildren(kv(tradeRows(t, "T1")));
    return;
  }
  head.replaceChildren("tanpa posisi");
  if (!arm) {
    body.className = "empty";
    body.replaceChildren("Level stop belum terpasang (menunggu close 4h).");
    return;
  }
  body.className = "card-body";
  body.replaceChildren(kv([["Stop beli (kanal 55 · 4h)", fmtPrice(arm.hi)], ["Stop jual", fmtPrice(arm.lo)]]));
}

function renderBrake(b) {
  $("brake-head").textContent = `reset ${fmtWib(b.reset_ts)} WIB`;
  const pnl = b.realized_today_pct;
  const body = $("brake-body");
  body.className = "card-body";
  body.replaceChildren(kv([
    ["Entry hari ini", `${b.entries} / ${b.max_entries}`],
    ["Rugi berturut", `${b.losing_streak} / ${b.max_losing_streak}`],
    ["PnL hari ini", el("span", {},
      el("span", { class: pnl > 0 ? "up" : pnl < 0 ? "down" : "", text: `${pnl > 0 ? "+" : ""}${fmtNum(pnl, 2)}%` }),
      ` / ${fmtNum(-b.max_daily_loss_pct, 0)}%`)],
  ]));
}

function applyState(state) {
  if (!state) return;
  view.state = state;
  if (state.price != null) view.price = state.price;
  const { AI, T1 } = state.positions;
  view.posId = { AI: AI ? AI.id : null, T1: T1 ? T1.id : null };
  setBase("AI", AI, AI && AI.unrealized_r, state.price);
  setBase("T1", T1, T1 && T1.unrealized_r, state.price);
  renderAI(AI);
  renderT1(T1, state.t1_arm);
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
function activityRow(a) {
  return el("div", { class: `feed-row${a.level === "warn" ? " warn" : ""}` },
    el("span", { class: "num muted", title: fmtWib(a.ts, true), text: fmtWib(a.ts) }),
    el("span", { class: "who", text: a.actor }),
    el("span", { class: "txt", text: a.text }));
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
    el("td", { text: label }),
    el("td", { class: "r num", text: String(s.trades) }),
    el("td", { class: "r num", text: s.trades ? `${fmtNum(s.win_rate, 0)}%` : "—" }),
    el("td", { class: "r" }, s.trades ? fmtR(s.total_r, "") : "—"),
    el("td", { class: "r num", text: s.pf == null ? "—" : fmtNum(s.pf, 2) }));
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
  $("summary").replaceChildren(el("table", {},
    el("thead", {}, el("tr", {},
      el("th", {}), el("th", { class: "r", text: "Trade" }), el("th", { class: "r", text: "Win" }),
      el("th", { class: "r", text: "Total R" }), el("th", { class: "r", text: "PF" }))),
    el("tbody", {},
      statRow("AI", perf.stats.AI),
      statRow("T1 Baseline", perf.stats.T1),
      el("tr", {},
        el("td", { class: "muted", text: "AI manajemen vs tahan" }),
        el("td", { class: "r num", text: String(mvh.trades) }),
        el("td", {}),
        el("td", { class: "r", title: `aktual ${fmtNum(mvh.actual_r)}R, jika ditahan ${fmtNum(mvh.hold_r)}R` },
          mvh.trades ? fmtR(mvh.delta_r, "") : "—"),
        el("td", {})))));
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
  await Promise.all([loadChart(), loadActivity(), loadSummary()]);
  startStatusCard();
  connectWs(onMessage);
  setInterval(loadState, STATE_POLL_MS);
}

main();
