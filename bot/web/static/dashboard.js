// Dashboard (spec 6.10): price and position of the picked AI account first, then status line, chart, account comparison, Daily Brake, activity.
import { bindDotsToggle, createCandleChart } from "/static/chart.js";
import { CLOSE_KINDS, accountLabel, activityText, categoryLabel, isSpikeTrail, reducedText, scenarioLabel, triggerLabel } from "/static/labels.js";
import { onStatusMessage, startStatusCard } from "/static/status-card.js";
import { api, confirmDialog, connectWs, el, fmtDuration, fmtGuardReason, fmtNum, fmtPrice, fmtR, fmtWib, initShell, marginUsdt, PALETTE } from "/static/shell.js";

const STEP = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400 };
const TF_KEY = "btcbot.tf";
const ACCOUNT_KEY = "btcbot.account";
const PICKABLE = ["AI", "AIP", "SPK"];  // akun yang bisa ditampilkan di chart
const MAX_ACTIVITY = 50;
const STATE_POLL_MS = 30000;
const ACTION_LABEL = {
  HOLD: "TAHAN", TIGHTEN_SL: "PERKETAT SL", PARTIAL_CLOSE: "TUTUP 50%", RELEASE_TP: "LEPAS TP",
  CLOSE_NOW: "TUTUP", SL_MOVED: "SL", TP_RELEASED: "LEPAS TP", PARTIAL: "TUTUP 50%", AI_CLOSE: "TUTUP", MANUAL: "TUTUP", SPIKE_FLIP: "TUTUP", PERIOD_END: "TUTUP",
  ADD: "Tambah posisi",
};
const STATUS_LABEL = { PENDING: "menunggu Risk Guard", ACCEPTED: "diterima", REJECTED: "ditolak Risk Guard", FAILED: "gagal", NO_ACTION: "tanpa aksi" };

const $ = (id) => document.getElementById(id);
const now = () => Math.floor(Date.now() / 1000);

const view = {
  tf: STEP[localStorage.getItem(TF_KEY)] ? localStorage.getItem(TF_KEY) : "15m",
  last: null,          // last candle on the chart
  firstTime: null,
  chartToken: 0,
  state: null,
  price: null,
  // Akun yang ditampilkan. null sampai pemilik pernah memilih atau posisi pertama kali dimuat.
  account: PICKABLE.includes(localStorage.getItem(ACCOUNT_KEY)) ? localStorage.getItem(ACCOUNT_KEY) : null,
  rBase: { AI: null, AIP: null, SPK: null, T1: null, T1L: null },  // {r0, p0, dir, qty, risk}: R is linear in price
  posId: { AI: null, AIP: null, SPK: null, T1: null, T1L: null },  // last seen active trade id per account
  perf: null,          // /api/performance of the current period (comparison table)
  openAccounts: new Set(),  // account rows whose details are open
  base24: null,        // close of the 1h candle 24 candles back (for the 24h change)
};
const ACCOUNTS = [{ key: "AI", name: "AI" }, { key: "AIP", name: "AI Perencana" }, { key: "SPK", name: "Lonjakan" },
  { key: "T1", name: "T1 Baseline" }, { key: "T1L", name: "T1-LONG" }];
const chart = createCandleChart($("chart"), { step: STEP[view.tf] });
const picked = () => view.account || "AI";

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
    const c = await api("/api/candles?tf=1h&limit=25");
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
  const text = d.action === "TIGHTEN_SL" && p.new_stop_loss != null ? `${label} ke ${fmtPrice(p.new_stop_loss)}` : label;
  const price = p.new_stop_loss ?? p.price ?? null;
  const reason = (p && p.reason) || "";
  return {
    time: d.ts, price, kind: "manage",
    who: d.agent, timeText: `${fmtWib(d.ts, true, true)} WIB`,
    title: `${text}, ${st} (${triggerLabel(d.trigger).toLowerCase()})`,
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
      body: [t.ai_reason || `SL ${fmtPrice(t.sl_initial)} dan TP ${fmtPrice(t.tp_initial)}`, reducedText(e.detail?.reduced)].filter(Boolean).join(" "),
    };
  }
  if (CLOSE_KINDS.includes(e.kind)) {
    const r = e.detail.r;
    const rText = r == null ? "" : ` (${r > 0 ? "+" : ""}${fmtNum(r, 2)}R)`;
    const kind = r == null ? "exit" : r >= 0 ? "exit-up" : "exit-down";
    return {
      time: e.ts, price: e.price, kind, who: e.actor, timeText,
      title: `Keluar ${e.kind} @ ${fmtPrice(e.price)}${rText}`,
      tone: r == null ? "" : r > 0 ? "up" : r < 0 ? "down" : "", body: "",
    };
  }
  if (e.kind === "ADDED") {
    const d = e.detail || {};
    return {
      time: e.ts, price: e.price, kind: "action", who: e.actor, timeText, tone: "", body: "",
      title: `Tambah ${fmtNum(d.qty, 4)} BTC @ ${fmtPrice(e.price)}, SL ${fmtPrice(d.old_sl)} ke ${fmtPrice(d.new_sl)}`,
    };
  }
  if (e.kind === "PARTIAL" || e.kind === "SL_MOVED" || e.kind === "TP_RELEASED") {
    const d = e.detail || {};
    const title = e.kind === "SL_MOVED" ? `SL ${fmtPrice(d.old)} → ${fmtPrice(d.new)}${d.asked == null ? "" : ` (AI meminta ${fmtPrice(d.asked)}, terlalu dekat dengan harga)`}`
      : e.kind === "TP_RELEASED" ? `lepas TP ${fmtPrice(d.old_tp)}, lalu SL ${fmtPrice(d.old_sl)} → ${fmtPrice(d.new_sl)}`
      : `tutup ${fmtNum(d.qty, 4)} BTC @ ${fmtPrice(e.price)}`;
    return {
      time: e.ts, price: e.price ?? d.new ?? d.new_sl ?? null, kind: "action",
      who: e.actor, timeText, title, tone: "", body: "",
    };
  }
  return null;
}

async function loadMarkers() {
  const activeId = view.posId[picked()];
  if (view.firstTime == null || activeId == null) {
    chart.setMarkers([]);
    chart.setDots([]);
    return;
  }
  try {
    const detail = await api(`/api/trades/${activeId}`);
    if (activeId !== view.posId[picked()]) return;  // akun diganti atau posisi berubah selagi memuat
    const t = detail.trade;
    const dots = [
      ...detail.events.filter((e) => !isSpikeTrail(e, t)).map((e) => eventDot(e, t)),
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
    $("chart-note").textContent = e.message;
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
  for (const account of ACCOUNTS.map((a) => a.key)) {
    const t = positions[account];
    if (!t) continue;
    if (t.status === "OPEN" && !view.rBase[account] && view.price != null) refreshState();  // no base yet
    for (const slot of document.querySelectorAll(`[data-live-r="${account}"]`)) slot.replaceChildren(fmtR(liveR(account)));
    for (const slot of document.querySelectorAll(`[data-live-usdt="${account}"]`)) {
      slot.replaceChildren(resultSpan(resultAt(t, account, view.price)));
    }
  }
  if (positions[picked()]) moveTrack(positions[picked()]);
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

function ageText(t) {
  const limit = t.deadline_ts && t.filled_ts ? t.deadline_ts - t.filled_ts : null;
  return `${fmtDuration(now() - t.filled_ts)}${limit ? ` dari maks ${fmtDuration(limit)}` : ""}`;
}

/** Harga masuk; posisi yang sudah ditambah menampilkan rata-rata, harga pertama, dan waktu tambahnya. */
function entryRows(t) {
  const pending = t.status === "PENDING";
  if (t.added_ts == null) {
    return [[pending ? `Entry (${t.order_type.toLowerCase()})` : "Entry", fmtPrice(pending ? t.entry_price : t.fill_price)]];
  }
  return [["Entry rata-rata", fmtPrice(t.fill_price)], ["Entry pertama", fmtPrice(t.base_price)],
    ["Ditambah", fmtWib(t.added_ts, true)]];
}

/** Ukuran dan waktu posisi, sama untuk semua akun. */
function sizeRows(t) {
  return [
    ["Size (leverage)", `${fmtNum(t.qty_open, 4)} BTC (${t.leverage}x)`],
    ["Margin", `${fmtNum(marginUsdt(t, t.qty_open), 2)} USDT`],
    t.status === "PENDING" ? ["Kedaluwarsa", t.expires_ts ? fmtWib(t.expires_ts, true) : "—"] : ["Umur", ageText(t)],
  ];
}

function ageBar(t) {
  if (t.status !== "OPEN" || !t.deadline_ts || !t.filled_ts) return null;
  const pct = Math.min(100, Math.max(0, (100 * (now() - t.filled_ts)) / (t.deadline_ts - t.filled_ts)));
  return el("div", { class: "bar" }, el("i", { style: `width:${pct.toFixed(1)}%` }));
}

// ---- headline: AI position next to the price ----------------------------------------------
/** Letak harga di antara SL (0) dan TP (1); LONG dan SHORT sama-sama rugi di kiri, untung di kanan. */
function trackPos(t, price) {
  const end = t.tp ?? t.tp_initial;
  if (price == null || end == null || end === t.sl_current) return null;
  return Math.min(1, Math.max(0, (price - t.sl_current) / (end - t.sl_current)));
}

function moveTrack(t) {
  const mark = document.querySelector(".track-now");
  const at = trackPos(t, view.price);
  if (!mark) return;
  mark.hidden = at == null;
  if (at != null) mark.style.left = `${(100 * at).toFixed(2)}%`;
}

/** Isi headline AI Perencana tanpa posisi: belum dinyalakan, menunggu rencana, atau skenario yang dipantau. */
function planStatus() {
  const p = view.state.planner;
  if (!p.switched_on) {
    return [el("div", { class: "muted" }, "AI Perencana belum dinyalakan ",
      el("a", { class: "pos-badge", href: "/settings", text: "Buka Setting" }))];
  }
  const halted = p.enabled ? null : "Bot nonaktif, tidak ada entry";
  const note = halted ? el("div", { class: "muted", text: halted }) : null;
  if (!p.scenarios.length) return [note || el("div", { class: "muted", text: "Menunggu rencana berikutnya" })];
  return [note, el("div", { class: "hl-plan" }, p.scenarios.map((sc) => el("div", {},
    el("div", {}, sideSpan(sc.side), " zona ", el("span", { class: "num", text: fmtPrice(sc.zone_low) }),
      " sampai ", el("span", { class: "num", text: fmtPrice(sc.zone_high) }),
      ", konfirmasi ", el("span", { class: "num", text: fmtPrice(sc.confirm_price) })),
    el("div", { class: "muted", text: scenarioLabel(sc.state) }))))];
}

const SPIKE_WAIT = "Menunggu lonjakan atau tembus volume kuat";

/** Isi headline Lonjakan tanpa posisi. */
function spikeStatus() {
  const p = view.state.spike;
  if (!p.switched_on) {
    return [el("div", { class: "muted" }, "Lonjakan belum dinyalakan ",
      el("a", { class: "pos-badge", href: "/settings", text: "Buka Setting" }))];
  }
  return [el("div", { class: "muted", text: p.enabled ? SPIKE_WAIT : "Bot nonaktif, tidak ada entry" })];
}

function renderHeadline(t) {
  const account = picked();
  const name = accountLabel(account);
  const pos = $("hl-pos");
  const track = $("hl-track");
  $("headline").setAttribute("aria-label", `Harga dan posisi ${name}`);
  if (!t) {
    pos.replaceChildren(el("div", { class: "label", text: `Posisi ${name}` }),
      el("div", { class: "hl-none", text: "Tanpa posisi" }),
      ...(account === "AIP" ? planStatus().filter(Boolean) : account === "SPK" ? spikeStatus()
        : [el("div", { class: "muted", text: "Entry Agent menunggu setup." })]));
    track.hidden = true;
    return;
  }
  const pending = t.status === "PENDING";
  const entry = pending ? t.entry_price : t.fill_price;
  pos.replaceChildren(
    el("div", { class: "label" }, `Posisi ${name} `, sideSpan(t.side), " ",
      el("a", { class: "pos-badge num", href: `/audit#trade=${t.id}`, title: "Lihat di Audit", text: `#${t.id}` })),
    pending
      ? el("div", { class: "hl-none" }, "Menunggu terisi di ", el("span", { class: "num", text: fmtPrice(entry) }))
      : el("div", { class: "price-row" }, el("span", { class: "hl-r", "data-live-r": account }),
        el("span", { class: "hl-usdt num", "data-live-usdt": account })));
  const split = 100 * (trackPos(t, entry) ?? 0);
  const end = (label, price, cls) => el("div", { class: `track-end ${cls}` },
    el("span", { class: "num" }, `${label} `, el("b", { text: fmtPrice(price) })),
    el("span", { class: "num" }, resultSpan(resultAt(t, account, price))));
  track.hidden = false;
  track.replaceChildren(
    el("div", { class: "track", role: "img",
      "aria-label": `${t.tp == null && t.tp_initial == null ? `SL ${fmtPrice(t.sl_current)}, tanpa TP`
        : `Harga di antara SL ${fmtPrice(t.sl_current)} dan ${t.tp == null ? "TP awal" : "TP"} ${fmtPrice(t.tp ?? t.tp_initial)}`}` },
      el("i", { class: "track-loss", style: `width:${split.toFixed(2)}%` }),
      el("i", { class: "track-gain", style: `width:${(100 - split).toFixed(2)}%` }),
      el("i", { class: "track-now", hidden: true })),
    el("div", { class: "track-ends" },
      end("SL", t.sl_current, ""),
      t.tp == null ? el("div", { class: "track-end right" }, el("span", { text: t.tp_initial == null ? "Tanpa TP" : "TP dilepas" }), el("span", { class: "muted", text: "trailing stop aktif" }))
        : end("TP", t.tp, "right")));
}

/** Tombol pemilik: tutup posisi atau batalkan order limit, selalu dengan konfirmasi. */
function manualActions(t, pending) {
  const msg = el("span", { class: "error", role: "alert" });
  const label = pending ? "Batalkan order" : "Tutup posisi";
  return el("div", { class: "ai-actions" },
    el("button", { class: "btn", type: "button", text: label, onclick: async (ev) => {
      const btn = ev.currentTarget;
      const name = accountLabel(t.account);
      const again = t.account === "AIP" ? "AI Perencana tetap aktif dan bisa menulis rencana baru; matikan lewat Setting."
        : t.account === "SPK" ? "Lonjakan tetap aktif dan bisa masuk lagi pada lonjakan berikutnya; matikan lewat Setting."
        : "Bot tetap aktif dan bisa masuk lagi pada pengecekan jam berikutnya. Untuk menghentikan entry baru, matikan bot di Setting.";
      if (!await confirmDialog(`${label} ${name} ${t.side} #${t.id}?`,
        pending ? `Order limit ${t.side} akun ${name} di ${fmtPrice(t.entry_price)} ditarik. ${again}`
          : `Posisi ${t.side} akun ${name} ditutup di harga pasar sekarang. ${again}`, label)) return;
      btn.disabled = true;
      msg.textContent = "";
      try {
        await api(`/api/trades/${t.id}/${pending ? "cancel" : "close"}`, { body: {} });
        await loadState();
      } catch (e) {
        btn.disabled = false;
        msg.textContent = `Gagal: ${e.message}`;
      }
    } }), msg);
}

function renderAI(t) {
  renderHeadline(t);
  const name = accountLabel(picked());
  const agent = picked() === "AI" ? "Entry Agent" : name;
  $("leg-entry").textContent = agent;
  $("ai-card").hidden = !t;
  if (!t) {
    chart.setPriceLines({});
    chart.setSetupBox(null);
    return;
  }
  const pending = t.status === "PENDING";
  $("ai-title").textContent = `Rincian posisi ${name}`;
  $("ai-head").textContent = categoryLabel(t.category);
  const reason = t.ai_reason
    ? el("div", { class: "reason" }, el("span", { class: "who", text: picked() === "SPK" ? "Alasan masuk" : `Alasan ${agent}` }), el("div", { text: t.ai_reason })) : null;
  $("ai-body").replaceChildren(...[kv([
    ...entryRows(t),
    ["SL awal", fmtPrice(t.sl_initial)],
    t.tp_initial == null ? ["TP", "Tanpa TP"] : ["TP awal", fmtPrice(t.tp_initial)],
    ...sizeRows(t),
  ]), ageBar(t), reason, manualActions(t, pending)].filter(Boolean));  // null akan tampil sebagai teks
  const entryPrice = t.status === "PENDING" ? t.entry_price : t.fill_price;
  const trailing = t.trail_active || t.tp == null;
  const slLocked = t.sl_current != null && (t.side === "LONG" ? t.sl_current >= entryPrice : t.sl_current <= entryPrice);
  const slRef = t.sl_initial ?? t.sl_current;
  const first = t.base_price ?? entryPrice;  // jarak R selalu dari harga masuk pertama
  const risk = slRef != null ? Math.abs(first - slRef) : 0;
  const rr = risk > 0 && t.tp != null ? Math.abs(t.tp - first) / risk : null;
  chart.setSetupBox({
    start: t.filled_ts || t.created_ts, end: now(), entry: entryPrice, sl: t.sl_current, tp: t.tp, slLocked,
  });
  chart.setPriceLines({
    entry: entryPrice, sl: t.sl_current, tp: t.tp, trailing,
    tpTitle: rr != null ? `TP (${fmtNum(rr, 2)}R)` : "TP",
  });
}

/** Zona skenario di chart: hanya saat AI Perencana dipilih, menyala, dan belum punya posisi. */
function renderZones() {
  const p = view.state.planner;
  const show = picked() === "AIP" && !view.state.positions.AIP && p.switched_on;
  chart.setZones(show ? p.scenarios.map((sc) => ({
    low: sc.zone_low, high: sc.zone_high, confirm: sc.confirm_price, side: sc.side, label: `Zona ${sc.side}`,
  })) : []);
}

/** Semua bagian yang mengikuti pilihan akun. */
function renderPicked() {
  for (const b of $("acct").querySelectorAll("button")) {
    const key = b.dataset.account;
    const active = key === picked();
    const open = Boolean(view.state.positions[key]);
    b.classList.toggle("on", active);
    b.setAttribute("aria-pressed", String(active));
    b.classList.toggle("has-pos", open);
    if (open) b.setAttribute("aria-label", `${accountLabel(key)}, ada posisi`);
    else b.removeAttribute("aria-label");
  }
  renderAI(view.state.positions[picked()]);
  renderZones();
  renderBrakes();
}

function usd(v, sign = false) {
  const s = sign && v > 0 ? "+" : v < 0 ? "−" : "";
  return `${s}${fmtNum(Math.abs(v), 2)}`;
}

// ---- account comparison: AI, T1 Baseline, T1-LONG ------------------------------------------
function signClass(v) {
  return v > 0 ? "up" : v < 0 ? "down" : "";
}

function accountRow({ key, name }, open) {
  const t = view.state.positions[key];
  const a = view.state.accounts[key];
  const s = view.perf && view.perf.stats[key];
  const pct = a.start ? (100 * (a.balance - a.start)) / a.start : 0;
  const toggle = () => {
    if (!view.openAccounts.delete(key)) view.openAccounts.add(key);
    renderAccounts();
  };
  return el("tr", { class: "acc-row" },
    el("td", {}, el("button", { class: "acc-btn", type: "button", "data-acc": key, "aria-expanded": String(open), onclick: toggle, text: name })),
    el("td", { "data-label": "Posisi" }, !t ? el("span", { class: "muted", text: "tidak ada" })
      : el("span", {}, sideSpan(t.side), t.status === "PENDING" ? " menunggu terisi" : "")),
    el("td", { class: "r", "data-label": "Berjalan" }, t && t.status === "OPEN" ? el("span", { "data-live-r": key }) : "—"),
    el("td", { class: "r", "data-label": "Saldo" }, el("span", { class: "num", text: `${fmtNum(a.balance, 2)} ` }),
      el("span", { class: `num ${signClass(pct)}`, text: `${pct > 0 ? "+" : ""}${fmtNum(pct, 2)}%` })),
    el("td", { class: "r num", "data-label": "Trade", text: s ? String(s.trades) : "—" }),
    el("td", { class: "r num", "data-label": "Win", text: s && s.trades ? `${fmtNum(s.win_rate, 0)}%` : "—" }),
    el("td", { class: "r", "data-label": "Total" }, s && s.trades ? fmtR(s.total_r) : "—"),
    el("td", { class: "r num", "data-label": "PF", text: !s || s.pf == null ? "—" : fmtNum(s.pf, 2) }));
}

function accountDetail({ key }) {
  const t = view.state.positions[key];
  const a = view.state.accounts[key];
  const arm = key === "T1" ? view.state.t1_arm : key === "T1L" ? view.state.t1l_arm : null;
  const rows = [];
  if (t && key !== "AI") {  // posisi AI sudah dirinci di atas dan di kartunya sendiri
    rows.push(...entryRows(t),
      ["SL", el("span", {}, `${fmtPrice(t.sl_current)} `, resultSpan(resultAt(t, key, t.sl_current)))],
      ["TP", t.tp == null ? `${t.tp_initial == null ? "tanpa TP" : "dilepas"}, trailing stop aktif` : el("span", {}, `${fmtPrice(t.tp)} `, resultSpan(resultAt(t, key, t.tp)))],
      ...sizeRows(t));
  } else if (!t && key === "AIP") {
    const p = view.state.planner;
    if (!p.switched_on) rows.push(["Skenario", "belum dinyalakan"]);
    else if (!p.scenarios.length) rows.push(["Skenario", "menunggu rencana berikutnya"]);
    else {
      rows.push(...p.scenarios.map((sc) => [`Skenario ${sc.side}`,
        `zona ${fmtPrice(sc.zone_low)} sampai ${fmtPrice(sc.zone_high)}, konfirmasi ${fmtPrice(sc.confirm_price)}. ${scenarioLabel(sc.state)}`]));
    }
  } else if (!t && key === "SPK") {
    const p = view.state.spike;
    rows.push(["Keadaan", !p.switched_on ? "belum dinyalakan" : p.enabled ? SPIKE_WAIT.toLowerCase() : "bot nonaktif"]);
  } else if (!t && key !== "AI") {
    if (!arm) rows.push(["Level stop", "menunggu candle 4h tutup"]);
    else {
      rows.push(["Stop beli (kanal 55, 4h)", fmtPrice(arm.hi)]);
      if (key === "T1") rows.push(["Stop jual", fmtPrice(arm.lo)]);
    }
  }
  rows.push(["Modal awal", `${fmtNum(a.start, 2)} USDT`],
    ["Untung / rugi trade", el("span", {}, el("span", { class: a.inflow > 0 ? "up" : "", text: usd(a.inflow, true) }), " / ",
      el("span", { class: a.outflow > 0 ? "down" : "", text: usd(-a.outflow) }))],
    ["Fee / funding", `${usd(a.fees)} / ${usd(a.funding)} USDT`]);
  return el("tr", { class: "acc-detail" }, el("td", { colspan: "8" }, kv(rows)));
}

function renderAccounts() {
  if (!view.state || !view.state.accounts) return;
  const box = $("accounts");
  const focused = box.contains(document.activeElement) ? document.activeElement.dataset.acc : null;
  const mvh = view.perf && view.perf.manage_vs_hold.total;
  box.replaceChildren(el("table", { class: "table-blocks table-acc" },
    el("thead", {}, el("tr", {}, ["Akun", "Posisi", "Berjalan", "Saldo (USDT)", "Trade", "Win", "Total", "PF"].map((h, i) =>
      el("th", { class: i > 1 ? "r" : "", text: h })))),
    el("tbody", {}, ACCOUNTS.filter(({ key }) => view.state.accounts[key]).flatMap((acc) => {
      const open = view.openAccounts.has(acc.key);
      return open ? [accountRow(acc, true), accountDetail(acc)] : [accountRow(acc, false)];
    }))),
  mvh && mvh.trades ? el("p", { class: "acc-note" }, "Dibanding menahan posisi sampai SL/TP awal, Position Manager menghasilkan ",
    fmtR(mvh.delta_r), ` dari ${mvh.trades} trade AI.`) : "");
  if (focused) box.querySelector(`[data-acc="${focused}"]`)?.focus();
  renderLiveR();
}

/** Semua kartu selalu tampil, tidak mengikuti pilihan akun. */
function renderBrakes() {
  for (const account of Object.keys(view.state.brakes)) renderBrake(account);
}

function brakeNote(account) {
  if (account === "AIP" && !view.state.planner.switched_on) {
    return el("p", { class: "muted brake-stop", text: "AI Perencana belum dinyalakan di Setting." });
  }
  if (account === "SPK" && !view.state.spike.switched_on) {
    return el("p", { class: "muted brake-stop", text: "Lonjakan belum dinyalakan di Setting." });
  }
  return null;
}

function renderBrake(account) {
  const b = view.state.brakes[account];
  $(`brake-head-${account}`).textContent = `reset ${fmtWib(b.reset_ts)} WIB`;
  const pnl = b.realized_today_pct;
  const body = $(`brake-body-${account}`);
  body.className = "sec-body";
  body.replaceChildren(...[kv([
    ["Entry hari ini", `${b.entries} / ${b.max_entries}`],
    ["Rugi berturut", `${b.losing_streak} / ${b.max_losing_streak}`],
    ["PnL hari ini", el("span", {},
      el("span", { class: pnl > 0 ? "up" : pnl < 0 ? "down" : "", text: `${pnl > 0 ? "+" : ""}${fmtNum(pnl, 2)}%` }),
      ` / ${fmtNum(-b.max_daily_loss_pct, 0)}%`)],
  ]), brakeNote(account),
  el("div", { class: "brake-actions" },
    el("button", { class: "btn", type: "button", text: "Reset Daily Brake",
      "aria-label": `Reset Daily Brake ${accountLabel(account)}`, onclick: (ev) => resetBrake(ev, account) }),
    el("span", { id: `brake-msg-${account}`, class: "error", role: "alert" }))].filter(Boolean));
}

async function resetBrake(ev, account) {
  const btn = ev.currentTarget;
  const text = account === "AI"
    ? "Entry, rugi berturut, rugi harian, dan cooldown SL akun AI dihitung ulang dari sekarang."
    : `Entry, rugi berturut, dan rugi harian ${accountLabel(account)} dihitung ulang dari sekarang.`;
  if (!await confirmDialog(`Reset Daily Brake ${accountLabel(account)}?`, `${text} Akun lain, Setting, dan riwayat trade tidak berubah.`, "Reset")) return;
  btn.disabled = true;
  try {
    view.state.brakes = await api(`/api/brakes/reset?account=${account}`, { body: {} });
    renderBrakes();
    renderHeadline(view.state.positions[picked()]);
  } catch (e) {
    btn.disabled = false;
    $(`brake-msg-${account}`).textContent = `Gagal: ${e.message}`;
  }
}

function applyState(state) {
  if (!state) return;
  view.state = state;
  if (state.price != null) view.price = state.price;
  renderPrice();
  for (const { key } of ACCOUNTS) {
    const t = state.positions[key];
    view.posId[key] = t ? t.id : null;
    setBase(key, t, t && t.unrealized_r, state.price);
  }
  // Pilihan awal: akun yang punya posisi (AI Perencana, lalu Lonjakan), tanpa posisi AI.
  if (!view.account) view.account = ["AIP", "SPK"].find((key) => state.positions[key]) ?? "AI";
  renderPicked();
  renderAccounts();
  renderLiveR();
}

// Bagian yang gagal dimuat: layar masih berisi data lama, jadi katakan sejak kapan.
const loads = { state: { name: "posisi dan akun" }, activity: { name: "aktivitas" }, summary: { name: "performa" } };

function markLoad(key, ok) {
  const part = loads[key];
  part.failed = !ok;
  if (ok) part.at = Date.now() / 1000;
  const failed = Object.values(loads).filter((p) => p.failed);
  const box = $("load-note");
  box.hidden = !failed.length;
  if (!failed.length) return;
  $("load-text").textContent = `Gagal memuat ${failed.map((p) => (p.at ? `${p.name} (data terakhir ${fmtWib(p.at)} WIB)` : p.name)).join(", ")}.`;
}

$("load-retry").addEventListener("click", async (ev) => {
  const btn = ev.currentTarget;
  btn.disabled = true;
  await Promise.all([loads.state.failed && loadState(), loads.activity.failed && loadActivity(), loads.summary.failed && loadSummary()]);
  btn.disabled = false;
});

async function loadState() {
  try {
    applyState(await api("/api/state"));
    markLoad("state", true);
  } catch (e) {
    console.warn("state:", e.message);
    markLoad("state", false);
  }
}
const refreshState = throttle(loadState, 2000);

// ---- activity and period stats -----------------------------------------------------------
const AI_AGENTS = new Set(["Entry Agent", "Position Manager", "AI Perencana"]);
function activityRow(a) {
  const guarded = Boolean(a.guard_reason);
  const failed = !guarded && a.level === "warn";
  // Warn tanpa guard_reason: AI gagal menjawab (Entry Agent / Position Manager) atau peringatan lain (mis. Daily Brake).
  const failTag = AI_AGENTS.has(a.actor) ? "Gagal" : "Peringatan";
  const cls = guarded ? " warn" : failed ? " fail" : "";
  const account = a.account ? accountLabel(a.account) : null;
  const agent = AI_AGENTS.has(a.actor);  // selain AI, nama akun menggantikan nama pelaku
  return el("div", { class: `feed-row${cls}` },
    el("div", { class: "feed-top" },
      el("span", { class: "who", text: account && !agent ? account : a.actor }),
      account && agent && account !== a.actor ? el("span", { class: "muted", text: account }) : null,
      a.trade_id != null ? el("a", { class: "pos-badge num", href: `/audit#trade=${a.trade_id}`,
        title: `Lihat trade #${a.trade_id} di Audit`, text: `#${a.trade_id}` }) : null,
      el("span", { class: "num muted", title: `${fmtWib(a.ts, true, true)} WIB`,
        text: fmtWib(a.ts, false, true) }),
      failed ? el("span", { class: "fail-tag", text: failTag }) : null),
    el("div", { class: "txt", text: activityText(a.text) }),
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
    markLoad("activity", true);
  } catch (e) {
    console.warn("activity:", e.message);
    markLoad("activity", false);
  }
}

async function loadSummary() {
  try {
    view.perf = await api("/api/performance?period=current");
    markLoad("summary", true);
  } catch (e) {
    console.warn("performance:", e.message);
    markLoad("summary", false);
    return;
  }
  renderAccounts();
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
$("acct").addEventListener("click", (ev) => {
  const btn = ev.target.closest("button[data-account]");
  if (!btn || !view.state) return;
  view.account = btn.dataset.account;
  localStorage.setItem(ACCOUNT_KEY, view.account);
  renderPicked();
  renderLiveR();
  chart.setDots([]);
  loadMarkers();
});

function onPlan({ account, scenarios }) {
  if (account !== "AIP" || !view.state) return;
  view.state.planner.scenarios = scenarios;
  if (scenarios.length && !view.state.planner.switched_on) refreshState();  // baru dinyalakan
  renderHeadline(view.state.positions[picked()]);
  renderZones();
  renderAccounts();
  renderLiveR();
}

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
    case "plan":
      onPlan(data);
      break;
    default:
      break;
  }
}

async function main() {
  const shell = initShell();
  const rest = [loadActivity(), loadSummary(), loadChange24h()];  // tidak menunggu /api/state
  const state = await shell;
  applyState(state);
  markLoad("state", !!state);
  await Promise.all([loadChart(), ...rest]);
  startStatusCard();
  connectWs(onMessage);
  setInterval(loadState, STATE_POLL_MS);
  setInterval(loadChange24h, 5 * 60 * 1000);
}

main();
