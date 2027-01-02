// Halaman Proses: apa yang sedang dikerjakan bot. Hanya membaca; judul keadaan selalu dari server (/api/process).
// Keadaan, tahap, dan posisi milik akun AI yang dipilih; linimasa, jadwal, dan aturan untuk semua.
import { infoIcon } from "/static/info.js";
import { accountLabel, scenarioLabel } from "/static/labels.js";
import { isCalmStop, MAX_ROWS, mayRefetchPast, messageTracker, pickRun, plain, rememberRun, timelineList,
  TRIGGER_LABEL } from "/static/process-logic.js";
import { ORBITS } from "/static/scene-common.js";
import { FIELDS } from "/static/setting-fields.js";
import { api, connectWs, el, fmtPrice, fmtR, fmtWib, initShell } from "/static/shell.js";

const ACCOUNT_KEY = "btcbot.account";  // sama dengan Dashboard
const SCENE_KEY = "btcbot.scenePaused";
const NAMES_KEY = "btcbot.sceneNames";
const ACCOUNTS = ["AI", "AIP", "SPK"];
const MAX_RUNS = 20;  // dua akun AI
const REFETCH_MS = 500;
const POLL_MS = 60000;
const POSITION_MS = 10000;  // R dan jarak pemicu disegarkan paling cepat tiap sekian selama ada posisi
const MAX_PRICE_MINUTES = 1440;
const NEW_RULE_S = 7 * 86400;
// Ruang kontrol, dicoba berurutan: 3D, lalu 2D bila WebGL tidak ada atau Three.js gagal dimuat.
const SCENE_MODULES = ["/static/process-scene.js", "/static/process-scene-2d.js"];
const SCENE_PRELOAD = [SCENE_MODULES[0], "/static/vendor/three.module.min.js?v=170"];
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");

const HEADLINE_LABEL = { load: "Memuat", problem: "Masalah", ai: "AI menjawab", off: "Nonaktif", blocked: "Ditahan",
  position: "Posisi terbuka", order: "Order menunggu", wait: "Menunggu" };
const STAGE_LABEL = { wait: "Menunggu", run: "Berjalan", pass: "Lolos", stop: "Berhenti", skip: "Dilewati" };
const EVENT_LABEL = { job: "Jadwal", ai: "AI", rule: "Aturan", order: "Order", scenario: "Skenario", setting: "Setting" };
const SOURCE_LABEL = { setting: "Setting", code: "Kode", ai: "Kode, dinilai AI" };
const AI_STAGES = ["entry", "plan", "manage"];
const LOADING = { state: "load", title: "Memuat\u2026", detail: "", next_ts: null };

const $ = (id) => document.getElementById(id);
const fieldInfo = new Map(FIELDS.map((f) => [f.key, f.info]));

const view = {
  data: null,
  offset: 0,        // jam server dikurangi jam perangkat (detik)
  connected: true,
  lastData: null,   // jam server saat data terakhir diterima
  // null sampai pemilik pernah memilih atau data pertama datang
  account: ACCOUNTS.includes(localStorage.getItem(ACCOUNT_KEY)) ? localStorage.getItem(ACCOUNT_KEY) : null,
  live: { AI: null, AIP: null, SPK: null },   // {account, kind, trigger, started_ts, ended_ts, stages: [{id, name, state, text, ts}]}
  names: { AI: null, AIP: null, SPK: null },  // urutan dan nama tahap tiap akun, dari API
  busyMsgs: { AI: 0, AIP: 0, SPK: 0 },     // jumlah pesan `process`: jawaban API yang tersusul tidak mengubah busy
  busy: { AI: null, AIP: null, SPK: null },   // pemanggilan AI yang sedang berjalan
  runs: new Map(),  // run yang sudah selesai, untuk linimasa
  events: [],       // dari server, terbaru dulu
  prices: new Map(),  // menit -> {ts, count}: harga diringkas di browser
  price: null,
  paused: false,
  filter: "all",
  openGroups: new Set(),
  openRules: new Set(),
  drawn: {},        // bagian -> JSON terakhir yang digambar
  scene: null,
  scenePaused: localStorage.getItem(SCENE_KEY) === "1",  // diingat; tombol "Jeda gambar"
};

const serverNow = () => Math.floor(Date.now() / 1000 + view.offset);

/** Gambar ulang hanya bila isinya berubah, supaya fokus, kotak info, dan gulir tidak hilang. */
function changed(part, value) {
  const json = JSON.stringify(value);
  if (view.drawn[part] === json) return false;
  view.drawn[part] = json;
  return true;
}

function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
}

function clock(sec) {
  const s = Math.max(0, Math.round(sec));
  const two = (n) => String(n).padStart(2, "0");
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h}:${two(m)}:${two(s % 60)}` : `${m}:${two(s % 60)}`;
}

function every(sec) {
  if (sec % 3600 === 0) return sec === 3600 ? "tiap jam" : `tiap ${sec / 3600} jam`;
  if (sec % 60 === 0) return sec === 60 ? "tiap menit" : `tiap ${sec / 60} menit`;
  return `tiap ${sec} detik`;
}

/** Tanggal dan jam WIB: di halaman ini jam selalu ditulis dengan tanggalnya. */
const stamp = (ts) => fmtWib(ts, true);

const triggerLabel = (code) => TRIGGER_LABEL[code] || code;
const picked = () => view.account || "AI";
const shownRun = () => view.live[picked()];
const running = () => (shownRun() && shownRun().ended_ts == null ? shownRun() : null);
const aiStartedTs = () => view.busy[picked()]?.started_ts ?? running()?.started_ts ?? null;

// ---- pilihan akun -------------------------------------------------------------------
/** Akun yang tidak sedang dilihat tetapi bermasalah diberi tanda pada tombolnya. */
function renderPicker() {
  for (const b of $("acct").querySelectorAll("button")) {
    const key = b.dataset.account;
    const active = key === picked();
    const trouble = !active && Boolean(view.data?.trouble?.[key]);
    b.classList.toggle("on", active);
    b.setAttribute("aria-pressed", String(active));
    b.classList.toggle("has-trouble", trouble);
    if (trouble) b.setAttribute("aria-label", `${accountLabel(key)}, ada masalah`);
    else b.removeAttribute("aria-label");
  }
}

// ---- sekarang ----------------------------------------------------------------------
/** Label dan nilai hitungan waktu untuk keadaan sekarang; kosong bila tidak ada jadwalnya. */
function countdown() {
  const h = view.data.headline;
  if (h.state === "ai") {
    const started = aiStartedTs();
    return started == null ? ["", ""] : ["Sudah berjalan", clock(serverNow() - started)];
  }
  if (h.next_ts == null) return ["", ""];
  const left = h.next_ts - serverNow();
  if (left <= 0 && view.connected
    && mayRefetchPast({ now: Date.now(), fetchedAt, hidden: document.hidden, inFlight })) refetchSoon();
  const expiry = h.state === "order" || (h.state === "off" && !view.data.position);
  return [expiry ? "Batal otomatis dalam" : "Pengecekan berikutnya dalam", clock(left)];
}

function renderNow() {
  const h = view.data.headline;
  const badge = $("now-badge");
  setText(badge, HEADLINE_LABEL[h.state] || h.state);
  badge.className = `st-badge pr-badge-${h.state}`;
  setText($("now-title"), h.title);
  setText($("now-detail"), h.detail);
  renderPlan();
  renderCountdown();
}

/** Skenario yang dipantau AI Perencana selagi belum punya posisi. */
function renderPlan() {
  const p = view.data.planner;
  const list = picked() === "AIP" && !view.data.position && p?.switched_on ? p.scenarios : [];
  const box = $("now-plan");
  box.hidden = !list.length;
  if (!changed("plan", list.map((x) => [x.side, x.zone_low, x.zone_high, x.confirm_price, x.state]))) return;
  box.replaceChildren(...list.map((x) => el("div", {},
    el("div", {}, el("span", { class: x.side === "LONG" ? "up" : "down", text: x.side }), " zona ", priceSpan(x.zone_low),
      " sampai ", priceSpan(x.zone_high), ", konfirmasi ", priceSpan(x.confirm_price)),
    el("div", { class: "muted", text: scenarioLabel(x.state) }))));
}

function renderCountdown() {
  if (!view.data) return;
  let [label, value] = countdown();
  $("now-count").hidden = !label;
  if (label && !view.connected) [label, value] = ["Hitung mundur berhenti", ""];
  setText($("now-count-label"), label);
  setText($("now-count-value"), value);
  const { state, next_ts: next } = view.data.headline;
  setText($("now-count-at"), value && state !== "ai" && next != null ? `${stamp(next)} WIB` : "");
  renderLiveRow();
}

function renderConnection() {
  const text = view.connected ? ""
    : `Terputus, data terakhir ${view.lastData == null ? "belum ada" : stamp(view.lastData)}`;
  setText($("conn"), text);
  document.querySelector(".proses").classList.toggle("is-stale", !view.connected);
  renderCountdown();
  syncScene();
}

// ---- tahap keputusan ----------------------------------------------------------------
/** Sebab sebuah tahap dilewati, bila server tidak menuliskannya. */
function skipReason(run, stage) {
  if (run.kind === "manage" && ["brake", "trend", "entry", "plan", "confirm"].includes(stage.id)) return "Sedang ada posisi";
  if (run.kind !== "manage" && stage.id === "manage") return "Tidak ada posisi";
  const stopped = run.stages.find((s) => s.state === "stop" && s.id !== stage.id);
  if (stopped) return `Berhenti di ${stopped.name}`;
  if (run.kind === "plan" && stage.id === "confirm") return "Diperiksa saat candle 15 menit tutup";
  return run.kind === "confirm" && ["data", "plan"].includes(stage.id) ? "Memakai rencana yang sudah ada" : "";
}

function stageRow(run, s) {
  let text = s.text || (s.state === "skip" ? skipReason(run, s) : "");
  if (text === STAGE_LABEL[s.state]) text = "";  // "Lolos" tidak perlu ditulis dua kali
  text = plain(text);
  return el("li", { class: `pr-stage is-${s.state}${isCalmStop(s) ? " is-calm" : ""}` },
    el("span", { class: "pr-mark", "aria-hidden": "true" }),
    el("span", { class: "pr-stage-name", text: s.name }),
    el("span", { class: "pr-stage-state", text: STAGE_LABEL[s.state] || s.state }),
    el("span", { class: "pr-stage-time num", text: s.ts == null ? "" : fmtWib(s.ts) }),
    el("span", { class: "pr-stage-text", text }));
}

function renderStages() {
  const run = shownRun();
  if (!run) {
    setText($("run-note"), "");
    $("stages").replaceChildren(el("li", { class: "empty", text: picked() === "SPK" ? "Lonjakan tidak memakai tahap AI. Lonjakan dan tembus volume kuat di candle 15 menit yang baru tutup langsung diikuti."
      : "Belum ada pengecekan yang tercatat." }));
    view.drawn.stages = null;
    return;
  }
  const trigger = triggerLabel(run.trigger);
  setText($("run-note"), run.ended_ts == null ? `${stamp(run.started_ts)}, sedang berjalan` : `${stamp(run.started_ts)}, ${trigger}`);
  if (changed("stages", [run.account, run.kind, run.stages])) $("stages").replaceChildren(...run.stages.map((s) => stageRow(run, s)));
}

function kv(k, v) {
  return [el("span", { class: "k", text: k }), el("span", { class: "v" }, v)];
}

const priceSpan = (v) => el("span", { class: "num", text: fmtPrice(v) });

function renderPosition() {
  const p = view.data.position;
  const box = $("position");
  box.hidden = !p;
  if (!p) return;
  const price = view.price ?? p.price;
  if (!changed("position", [p, price])) return;
  const trigger = (t) => el("li", {},
    el("span", { text: t.name }),
    el("span", { class: "num pr-trig-price", text: t.price == null ? "" : fmtPrice(t.price) }),
    el("span", { class: "pr-trig-text", text: t.price == null || price == null ? t.text
      : `${fmtPrice(Math.abs(price - t.price))} dari harga sekarang. ${t.text}` }));
  box.replaceChildren(
    el("h4", { text: `${p.follows ? "Trailing stop" : "Position Manager"} menjaga ${p.side} #${p.id}` }),
    el("div", { class: "pr-kv" },
      kv("Hasil berjalan", fmtR(p.r)),
      kv("Harga", priceSpan(price)),
      p.added_ts == null ? kv("Harga masuk", priceSpan(p.entry))
        : [...kv("Entry rata-rata", priceSpan(p.entry)), ...kv("Entry pertama", priceSpan(p.base_price))],
      kv("Stop loss", priceSpan(p.sl)),
      kv("Take profit", p.tp == null ? `${p.follows ? "Tanpa TP" : "Dilepas"}, Trailing Stop` : priceSpan(p.tp))),
    ...(p.triggers.length ? [el("p", { class: "label", text: "Panggilan darurat bila" }),
      el("ul", { class: "pr-triggers" }, p.triggers.map(trigger))] : []));
}

// ---- aktivitas live (linimasa) --------------------------------------------------------
const rowNodes = new Map();
const liveRow = el("li", { class: "tl-item tl-live" },
  el("span", { class: "tl-time num" }),
  el("div", { class: "tl-body" },
    el("div", { class: "tl-title" }),
    el("div", { class: "tl-sub" })));

/** Baris paling atas: yang sedang terjadi sekarang. */
function renderLiveRow() {
  if (!view.data) return;
  const h = view.data.headline;
  const run = running();
  const stage = run?.stages.find((s) => s.state === "run");
  const active = view.connected && (!!run || h.state === "ai");
  let title;
  let sub;
  if (!view.connected) {
    title = "Terputus";
    sub = "Menunggu sambungan pulih.";
  } else if (active) {
    const busy = view.busy[picked()];
    const agent = busy?.agent
      ?? (run?.kind === "manage" ? "Position Manager" : picked() === "AIP" ? "AI Perencana" : "Entry Agent");
    if (stage) title = AI_STAGES.includes(stage.id) ? `${stage.name} menjawab` : `${stage.name} diperiksa`;
    else title = h.state === "ai" || busy ? `${agent} menjawab` : "Pengecekan berjalan";
    const started = run?.started_ts ?? aiStartedTs();
    const passed = (run?.stages || []).filter((s) => s.state === "pass").map((s) => s.name);
    sub = [started == null ? "" : `Berjalan ${clock(serverNow() - started)}`,
      passed.length ? `lolos ${passed.join(", ")}` : ""].filter(Boolean).join(", ");
  } else {
    const [label, value] = countdown();
    title = h.title;
    sub = label ? `${label} ${value}` : "";
  }
  liveRow.classList.toggle("is-active", active);
  setText(liveRow.firstChild, stamp(view.connected ? serverNow() : view.lastData));
  setText(liveRow.lastChild.firstChild, title);
  setText(liveRow.lastChild.lastChild, [`Akun ${accountLabel(picked())}`, lowerFirst(sub)].filter(Boolean).join(", "));
  const list = $("events");
  if (list.firstChild !== liveRow) list.prepend(liveRow);
}

const lowerFirst = (text) => (/^[A-Z][a-z]/.test(text) ? text[0].toLowerCase() + text.slice(1) : text);

/** Satu run yang selesai jadi satu baris: hasil singkat dan tahap yang lolos. */
function runRow(key, run) {
  const stop = run.stages.find((s) => s.state === "stop");
  const by = (id) => run.stages.find((s) => s.id === id && s.state === "pass");
  const agent = by("manage") || by("entry") || by("plan") || by("confirm");
  const guard = by("guard");
  let title = "Pengecekan selesai";
  const calm = !!stop && isCalmStop(stop);
  if (calm) title = `${stop.name}: ${lowerFirst(plain(stop.text))}`;
  else if (stop) title = `Berhenti di ${stop.name}${stop.text ? `: ${plain(stop.text)}` : ""}`;
  else if (agent) title = `${agent.name}: ${plain(agent.text)}${guard ? `, ${guard.text.toLowerCase()}` : ""}`;
  const passed = run.stages.filter((s) => s.state === "pass").map((s) => s.name);
  return { key: `run|${key}`, ts: run.started_ts, tone: calm ? "calm" : stop ? "stop" : "pass", title,
    sub: [`Akun ${accountLabel(run.account)}`, `pengecekan ${triggerLabel(run.trigger).replace(/^cek /i, "")}`, passed.length ? `lolos ${passed.join(", ")}` : ""].filter(Boolean).join(", ") };
}

/** Kejadian yang sudah diwakili baris sebuah run: AI, aturan, dan "AI selesai" (bukan yang gagal). */
function inRun(e) {
  const runs = [...view.runs.values()];
  if (e.kind === "ai" || e.kind === "rule") {
    return runs.some((r) => (!e.account || e.account === r.account) && e.ts >= r.started_ts && e.ts <= r.ended_ts);
  }
  if (e.kind !== "job") return false;
  const done = (name) => e.text === `${view.data.jobs.find((j) => j.name === name)?.label} selesai`;
  const account = done("1h") ? "AI" : done("15m") ? "AIP" : null;
  // pekerjaan dicatat selesai setelah run-nya, termasuk kirim notifikasi
  return runs.some((r) => r.account === account && ["HOUR_CLOSE", "M15_CLOSE", "PLAN_START"].includes(r.trigger)
    && e.ts >= r.started_ts && e.ts <= r.ended_ts + 300);
}

function timelineRows() {
  const runs = [...view.runs].map(([key, run]) => runRow(key, run));
  const events = view.events.filter((e) => !inRun(e)).map((e) => ({ key: `${e.ts}|${e.kind}|${e.account}|${e.text}`,
    ts: e.ts, tone: e.kind, title: plain(e.text),
    sub: [e.account ? `Akun ${accountLabel(e.account)}` : "", EVENT_LABEL[e.kind] || e.kind].filter(Boolean).join(", ") }));
  const prices = [...view.prices].map(([minute, p]) => ({ minute, ...p }));
  return timelineList([...runs, ...events], prices);
}

function renderEvents(animate) {
  renderLiveRow();
  if (view.paused || !view.data) return;
  const rows = timelineRows();
  const list = $("events");
  const keep = new Set();
  rows.forEach((row, i) => {
    let node = rowNodes.get(row.key);
    if (!node) {
      node = el("li", { class: `tl-item is-${row.tone}${animate ? " is-new" : ""}` },
        el("span", { class: "tl-time num" }),
        el("div", { class: "tl-body" },
          el("div", { class: "tl-title" }),
          el("div", { class: "tl-sub" })));
      node.addEventListener("animationend", () => node.classList.remove("is-new"));
      rowNodes.set(row.key, node);
    }
    setText(node.firstChild, stamp(row.ts));  // baris harga gabungan memakai waktu terbarunya
    setText(node.lastChild.firstChild, row.title);
    setText(node.lastChild.lastChild, row.sub);
    keep.add(row.key);
    const at = i + 1;  // baris 0 = yang sedang terjadi
    if (list.children[at] !== node) list.insertBefore(node, list.children[at] || null);
  });
  while (list.children.length > rows.length + 1) list.lastChild.remove();
  for (const key of rowNodes.keys()) if (!keep.has(key)) rowNodes.delete(key);
}

function addPrice(price, ts) {
  view.price = price;
  const minute = Math.floor(ts / 60);
  const row = view.prices.get(minute);
  if (row) row.count += 1;
  else view.prices.set(minute, { ts, count: 1 });
  while (view.prices.size > MAX_PRICE_MINUTES) view.prices.delete(view.prices.keys().next().value);
  renderEvents(true);
}

// ---- aturan --------------------------------------------------------------------------
const isNew = (rule) => rule.changed?.kind === "new" && serverNow() - rule.changed.ts < NEW_RULE_S;

/** Angka aturan ditulis server dengan koma; semua halaman lain memakai titik desimal. */
const dotDecimal = (text) => String(text).replace(/(\d),(\d)/g, "$1.$2");

function changeText(c) {
  if (c.kind === "new") return "aturan baru";
  if (c.kind === "removed") return "dihapus";
  if (c.source === "ai" || c.old == null) return "instruksi berubah";
  return `${dotDecimal(c.old)} menjadi ${dotDecimal(c.new)}`;
}

/** Nama diikuti ikon info; ikonnya menempel pada kata terakhir supaya tidak turun sendirian ke baris baru. */
function withInfo(name, info) {
  if (!info) return [el("span", { text: name })];
  const cut = name.lastIndexOf(" ") + 1;
  return [el("span", {}, name.slice(0, cut),
    el("span", { class: "pr-nowrap" }, name.slice(cut), infoIcon(name, info)))];
}

const liveNodes = new Map();  // id aturan -> teks "Sekarang ..."
const LONG_VALUE = 24;  // nilai yang lebih panjang ditulis di bawah nama

function ruleHow(rule) {
  if (rule.source !== "setting") {
    return el("span", { text: rule.source === "ai" ? "Instruksi untuk AI, hanya bisa diubah lewat kode." : "Hanya bisa diubah lewat kode." });
  }
  const href = rule.setting === "llm_model" ? "/settings" : `/settings#s-${rule.setting}`;
  return el("a", { class: "pr-setlink", href, "aria-label": `Ubah ${rule.name} di Setting`, text: "Ubah di Setting" });
}

/** Satu baris: nama dan nilai. Penjelasan, cara mengubah, dan perubahan terakhir terbuka saat diketuk. */
function ruleRow(rule) {
  const live = el("span", { class: "pr-rule-live", text: rule.live ? `Sekarang ${dotDecimal(rule.live)}` : "" });
  liveNodes.set(rule.id, live);
  const value = rule.value == null ? "dinilai AI" : dotDecimal(rule.value);
  const box = el("details", { class: `pr-rule${value.length > LONG_VALUE ? " is-long" : ""}`, open: view.openRules.has(rule.id) },
    el("summary", {},
      el("span", { class: "pr-rule-name" }, rule.name,
        isNew(rule) ? el("span", { class: "st-badge pr-new", text: "Baru" }) : null),
      el("span", { class: "pr-rule-value" }, el("span", { text: value }), live)),
    el("div", { class: "pr-rule-more" },
      el("p", { text: dotDecimal(rule.info || fieldInfo.get(rule.setting) || "") }),
      el("p", {}, ruleHow(rule)),
      rule.changed ? el("p", { class: "muted", text: `${stamp(rule.changed.ts)}: ${changeText(rule.changed)}` }) : null));
  box.addEventListener("toggle", () => view.openRules[box.open ? "add" : "delete"](rule.id));
  return el("li", {}, box);
}

/** Aturan satu kelompok, dipisah menurut cara mengubahnya. */
function ruleParts(list) {
  const parts = [["Bisa diubah di Setting", list.filter((r) => r.source === "setting")],
    ["Hanya lewat kode", list.filter((r) => r.source !== "setting")]].filter(([, rules]) => rules.length);
  return parts.flatMap(([title, rules]) => [
    view.filter === "all" ? el("h4", { class: "pr-part", text: title }) : null,
    el("ul", { class: "pr-list" }, rules.map(ruleRow))]);
}

function renderRules() {
  const rules = view.data.rules.filter((r) => view.filter === "all" || (view.filter === "setting") === (r.source === "setting"));
  setText($("rules-count"), `${rules.length} aturan`);
  // nilai "Sekarang" diganti di tempat: menyusun ulang daftar menghilangkan fokus dan kotak info yang terbuka
  if (!changed("rules", [view.filter, rules.map(({ live, ...rest }) => [rest, !!live])])) {
    for (const r of rules) if (r.live) setText(liveNodes.get(r.id), `Sekarang ${dotDecimal(r.live)}`);
    return;
  }
  liveNodes.clear();
  const groups = new Map();
  for (const r of rules) {
    if (!groups.has(r.group)) groups.set(r.group, []);
    groups.get(r.group).push(r);
  }
  $("rules").replaceChildren(...[...groups].map(([name, list]) => {
    const fresh = list.filter(isNew).length;
    const box = el("details", { class: "set-group", name: "rules", open: view.openGroups.has(name) },
      el("summary", {}, el("span", { class: "set-title", text: name }),
        el("span", { class: "pr-sum", text: fresh ? `${fresh} baru, ${list.length} aturan` : `${list.length} aturan` })),
      ruleParts(list));
    box.addEventListener("toggle", () => view.openGroups[box.open ? "add" : "delete"](name));
    return box;
  }));
}

// ---- jadwal dan pembaruan -------------------------------------------------------------
const jobNodes = new Map();  // nama -> {last, next}

function renderJobs() {
  const jobs = view.data.jobs;
  if (changed("jobnames", jobs.map((j) => j.name))) {
    jobNodes.clear();
    $("jobs").replaceChildren(...jobs.map((j) => {
      const nodes = { last: el("span", { class: "pr-job-last" }), next: el("span", { class: "num pr-job-next" }) };
      jobNodes.set(j.name, nodes);
      return el("li", { class: "pr-job" },
        el("div", { class: "pr-rule-name" }, withInfo(j.label, j.info)),
        nodes.next,
        el("span", { class: "muted", text: every(j.every) }),
        nodes.last);
    }));
  }
  for (const j of jobs) renderJobLast(j);
  renderJobNext();
}

function renderJobLast(j) {
  const node = jobNodes.get(j.name)?.last;
  if (!node) return;
  if (j.last_ts == null) {
    node.replaceChildren(el("span", { class: "muted", text: "Belum jalan sejak bot start" }));
    return;
  }
  node.replaceChildren(el("span", { class: "muted", text: `Terakhir ${stamp(j.last_ts)} ` }),
    el("span", { class: j.ok ? "up" : "down", text: j.ok ? "Berhasil" : "Gagal" }));
}

function renderJobNext() {
  const now = serverNow();
  for (const j of view.data?.jobs || []) {
    while (j.every > 0 && j.next_ts <= now) j.next_ts += j.every;
    const node = jobNodes.get(j.name)?.next;
    const text = view.connected ? `dalam ${clock(j.next_ts - now)}` : "berhenti";
    if (node) setText(node, text);
    const orbit = legendNodes.get(j.name);
    if (orbit) setText(orbit.next, text);
  }
}

function renderUpdates() {
  const updates = view.data.updates;
  if (!changed("updates", updates)) return;
  $("updates").replaceChildren(...(updates.length ? updates.map((u) => el("li", { class: "pr-update" },
    el("span", { class: "num muted", text: stamp(u.ts) }),
    el("span", {}, el("span", { class: "who", text: u.name }), `, ${changeText(u)}`),
    el("span", { class: "muted", text: SOURCE_LABEL[u.source] || u.source })))
    : [el("li", { class: "empty", text: "Belum ada aturan yang berubah sejak menu ini dipasang." })]));
}

// ---- ruang kontrol ----------------------------------------------------------------------
const legendNodes = new Map();  // nama pekerjaan -> {next}

function renderLegend() {
  legendNodes.clear();
  $("scene-legend").replaceChildren(...ORBITS.flatMap((o) => {
    const job = view.data.jobs.find((j) => j.name === o.job);
    if (!job) return [];
    const next = el("span", { class: "num muted" });
    legendNodes.set(o.job, { next });
    return el("li", { "data-job": o.job }, el("span", { class: "pr-dot", "aria-hidden": "true" }),
      el("span", { text: job.label }), next);
  }));
  renderJobNext();
}

/** Bola tengah menyala bila salah satu AI menjawab. */
const aiBusy = () => view.data.headline.state === "ai" || ACCOUNTS.some((a) => view.busy[a]);

function syncScene() {
  view.scene?.setPaused(view.scenePaused || !view.connected);
  view.scene?.setBusy(view.connected && !!view.data && aiBusy());
}

async function loadScene(from = 0) {
  for (let i = from; i < SCENE_MODULES.length; i++) {
    try {
      const { createScene } = await import(SCENE_MODULES[i]);
      const canvas = $("scene").cloneNode();  // canvas yang sudah punya context tidak bisa dipakai jenis lain
      $("scene").replaceWith(canvas);
      $("scene-box").hidden = false;
      view.scene = createScene(canvas, {
        labels: $("scene-labels"),
        jobs: view.data.jobs,
        now: () => Date.now() / 1000 + view.offset,
        onStats: (stats) => { window.sceneStats = stats; },  // hanya untuk pengecekan, tidak ditampilkan
        onLost: () => {
          view.scene.destroy();
          view.scene = null;
          loadScene(i + 1);
        },
      });
      syncScene();
      return;
    } catch (e) {
      console.warn("scene:", e.message);
    }
  }
  $("scene-box").hidden = true;
}

/** Dijeda dari kunjungan sebelumnya: hanya judul dan tombol, sampai pemilik memutarnya lagi. */
function showSceneOff() {
  $("scene-box").classList.add("is-off");
  $("scene-box").hidden = false;
}

const sceneOff = () => view.scenePaused && !reduceMotion.matches;  // Three.js tidak diunduh

/** Diunduh bersamaan dengan data (prioritas rendah), dijalankan nanti oleh loadScene. */
function preloadScene() {
  if (sceneOff()) return;
  for (const href of SCENE_PRELOAD) {
    document.head.append(el("link", { rel: "modulepreload", href, fetchpriority: "low" }));
  }
}

/**
 * Dimuat setelah isi teks tergambar; requestAnimationFrame menunggu sampai tab terlihat. Kotaknya langsung tampil
 * supaya isi di bawahnya tidak terdorong saat gambarnya jadi.
 */
function startScene() {
  renderLegend();
  if (sceneOff()) return showSceneOff();
  $("scene-box").hidden = false;
  requestAnimationFrame(() => setTimeout(loadScene, 0));
}

// ---- data --------------------------------------------------------------------------------
let seq = 0;
let soon = 0;
let fetchedAt = 0;
let inFlight = 0;
const traced = Object.fromEntries(ACCOUNTS.map((a) => [a, messageTracker()]));  // pesan run tiap akun

/** Simpan run dan keadaan sibuk satu akun dari jawaban API. */
function absorb(data, stale, msgs) {
  const account = data.account;
  const run = data.run && { ...data.run, account };
  if (run) view.names[account] = run.stages.map(({ id, name }) => ({ id, name }));
  view.live[account] = pickRun(view.live[account], run, stale);
  rememberRun(view.runs, run, MAX_RUNS);
  if (msgs[account] !== view.busyMsgs[account]) return;
  if (data.headline.state === "ai") view.busy[account] ??= { agent: null, started_ts: null };
  else if (data.headline.state !== "problem") view.busy[account] = null;  // "problem" menutupi keadaan AI
}

async function refetch() {
  const mine = ++seq;
  fetchedAt = Date.now();
  const overtaken = Object.fromEntries(ACCOUNTS.map((a) => [a, traced[a].since()]));
  const msgs = { ...view.busyMsgs };
  let data;
  inFlight += 1;
  try {
    // "auto": tanpa pilihan tersimpan, server memilih akun yang berposisi, sama dengan Dashboard
    data = await api(`/api/process?account=${view.account ?? "auto"}`);
  } catch (e) {
    console.warn("process:", e.message);
    if (!view.data) setText($("now-title"), "Data belum bisa diambil");
    return;
  } finally {
    inFlight -= 1;
  }
  if (mine !== seq) return;  // jawaban lama
  view.account ??= data.account;
  const first = !view.data;
  view.data = data;
  view.offset = data.now - Date.now() / 1000;
  view.lastData = data.now;
  for (const one of [...data.others, data]) absorb(one, overtaken[one.account](), msgs);
  if (overtaken[data.account]()) refetchSoon();
  view.events = data.events;
  view.price = data.position?.price ?? view.price;
  renderPicker();
  renderNow();
  renderConnection();  // banner terputus ikut waktu data yang baru diterima
  renderStages();
  renderPosition();
  renderEvents(false);
  renderRules();
  renderJobs();
  renderUpdates();
  if (first) startScene();
  else syncScene();
}

/** Ganti akun: isi akun lama langsung diganti, lalu diambil ulang (jawaban lama dibuang lewat `seq`). */
function pick(account) {
  view.account = account;
  localStorage.setItem(ACCOUNT_KEY, account);
  if (!view.data) return renderPicker();
  view.data = { ...view.data, account, headline: LOADING, position: null };
  view.drawn.stages = view.drawn.position = null;
  renderPicker();
  renderNow();
  renderStages();
  renderPosition();
  renderEvents(false);
  refetch();
}

function refetchSoon() {
  if (soon) return;
  soon = setTimeout(() => { soon = 0; refetch(); }, REFETCH_MS);
}

/** Pesan `trace`: tahap, run, pekerjaan berkala, atau kejadian baru. Urutan tahap ikut API. */
function onTrace(t) {
  if (t.run) {
    const account = t.run.account;
    const names = view.names[account];
    if (!names) return refetchSoon();  // akun itu belum pernah punya run: urutan tahapnya diambil dulu
    const run = { ...t.run, stages: names.map(({ id, name }) => ({ id, name, ...t.run.stages[id] })) };
    view.live[account] = run;
    rememberRun(view.runs, run, MAX_RUNS);
    if (account === picked()) renderStages();
    renderEvents(true);
    if (t.run.ended_ts != null) refetchSoon();
  }
  const run = t.stage && view.live[t.stage.account];
  if (run) {
    run.stages = run.stages.map((s) => (s.id === t.stage.id ? { ...s, ...t.stage } : s));
    if (t.stage.account === picked()) {
      renderStages();
      renderLiveRow();
    }
  }
  if (t.job) {
    const job = view.data.jobs.find((j) => j.name === t.job.name);
    if (job) {
      Object.assign(job, t.job);
      renderJobLast(job);
      view.scene?.fire(job.name);
    }
  }
  if (t.event) {
    view.events = [t.event, ...view.events].slice(0, MAX_ROWS);
    renderEvents(true);
    if (t.event.kind === "setting") refetchSoon();
  }
}

function onMessage({ type, data }) {
  if (type === "open") {
    view.connected = true;
    view.busy = { AI: null, AIP: null, SPK: null };  // pesan "selesai" bisa terlewat selagi terputus
    renderConnection();
    const loading = !view.opened && inFlight;  // sambungan pertama: data awal sedang diambil
    view.opened = true;
    if (!loading) refetch();
    return;
  }
  if (type === "close") {
    view.connected = false;
    renderConnection();
    renderJobNext();
    return;
  }
  const message = type === "trace" && (data.run || data.stage);
  if (message) traced[message.account]?.note();
  if (type === "process") {
    view.busyMsgs[data.account] += 1;
    view.busy[data.account] = data.ai;
  }
  if (!view.data) return;
  view.lastData = serverNow();
  if (type === "tick") {
    addPrice(data.price, data.ts ?? serverNow());
    view.scene?.tick();
    if (view.data.position) {
      renderPosition();
      if (Date.now() - fetchedAt > POSITION_MS) refetchSoon();
    }
  } else if (type === "trace") {
    onTrace(data);
  } else if (type === "process") {
    view.scene?.setBusy(aiBusy());  // judul keadaan menyusul lewat ambil ulang
    renderLiveRow();
    refetchSoon();
  } else if (type === "plan") {
    if (data.account === "AIP" && view.data.planner) {
      view.data.planner.scenarios = data.scenarios;
      renderPlan();
    }
    refetchSoon();
  } else if (type === "position" || type === "status") {
    refetchSoon();
  }
}

// ---- wiring ------------------------------------------------------------------------------
$("acct").addEventListener("click", (ev) => {
  const btn = ev.target.closest("button[data-account]");
  if (btn && btn.dataset.account !== view.account) pick(btn.dataset.account);
});
renderPicker();
$("events-pause").addEventListener("click", (ev) => {
  view.paused = !view.paused;
  ev.currentTarget.setAttribute("aria-pressed", String(view.paused));
  ev.currentTarget.textContent = view.paused ? "Lanjutkan daftar" : "Tahan daftar";
  renderEvents(false);
});
$("rules-filter").addEventListener("click", (ev) => {
  const btn = ev.target.closest("button[data-filter]");
  if (!btn || !view.data) return;
  view.filter = btn.dataset.filter;
  for (const b of $("rules-filter").children) {
    b.classList.toggle("on", b === btn);
    b.setAttribute("aria-pressed", String(b === btn));
  }
  renderRules();
});
$("scene-pause").addEventListener("click", (ev) => {
  view.scenePaused = !view.scenePaused;
  localStorage.setItem(SCENE_KEY, view.scenePaused ? "1" : "");
  ev.currentTarget.textContent = view.scenePaused ? "Putar gambar" : "Jeda gambar";
  if ($("scene-box").classList.contains("is-off")) {
    $("scene-box").classList.remove("is-off");
    showPause();
    loadScene();
  } else syncScene();
});
/** Nama di samping bulatan; bawaan mati, pilihan diingat. Keterangan di bawah gambar selalu tampil. */
const showNames = (on) => $("scene-box").classList.toggle("no-names", !on);
$("scene-names").checked = localStorage.getItem(NAMES_KEY) === "1";
showNames($("scene-names").checked);
$("scene-names").addEventListener("change", (ev) => {
  localStorage.setItem(NAMES_KEY, ev.currentTarget.checked ? "1" : "");
  showNames(ev.currentTarget.checked);
});
const showPause = () => { $("scene-pause").hidden = reduceMotion.matches && !$("scene-box").classList.contains("is-off"); };  // gambar diam: tidak ada yang dijeda
reduceMotion.addEventListener("change", showPause);
if (view.scenePaused) $("scene-pause").textContent = "Putar gambar";
showPause();
document.addEventListener("visibilitychange", () => { if (!document.hidden) refetch(); });
setInterval(() => {
  if (document.hidden) return;
  renderCountdown();
  if (view.connected) renderJobNext();
}, 1000);
setInterval(() => { if (!document.hidden && view.connected) refetch(); }, POLL_MS);

async function main() {
  initShell();  // menu dan harga menyusul sendiri
  preloadScene();
  connectWs(onMessage);
  await refetch();
}

main();
