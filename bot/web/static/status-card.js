// Dashboard "Status sistem" card: what the bot is doing now and what it checks next.
// Data from GET /api/status; live updates from WS events (tick, process, position, activity, status).
import { api, el, fmtWib } from "/static/shell.js";

const POLL_MS = 15_000;
const STATUS_LABEL = {
  ACCEPTED: "diterima", REJECTED: "ditolak Risk Guard", FAILED: "gagal", NO_ACTION: "", PENDING: "menunggu Risk Guard",
};

const view = { data: null, skew: 0, lastTick: null, loading: false, timer: null };
const $ = (id) => document.getElementById(id);
const nowS = () => Date.now() / 1000 + view.skew;  // server clock

function fmtCountdown(sec) {
  if (sec == null) return "—";
  sec = Math.max(0, Math.round(sec));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  return h > 0 ? `${h}j ${String(m).padStart(2, "0")}m` : `${m}m ${String(s).padStart(2, "0")}d`;
}

function secs(ms) {
  return ms == null ? "—" : `${(ms / 1000).toFixed(1)} dtk`;
}

function lastText(d) {
  if (!d) return "belum ada";
  const status = STATUS_LABEL[d.status] ?? d.status;
  return [fmtWib(d.ts, true), d.action, status, d.latency_ms != null ? secs(d.latency_ms) : null]
    .filter(Boolean).join(" · ");
}

function row(k, v, id) {
  return [el("span", { class: "k", text: k }), el("span", { class: "v", id }, v)];
}

/** Turns trade ID references (#id) into clickable pill badges linking to /audit#trade=<id> (XSS-safe). */
function linkTradeIds(text) {
  if (!text) return [];
  return String(text).split(/(#\d+)/g).filter(Boolean).map((part) => {
    const m = /^#(\d+)$/.exec(part);
    if (!m) return part;
    return el("a", {
      class: "pos-badge num",
      href: `/audit#trade=${m[1]}`,
      title: `Lihat detail posisi #${m[1]} di Audit`,
      text: part,
    });
  });
}

function render() {
  const d = view.data;
  const body = $("status-body");
  if (!d) return;
  body.className = "sec-body";
  const llm = d.llm_today;
  const t1 = d.t1;
  body.replaceChildren(
    el("div", { class: "kv status-kv" }, [
      ...row("Feed", "", "st-feed"),
      ...row("AI sekarang", "", "st-busy"),
      ...row("Cek AI berikutnya", "", "st-next"),
      ...row("Entry Agent terakhir", lastText(d.last["Entry Agent"])),
      ...row("Position Mgr terakhir", lastText(d.last["Position Manager"])),
      ...row("T1 Baseline", `cek 4h ${fmtWib(t1.next_ts)} WIB · ${t1.note}`),
      ...(d.t1l ? row("T1-LONG", `cek 4h ${fmtWib(d.t1l.next_ts)} WIB · ${d.t1l.note}`) : []),
      ...row("LLM hari ini", `${llm.calls} panggilan · ${llm.failed} gagal · rata-rata ${secs(llm.avg_latency_ms)}`),
    ]),
    el("div", { class: `status-watch${d.watch.length ? " active" : ""}` }, d.watch.length
      ? d.watch.map((w) => el("div", { class: "note" }, ...linkTradeIds(w)))
      : [el("div", { class: "note", text: "Tidak ada pantauan khusus saat ini." })]),
  );
  tickClock();
}

// Re-renders only the time-dependent values once a second.
function tickClock() {
  const d = view.data;
  if (!d || !$("st-feed")) return;
  const now = nowS();
  const last = view.lastTick ?? (d.feed.last_tick_age_s != null ? d.now - d.feed.last_tick_age_s : null);
  const age = last != null ? Math.max(0, Math.round(now - last)) : null;
  $("st-feed").textContent = `${d.feed.source} · tick ${age != null ? `${age} dtk lalu` : "belum ada"}`;

  const busy = d.ai_busy;
  $("st-busy").textContent = busy
    ? `${busy.agent} memanggil AI… ${Math.max(0, Math.round(now - busy.started_ts))} dtk (${busy.trigger})`
    : (d.bot_enabled ? "menunggu jadwal" : "bot nonaktif");

  const n = d.next_ai;
  let next = n.note;
  if (n.ts != null) {
    next = `${fmtWib(n.ts)} WIB · dalam ${fmtCountdown(n.ts - now)} · ${n.agent}: ${n.note}`;
    if (n.blocked) next += ` (ditahan: ${n.blocked})`;
    if (now > n.ts + 8 && !busy) scheduleLoad(0);  // the check ran: fetch the new schedule
  }
  $("st-next").replaceChildren(...linkTradeIds(next));
}

async function load() {
  if (view.loading) return;
  view.loading = true;
  try {
    const d = await api("/api/status");
    view.skew = d.now - Date.now() / 1000;
    view.data = d;
    view.lastTick = null;
    render();
  } catch (e) {
    if (e.status !== 401) $("status-head").textContent = `gagal memuat: ${e.message}`;
  } finally {
    view.loading = false;
  }
}

function scheduleLoad(ms) {
  if (view.timer) return;
  view.timer = setTimeout(() => {
    view.timer = null;
    load();
  }, ms);
}

export function onStatusMessage(type, data) {
  switch (type) {
    case "tick":
      view.lastTick = data.ts;
      break;
    case "process":
      if (view.data) {
        view.data.ai_busy = data.ai;
        tickClock();
      }
      if (!data.ai) scheduleLoad(1000);  // a call finished: refresh "terakhir" and counters
      break;
    case "open":
    case "position":
    case "status":
    case "activity":
      scheduleLoad(1500);
      break;
    default:
      break;
  }
}

export function startStatusCard() {
  load();
  setInterval(load, POLL_MS);
  setInterval(tickClock, 1000);
}
