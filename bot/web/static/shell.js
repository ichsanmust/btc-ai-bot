// Shared page shell: navigation, REST helper, live WebSocket, formatters (spec 6.10-6.11).
// Satu-satunya tempat warna di JS (spec 5.1); nilainya sama dengan token di app.css.
export const PALETTE = {
  bg: "#000000", card: "#131312", surface: "#1e1e1c", line: "#33322e", text: "#eeece6", muted: "#969187",
  up: "#1fd17f", down: "#ff5a4f", accent: "#f7931a", manage: "#b794ff",
  soft: "#bfbbb1", lineStrong: "#524f48",
  orbitVolume: "#3fb6ff", orbitSpike: "#b06bff", orbitPlan: "#ff6fb5",
  grid: "rgba(238, 236, 230, 0.05)",
  upVol: "rgba(31, 209, 127, 0.3)", downVol: "rgba(255, 90, 79, 0.3)",
};
const WIB_OFFSET = 7 * 3600;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"];
// Halaman, label, dan ikon menu bawah di HP (garis 24x24).
const TABS = [
  ["/", "Dashboard", "M7 4v3M7 15v5M17 3v5M17 16v4M5 7h4v8H5zM15 8h4v8h-4z"],
  ["/process", "Proses", "M3 12h4l3-7 4 14 3-7h4"],
  ["/audit", "Audit", "M4 6h2M4 12h2M4 18h2M10 6h10M10 12h10M10 18h10"],
  ["/performance", "Performa", "M4 20h16M5 14l4-5 4 3 6-7"],
  ["/settings", "Setting", "M4 7h9M19 7h1M4 17h1M11 17h9M19 7a3 3 0 1 1-6 0a3 3 0 1 1 6 0M11 17a3 3 0 1 1-6 0a3 3 0 1 1 6 0"],
];

// ---- DOM helper ---------------------------------------------------------------
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

// ---- formatters -----------------------------------------------------------------
const MINUS = "−";

export function fmtNum(v, digits = 2) {
  if (v == null || !Number.isFinite(Number(v))) return "—";
  const s = Math.abs(Number(v)).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return Number(v) < 0 ? MINUS + s : s;
}

export function fmtPrice(v) {
  return fmtNum(v, 1);
}

/** R multiple as a span: 2 decimals, explicit sign, class up/down. */
export function fmtR(v, suffix = "R") {
  if (v == null || !Number.isFinite(Number(v))) return el("span", { class: "num muted", text: "—" });
  const n = Number(v);
  const sign = n > 0 ? "+" : "";
  return el("span", { class: `num ${n > 0 ? "up" : n < 0 ? "down" : ""}`, text: sign + fmtNum(n, 2) + suffix });
}

/** Margin yang dipakai untuk `qty` BTC, dari harga fill (atau harga limit selama menunggu fill). */
export function marginUsdt(t, qty) {
  const price = t.fill_price ?? t.entry_price;
  return t.leverage && price != null ? (qty * price) / t.leverage : null;
}

/** Unix seconds (UTC) to WIB text: "HH:MM" (or "HH:MM:SS"), optionally prefixed with "13 Des ". */
export function fmtWib(ts, withDate = false, withSeconds = false) {
  if (ts == null) return "—";
  const d = new Date((Number(ts) + WIB_OFFSET) * 1000);
  const hms = `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`
    + (withSeconds ? `:${String(d.getUTCSeconds()).padStart(2, "0")}` : "");
  return withDate ? `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${hms}` : hms;
}

/** Duration in seconds as "3j 12m". */
export function fmtDuration(sec) {
  if (sec == null || sec < 0) return "—";
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return h > 0 ? `${h}j ${m}m` : `${m}m`;
}

/** Penjelasan kode penolakan datang dari server (`guard_text`); tanpa itu tampilkan kode apa adanya. */
export function fmtGuardReason(raw, text) {
  if (!raw) return "";
  return text || raw;
}

// ---- REST -------------------------------------------------------------------------
export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

/** fetch wrapper: same-origin cookies, JSON in/out, 401 sends the browser to /login. */
export async function api(path, opts = {}) {
  const init = { credentials: "same-origin", method: opts.method || (opts.body !== undefined ? "POST" : "GET"),
                 headers: { Accept: "application/json", ...(opts.headers || {}) } };
  if (opts.body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(opts.body);
  }
  const res = await fetch(path, init);
  if (res.status === 401 && !opts.noRedirect) {
    location.assign("/login");
    throw new ApiError(401, "not authenticated");
  }
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    const detail = data && typeof data.detail === "string" ? data.detail : `HTTP ${res.status}`;
    throw new ApiError(res.status, detail);
  }
  return data;
}

// ---- dialog ---------------------------------------------------------------------------
/** Dialog konfirmasi aplikasi; hasilnya true bila disetujui. */
/** `message`: satu teks, atau beberapa paragraf dalam daftar. */
export function confirmDialog(title, message, confirmLabel = "Lanjutkan", danger = false) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (ok) => {
      if (settled) return;
      settled = true;
      dlg.close();
      dlg.remove();
      resolve(ok);
    };
    const cancelBtn = el("button", { class: "btn", type: "button", text: "Batal", onclick: () => finish(false) });
    const okBtn = el("button", { class: `btn ${danger ? "danger" : "primary"}`, type: "button", text: confirmLabel, onclick: () => finish(true) });
    const dlg = el("dialog", { class: "modal" },
      el("div", { class: "modal-body" },
        el("h3", { class: "modal-title", text: title }),
        ...[message].flat().map((text) => el("p", { class: "modal-text", text }))),
      el("div", { class: "modal-actions" }, cancelBtn, okBtn));
    dlg.addEventListener("cancel", (ev) => { ev.preventDefault(); finish(false); });
    dlg.addEventListener("click", (ev) => { if (ev.target === dlg) finish(false); });
    document.body.append(dlg);
    dlg.showModal();
    okBtn.focus();
  });
}

// ---- nav ----------------------------------------------------------------------------
const nav = { bot: null, feed: null, dot: null, price: null, priceWrap: null, base24: null, botEnabled: null, health: null, wsOpen: false };

function renderBot() {
  if (!nav.bot) return;
  let label = "Bot …";
  let ok = false;
  if (nav.botEnabled === false) label = "Bot nonaktif";
  else if (nav.health && nav.health.loops_ok === false) label = "Bot bermasalah";
  else if (nav.botEnabled) { label = "Bot aktif"; ok = true; }
  nav.bot.textContent = label;
  nav.bot.classList.toggle("ok", ok);
  renderDot();
}

/** Satu titik gabungan untuk header HP: penuh jika bot aktif dan feed live. */
function renderDot() {
  if (!nav.dot || !nav.bot || !nav.feed) return;
  const ok = nav.bot.classList.contains("ok") && nav.feed.classList.contains("ok");
  nav.dot.classList.toggle("ok", ok);
  const text = `${nav.bot.textContent}, ${nav.feed.textContent}`;
  nav.dot.title = text;
  nav.dot.setAttribute("aria-label", text);
}

function renderFeed() {
  if (!nav.feed) return;
  const live = nav.wsOpen && !!(nav.health && nav.health.feed_connected);
  nav.feed.textContent = !nav.wsOpen ? "Menyambung…" : live ? "Feed live" : "Feed putus";
  nav.feed.classList.toggle("ok", live);
  renderDot();
}

export function setNavPrice(price) {
  if (!nav.price || price == null) return;
  nav.price.textContent = fmtPrice(price);
  if (nav.priceWrap && nav.base24 > 0) {
    nav.priceWrap.classList.toggle("is-up", price > nav.base24);
    nav.priceWrap.classList.toggle("is-down", price < nav.base24);
  }
}

export function setBotEnabled(enabled) {
  nav.botEnabled = enabled;
  renderBot();
}

async function logout() {
  try {
    await api("/api/logout", { body: {}, noRedirect: true });
  } finally {
    location.assign("/login");
  }
}

function tabIcon(d) {
  const NS = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(NS, "svg");
  icon.setAttribute("viewBox", "0 0 24 24");
  icon.setAttribute("aria-hidden", "true");
  icon.append(document.createElementNS(NS, "path"));
  icon.firstChild.setAttribute("d", d);
  return icon;
}

/** Renders the nav into <header id="nav"> and loads /api/state once; resolves to that state (or null). */
export async function initShell() {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.getRegistrations()
      .then((regs) => regs.forEach((r) => r.unregister()))
      .catch(() => {});
  }
  const host = document.getElementById("nav");
  const here = location.pathname.replace(/\/+$/, "") || "/";
  const pageName = { "/": "dashboard", "/process": "process", "/audit": "audit", "/performance": "performance", "/settings": "settings" }[here];
  if (pageName) document.body.classList.add("page-" + pageName);
  nav.bot = el("span", { class: "stat", text: "Bot …" });
  nav.feed = el("span", { class: "stat", text: "Menyambung…" });
  nav.dot = el("span", { class: "nav-dot", role: "img", title: "Bot …, Menyambung…", "aria-label": "Bot …, Menyambung…" });
  nav.price = el("span", { class: "num nav-price", text: "—" });
  nav.priceWrap = el("span", { class: "nav-pricewrap" }, "BTC ", nav.price);
  const cachedBase = Number(sessionStorage.getItem("btcbot.base24"));
  if (cachedBase > 0) nav.base24 = cachedBase;
  const tabs = (cls, label, icons = false) => el("nav", { class: cls, "aria-label": label },
    TABS.map(([href, text, d]) => el("a", { class: `tab${href === here ? " on" : ""}`, href, ...(href === here ? { "aria-current": "page" } : {}) },
      icons ? tabIcon(d) : null, text)));
  host.replaceWith(el("header", { class: "nav", id: "nav" },
    el("span", { class: "brand", text: "BTC AI Bot" }),
    el("span", { class: "mode", text: "Paper" }),
    tabs("tabs", "Menu utama"),
    el("div", { class: "nav-right" },
      nav.bot, nav.feed,
      nav.priceWrap,
      nav.dot,
      el("button", { class: "linkbtn", type: "button", text: "Logout", onclick: logout }))));
  document.body.append(tabs("bottom-nav", "Menu bawah", true));
  renderBot();
  renderFeed();
  try {
    const state = await api("/api/state");
    setBotEnabled(state.bot_enabled);
    setNavPrice(state.price);
    api("/api/candles?tf=1h&limit=25").then((c) => {
      if (Array.isArray(c) && c.length >= 25 && c[c.length - 25].close > 0) {
        nav.base24 = c[c.length - 25].close;
        sessionStorage.setItem("btcbot.base24", String(nav.base24));
        setNavPrice(state.price);
      }
    }).catch(() => {});
    return state;
  } catch (e) {
    if (e.status !== 401) console.warn("state:", e.message);
    return null;
  }
}

// ---- WebSocket ------------------------------------------------------------------------
const CLOSE_UNAUTHORIZED = 4401;

/** Opens /ws, reconnects with backoff, drives the nav indicators; calls onMessage({type, data}). */
export function connectWs(onMessage) {
  let delay = 1000;
  const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`;

  function open() {
    const ws = new WebSocket(url);
    ws.addEventListener("open", () => {
      delay = 1000;
      nav.wsOpen = true;
      renderFeed();
      onMessage({ type: "open", data: null });
    });
    ws.addEventListener("message", (ev) => {
      let msg;
      try {
        msg = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (msg.type === "resync") msg = { type: "open", data: null };  // ada pesan yang hilang: muat ulang
      if (msg.type === "tick") setNavPrice(msg.data.price);
      if (msg.type === "status") {
        nav.health = msg.data;
        renderFeed();
        renderBot();
      }
      onMessage(msg);
    });
    ws.addEventListener("close", (ev) => {
      nav.wsOpen = false;
      renderFeed();
      onMessage({ type: "close", data: null });
      if (ev.code === CLOSE_UNAUTHORIZED) {
        location.assign("/login");
        return;
      }
      setTimeout(open, delay);
      delay = Math.min(delay * 2, 15000);
    });
  }

  open();
}
