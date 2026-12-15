// Shared page shell: navigation, REST helper, live WebSocket, formatters (spec 6.10-6.11).
// Satu-satunya tempat warna di JS (spec 5.1); nilainya sama dengan token di app.css.
export const PALETTE = {
  bg: "#000000", surface: "#16181c", line: "#2f3336", text: "#e7e9ea", muted: "#71767b",
  up: "#00ba7c", down: "#f4212e", accent: "#1d9bf0",
  grid: "rgba(231, 233, 234, 0.05)",
  upVol: "rgba(0, 186, 124, 0.35)", downVol: "rgba(244, 33, 46, 0.35)",
};
const WIB_OFFSET = 7 * 3600;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"];
const TABS = [["/", "Dashboard"], ["/audit", "Audit"], ["/performance", "Performa"], ["/settings", "Setting"]];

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

/** Human-readable Indonesian explanation for Risk Guard / Daily Brake rejection codes. */
export function fmtGuardReason(raw) {
  if (!raw) return "";
  if (raw.startsWith("reverse: ")) {
    const inner = raw.slice(9);
    const desc = GUARD_REASON[inner];
    return desc ? `Balik arah ditolak: ${desc} (${inner})` : raw;
  }
  const desc = GUARD_REASON[raw];
  return desc ? `${desc} (${raw})` : raw;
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
  const text = `${nav.bot.textContent} · ${nav.feed.textContent}`;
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

/** Renders the nav into <header id="nav"> and loads /api/state once; resolves to that state (or null). */
export async function initShell() {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.getRegistrations()
      .then((regs) => regs.forEach((r) => r.unregister()))
      .catch(() => {});
  }
  const host = document.getElementById("nav");
  const here = location.pathname.replace(/\/+$/, "") || "/";
  const pageName = { "/": "dashboard", "/audit": "audit", "/performance": "performance", "/settings": "settings" }[here];
  if (pageName) document.body.classList.add("page-" + pageName);
  nav.bot = el("span", { class: "stat", text: "Bot …" });
  nav.feed = el("span", { class: "stat", text: "Menyambung…" });
  nav.dot = el("span", { class: "nav-dot", role: "img", title: "Bot … · Menyambung…", "aria-label": "Bot … · Menyambung…" });
  nav.price = el("span", { class: "num nav-price", text: "—" });
  nav.priceWrap = el("span", { class: "nav-pricewrap" }, "BTC ", nav.price);
  const cachedBase = Number(sessionStorage.getItem("btcbot.base24"));
  if (cachedBase > 0) nav.base24 = cachedBase;
  const tabs = (cls, label) => el("nav", { class: cls, "aria-label": label },
    TABS.map(([href, label]) => el("a", { class: `tab${href === here ? " on" : ""}`, href, text: label })));
  host.replaceWith(el("header", { class: "nav", id: "nav" },
    el("span", { class: "brand", text: "BTC AI Bot" }),
    el("span", { class: "mode", text: "paper" }),
    tabs("tabs", "Menu utama"),
    el("div", { class: "nav-right" },
      nav.bot, nav.feed,
      nav.priceWrap,
      nav.dot,
      el("button", { class: "linkbtn", type: "button", text: "Logout", onclick: logout }))));
  document.body.append(tabs("bottom-nav", "Menu bawah"));
  renderBot();
  renderFeed();
  try {
    const state = await api("/api/state");
    setBotEnabled(state.bot_enabled);
    setNavPrice(state.price);
    api("/api/candles?tf=1h").then((c) => {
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
