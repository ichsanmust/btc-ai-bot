// Dashboard status line: one quiet line while all is well, a red or bright box when something needs attention.
// "Rincian" opens what the bot is doing now and what it checks next.
// Data from GET /api/status; live updates from WS events (tick, process, position, activity, status).
import { actionLabel, triggerLabel } from "/static/labels.js";
import { api, el, fmtWib } from "/static/shell.js";

const POLL_MS = 15_000;
const STATUS_LABEL = {
  ACCEPTED: "diterima", REJECTED: "ditolak Risk Guard", FAILED: "gagal", NO_ACTION: "", PENDING: "menunggu Risk Guard",
};

const TICK_STALE_S = 60;  // sama dengan FEED_STALE_S di bot/engine/runner.py

const view = { data: null, health: null, error: null, skew: 0, lastTick: null, loading: false, timer: null };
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
  return [fmtWib(d.ts, true), actionLabel(d.action), status, d.latency_ms != null ? secs(d.latency_ms) : null]
    .filter(Boolean).join(", ");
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

/** Masalah yang perlu dilihat pemilik: "bad" = ada yang rusak, "warn" = bot sengaja atau sementara tidak entry. */
function problems(d, age) {
  const bad = [];
  const warn = [];
  if (view.error) bad.push(`Status gagal dimuat (${view.error})`);
  if (view.health && view.health.loops_ok === false) bad.push("Proses bot bermasalah, cek log");
  if (age == null) bad.push("Belum ada harga masuk");
  else if (view.health && view.health.feed_late) bad.push(`Harga telat ${fmtCountdown(age)}, keputusan baru menunggu harga terkini`);
  else if (age > TICK_STALE_S) bad.push(`Data harga berhenti sejak ${fmtWib(nowS() - age)} WIB (${fmtCountdown(age)} lalu)`);
  else if (!d.feed.connected) bad.push("Feed WebSocket putus, harga diambil lewat REST");
  for (const [agent, last] of Object.entries(d.last)) {
    if (last && last.status === "FAILED") {
      bad.push(last.no_data ? `Cek ${agent} pukul ${fmtWib(last.ts)} WIB dilewati, data pasar gagal diambil`
        : `${agent} gagal menjawab pukul ${fmtWib(last.ts)} WIB`);
    }
  }
  if (!d.bot_enabled) warn.push("Bot nonaktif: tidak ada entry baru, posisi terbuka tetap dijaga");
  else if (d.next_ai.blocked) warn.push(`Entry ditahan. ${d.next_ai.blocked}`);
  return { bad, warn };
}

function render() {
  const d = view.data;
  if (!d) return;
  const llm = d.llm_today;
  $("status-body").replaceChildren(
    el("div", { class: "st-grid" }, [
      ...row("Feed", "", "st-feed"),
      ...row("AI sekarang", "", "st-busy"),
      ...row("Cek AI berikutnya", "", "st-next"),
      ...row("Entry Agent terakhir", lastText(d.last["Entry Agent"])),
      ...row("Position Manager terakhir", lastText(d.last["Position Manager"])),
      ...(d.planner ? row("AI Perencana", "", "st-plan") : []),
      ...(d.spike ? row("Lonjakan", `${d.spike.note}${d.spike.next_ts != null ? `, cek ${fmtWib(d.spike.next_ts)} WIB` : ""}`) : []),
      ...row("T1 Baseline", `${d.t1.note}, cek 4h ${fmtWib(d.t1.next_ts)} WIB`),
      ...(d.t1l ? row("T1-LONG", `${d.t1l.note}, cek 4h ${fmtWib(d.t1l.next_ts)} WIB`) : []),
      ...row("LLM hari ini", `${llm.calls} panggilan, ${llm.failed} gagal, rata-rata ${secs(llm.avg_latency_ms)}`),
      ...row("Pantauan", d.watch.length ? d.watch.map((w) => el("div", {}, ...linkTradeIds(w))) : "tidak ada"),
    ]));
  tickClock();
}

/** Ganti isi hanya kalau teksnya berubah, supaya link di dalamnya tidak kehilangan fokus tiap detik. */
function setText(node, text) {
  if (node.dataset.text === text) return;
  node.dataset.text = text;
  node.replaceChildren(...linkTradeIds(text));
}

// Re-renders only the time-dependent values once a second.
function tickClock() {
  const d = view.data;
  if (!d) {
    if (view.error) {
      $("status").className = "status bad";
      setText($("st-line"), `Status gagal dimuat (${view.error})`);
    }
    return;
  }
  const now = nowS();
  const last = view.lastTick ?? (d.feed.last_tick_age_s != null ? d.now - d.feed.last_tick_age_s : null);
  const age = last != null ? Math.max(0, Math.round(now - last)) : null;
  setText($("st-feed"), `${d.feed.source}, harga terakhir ${age != null ? `${age} dtk lalu` : "belum ada"}`);

  const busy = d.ai_busy;
  const calling = (b, who) => `${who} memanggil AI… ${Math.max(0, Math.round(now - b.started_ts))} dtk (${triggerLabel(b.trigger).toLowerCase()})`;
  const plan = d.planner;
  const planBusy = plan?.ai_busy;
  const planText = planBusy
    ? calling(planBusy, planBusy.agent === "AI Perencana" ? planBusy.agent : `${planBusy.agent} AI Perencana`) : "";
  const busyText = [busy ? calling(busy, busy.agent) : "", planText].filter(Boolean).join(". ");
  setText($("st-busy"), busyText || (d.bot_enabled ? "menunggu jadwal" : "bot nonaktif"));
  if (plan) {
    const check = plan.next_ts != null ? `, cek ${fmtWib(plan.next_ts)} WIB` : "";
    setText($("st-plan"), `${plan.note}${check}${planBusy ? ", sedang memanggil AI" : ""}`);
    if (plan.next_ts != null && now > plan.next_ts + 8 && !planBusy) scheduleLoad(5000);
  }

  const n = d.next_ai;
  let next = n.note;
  let line = `Semua normal. ${n.note[0].toUpperCase()}${n.note.slice(1)}`;
  if (n.ts != null) {
    next = `${fmtWib(n.ts)} WIB (${fmtCountdown(n.ts - now)} lagi), ${n.agent}: ${n.note}`;
    if (n.blocked) next += ` (ditahan: ${n.blocked})`;
    line = `Semua normal. Cek AI berikutnya ${fmtWib(n.ts)} WIB: ${n.note}`;
    if (now > n.ts + 8 && !busy) scheduleLoad(0);  // the check ran: fetch the new schedule
  }
  setText($("st-next"), next);

  const { bad, warn } = problems(d, age);
  $("status").className = `status ${bad.length ? "bad" : warn.length ? "warn" : "ok"}`;
  // Posisi AI Perencana dan Lonjakan ikut disebut di baris yang selalu terlihat.
  const held = plan?.note.startsWith("menjaga posisi ") ? `AI Perencana ${plan.note.replace("posisi ", "")}` : "";
  const follows = d.spike?.note.startsWith("mengikuti ") ? `Lonjakan ${d.spike.note}` : "";
  const main = [...bad, ...warn].join(". ") || (busyText ? `Semua normal. ${busyText}` : line);
  setText($("st-line"), [main, held, follows].filter(Boolean).join(". "));
}

async function load() {
  if (view.loading) return;
  view.loading = true;
  try {
    const d = await api("/api/status");
    view.skew = d.now - Date.now() / 1000;
    view.data = d;
    view.lastTick = null;
    view.error = null;
    render();
  } catch (e) {
    if (e.status !== 401) {
      view.error = e.message;
      tickClock();
    }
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
        if (data.account !== "AIP") view.data.ai_busy = data.ai;
        else if (view.data.planner) view.data.planner.ai_busy = data.ai;
        tickClock();
      }
      if (!data.ai) scheduleLoad(1000);  // a call finished: refresh "terakhir" and counters
      break;
    case "status":
      view.health = data;
      scheduleLoad(1500);
      break;
    case "open":
    case "position":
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
