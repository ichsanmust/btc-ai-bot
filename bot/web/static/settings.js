// Setting (spec 6.10): BotSettings form with ranges, new paper period, password change.
import { api, connectWs, el, fmtWib, initShell, setBotEnabled } from "/static/shell.js";

// Ranges mirror bot/settings_store.py _RANGES and bot/env_settings.py; the server validates again (422 "<field>: ...").
// Semua grup terlipat dan menampilkan ringkasan nilainya, supaya halaman tetap pendek.
const pct = (v) => `${v}%`;
const GROUPS = [
  { title: "Risiko", summary: (s) => `${pct(s.risk_per_trade_pct)} per trade · leverage maks ${s.max_leverage}×`, fields: [
    { key: "risk_per_trade_pct", label: "Risk per trade (%)", min: 0.1, max: 5, step: 0.1 },
    { key: "max_leverage", label: "Maks leverage", min: 1, max: 100, int: true },
    { key: "min_rr", label: "Min R:R", min: 1, max: 5, step: 0.1 },
    { key: "max_daily_loss_pct", label: "Maks rugi harian (%)", min: 1, max: 20, step: 0.1 },
    { key: "max_entries_per_day", label: "Maks entry per hari", min: 1, max: 20, int: true },
    { key: "max_losing_streak", label: "Maks rugi berturut", min: 1, max: 10, int: true },
  ] },
  { title: "Waktu", summary: (s) => `posisi maks ${s.max_hold_hours} jam · cooldown ${s.sl_cooldown_minutes} menit`, fields: [
    { key: "max_hold_hours", label: "Maks lama posisi (jam)", min: 1, max: 72, int: true },
    { key: "sl_cooldown_minutes", label: "Cooldown setelah SL (menit)", min: 0, max: 1440, int: true },
    { key: "reentry_window_minutes", label: "Jendela re-entry (menit)", min: 0, max: 720, int: true },
  ] },
  { title: "Simulasi paper", summary: (s) => `taker ${pct(s.taker_fee_pct)} · maker ${pct(s.maker_fee_pct)} · slippage ${pct(s.slippage_pct)}`,
    note: "Biaya baru langsung dipakai semua akun, termasuk saat posisi yang sudah terbuka ditutup.", fields: [
    { key: "taker_fee_pct", label: "Fee taker (%)", min: 0, max: 1, step: 0.001 },
    { key: "maker_fee_pct", label: "Fee maker (%)", min: 0, max: 1, step: 0.001 },
    { key: "slippage_pct", label: "Slippage (%)", min: 0, max: 1, step: 0.001 },
    { key: "liq_buffer_pct", label: "Jarak aman likuidasi (%)", min: 0, max: 5, step: 0.05, hint: "jarak likuidasi di luar SL" },
    { key: "mmr_fallback", label: "MMR cadangan", min: 0.0001, max: 0.1, step: 0.0001, restart: true,
      hint: "0.004 = 0,4%; dipakai bila MEXC tidak menjawab" },
    { key: "paper_start_equity", label: "Equity awal paper (USDT)", min: 100, max: 1000000, step: 1,
      hint: "dipakai saat periode paper baru dimulai" },
  ] },
  { title: "Koneksi", summary: (s) => `Telegram ${s.telegram_bot_token_set && s.telegram_chat_id_set ? "terisi" : "belum diisi"} · ${hostOf(s.mexc_base_url)}`, fields: [
    { key: "telegram_bot_token", label: "Token bot Telegram", secret: true },
    { key: "telegram_chat_id", label: "Chat ID Telegram", secret: true },
    { key: "mexc_base_url", label: "Alamat REST MEXC", scheme: "https://", restart: true },
    { key: "mexc_ws_url", label: "Alamat WebSocket MEXC", scheme: "wss://", restart: true },
  ] },
];
const FIELDS = GROUPS.flatMap((g) => g.fields);
const MODEL_MAX = 100;

function hostOf(url) {
  try { return new URL(url).host; } catch { return url; }
}

const $ = (id) => document.getElementById(id);
const view = { saved: null };

function errorSlot(form, key) {
  return form.querySelector(`[data-error="${key}"]`);
}

function clearErrors(form) {
  for (const p of form.querySelectorAll("[data-error]")) p.textContent = "";
}

/** Shows a "<field>: message" detail next to that field; returns false when no such field exists. */
function showFieldError(form, detail) {
  const i = detail.indexOf(": ");
  const slot = i > 0 ? errorSlot(form, detail.slice(0, i)) : null;
  if (!slot) return false;
  slot.textContent = detail.slice(i + 2);
  return true;
}

// ---- settings form -------------------------------------------------------------------
function fieldInput(f, s) {
  const base = { id: `s-${f.key}`, name: f.key };
  if (f.secret) {
    return el("input", { ...base, type: "password", autocomplete: "new-password",
      placeholder: s[`${f.key}_set`] ? "tersimpan · isi untuk mengganti" : "belum diisi" });
  }
  if (f.scheme) return el("input", { ...base, type: "text", inputmode: "url", autocomplete: "off", spellcheck: "false", value: s[f.key] });
  return el("input", { ...base, type: "number", inputmode: f.int ? "numeric" : "decimal",
    min: f.min, max: f.max, step: f.int ? 1 : f.step, value: String(s[f.key]), required: true });
}

function fieldRow(f, s) {
  const input = fieldInput(f, s);
  const hint = [f.min !== undefined ? `${f.min}–${f.max}` : "", f.hint || "", f.restart ? "perlu restart bot" : ""]
    .filter(Boolean).join(" · ");
  return el("div", { class: "field" },
    el("label", { for: input.id, text: f.label }),
    input,
    hint ? el("span", { class: "hint", text: hint }) : null,
    el("p", { class: "error", "data-error": f.key }));
}

function groupBox(g, s, open) {
  return el("details", { class: "set-group", "data-group": g.title, open },
    el("summary", {}, el("span", { class: "set-title", text: g.title }), el("span", { class: "set-sum", text: g.summary(s) })),
    el("div", { class: "set-body" },
      g.note ? el("p", { class: "note", text: g.note }) : null,
      el("div", { class: "form-grid" }, g.fields.map((f) => fieldRow(f, s)))));
}

function renderSettings(s) {
  const shown = new Map([...document.querySelectorAll("#settings-fields details")].map((d) => [d.dataset.group, d.open]));
  const enabled = el("input", { id: "s-bot_enabled", name: "bot_enabled", type: "checkbox", checked: s.bot_enabled });
  const model = el("input", { id: "s-llm_model", name: "llm_model", type: "text", maxlength: MODEL_MAX,
    value: s.llm_model, placeholder: "kosong = LLM_MODEL dari .env", autocomplete: "off" });
  $("settings-fields").replaceChildren(
    el("label", { class: "check", for: enabled.id }, enabled,
      el("span", {}, "Bot aktif ", el("span", { class: "muted", text: "· nonaktif = tanpa entry baru, posisi terbuka tetap dikelola" }))),
    el("p", { class: "error", "data-error": "bot_enabled" }),
    el("div", { class: "field" },
      el("label", { for: model.id, text: "Model LLM (NanoGPT)" }), model,
      el("p", { class: "error", "data-error": "llm_model" })),
    ...GROUPS.map((g) => groupBox(g, s, shown.get(g.title) ?? false)));
  $("settings-save").disabled = false;
}

/** Reads the form; returns {values} or {errors: {key: message}}. Rahasia yang kosong = tidak diubah. */
function readSettings(form) {
  const values = { bot_enabled: form.elements.bot_enabled.checked, llm_model: form.elements.llm_model.value.trim() };
  const errors = {};
  if (values.llm_model.length > MODEL_MAX) errors.llm_model = `maks ${MODEL_MAX} karakter`;
  for (const f of FIELDS) {
    const raw = form.elements[f.key].value.trim();
    if (f.secret) {
      if (raw) values[f.key] = raw;
      continue;
    }
    if (f.scheme) {
      if (raw.startsWith(f.scheme)) values[f.key] = raw;
      else errors[f.key] = `harus diawali ${f.scheme}`;
      continue;
    }
    const n = Number(raw);
    if (raw === "" || !Number.isFinite(n)) errors[f.key] = "harus angka";
    else if (f.int && !Number.isInteger(n)) errors[f.key] = "harus bilangan bulat";
    else if (n < f.min || n > f.max) errors[f.key] = `di luar rentang ${f.min}–${f.max}`;
    else values[f.key] = n;
  }
  return Object.keys(errors).length ? { errors } : { values };
}

/** Buka grup yang berisi kolom salah, lalu fokus ke kolom itu (kolom di grup terlipat tidak terlihat). */
function revealField(form, key) {
  const input = form.elements[key];
  if (!input) return;
  const group = input.closest("details");
  if (group) group.open = true;
  input.focus();
}

async function saveSettings(ev) {
  ev.preventDefault();
  const form = ev.currentTarget;
  const msg = $("settings-msg");
  clearErrors(form);
  msg.textContent = "";
  const { values, errors } = readSettings(form);
  if (errors) {
    for (const [k, m] of Object.entries(errors)) errorSlot(form, k).textContent = m;
    for (const k of Object.keys(errors).reverse()) revealField(form, k);
    return;
  }
  const changes = Object.fromEntries(Object.entries(values).filter(([k, v]) => view.saved[k] !== v));
  if (!Object.keys(changes).length) {
    msg.textContent = "Tidak ada perubahan.";
    return;
  }
  const btn = $("settings-save");
  btn.disabled = true;
  try {
    view.saved = await api("/api/settings", { body: changes });
    renderSettings(view.saved);
    setBotEnabled(view.saved.bot_enabled);
    const restart = FIELDS.filter((f) => f.restart && f.key in changes).map((f) => f.label);
    $("settings-msg").textContent = restart.length ? `Tersimpan. Berlaku setelah bot di-restart: ${restart.join(", ")}.` : "Tersimpan.";
  } catch (e) {
    if (e.status === 422 && showFieldError(form, e.message)) revealField(form, e.message.split(": ")[0]);
    else msg.textContent = `Gagal menyimpan: ${e.message}`;
  } finally {
    btn.disabled = false;
  }
}

async function loadSettings() {
  try {
    view.saved = await api("/api/settings");
    renderSettings(view.saved);
  } catch (e) {
    $("settings-fields").replaceChildren(el("div", { class: "error", text: e.message }));
  }
}

// ---- paper period ------------------------------------------------------------------------
function setPeriodBlocked(reason) {
  $("period-new").disabled = !!reason;
  const msg = $("period-msg");
  msg.className = "note";  // alasan tombol terkunci = catatan status, bukan error
  msg.textContent = reason || "";
}

function renderPeriod(state) {
  $("period-head").textContent = `#${state.period.id} · sejak ${fmtWib(state.period.started_ts, true)} WIB`;
  const busy = ["AI", "T1", "T1L"].filter((a) => state.positions[a]);
  setPeriodBlocked(busy.length ? `Tidak bisa: ${busy.map((a) => (a === "T1L" ? "T1-LONG" : a)).join(", ")} masih punya posisi terbuka atau order pending.` : "");
}

function confirmDialog(title, message, confirmLabel = "Lanjutkan") {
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
    const okBtn = el("button", { class: "btn primary", type: "button", text: confirmLabel, onclick: () => finish(true) });
    const dlg = el("dialog", { class: "modal" },
      el("div", { class: "modal-body" },
        el("h3", { class: "modal-title", text: title }),
        el("p", { class: "modal-text", text: message })),
      el("div", { class: "modal-actions" }, cancelBtn, okBtn));
    dlg.addEventListener("cancel", (ev) => { ev.preventDefault(); finish(false); });
    dlg.addEventListener("click", (ev) => { if (ev.target === dlg) finish(false); });
    document.body.append(dlg);
    dlg.showModal();
    okBtn.focus();
  });
}

async function newPeriod() {
  const ok = await confirmDialog(
    "Mulai periode paper baru?",
    "Saldo akun AI, T1, dan T1-LONG kembali ke equity awal paper. Histori periode sebelumnya tetap tersimpan.",
    "Mulai periode baru",
  );
  if (!ok) return;
  $("period-new").disabled = true;
  try {
    const p = await api("/api/periods", { body: {} });
    $("period-head").textContent = `#${p.id} · sejak ${fmtWib(p.started_ts, true)} WIB`;
    setPeriodBlocked("");
    $("period-msg").textContent = "";
  } catch (e) {
    if (e.status === 409) setPeriodBlocked(e.message);
    else {
      $("period-new").disabled = false;
      $("period-msg").className = "error";
      $("period-msg").textContent = `Gagal: ${e.message}`;
    }
  }
}

// ---- password --------------------------------------------------------------------------------
async function changePassword(ev) {
  ev.preventDefault();
  const form = ev.currentTarget;
  const msg = $("password-msg");
  clearErrors(form);
  msg.textContent = "";
  const { old, new: next, confirm: again } = form.elements;
  if (!old.value) return void (errorSlot(form, "old").textContent = "wajib diisi");
  if (!next.value) return void (errorSlot(form, "new").textContent = "wajib diisi");
  if (next.value !== again.value) return void (errorSlot(form, "confirm").textContent = "tidak sama dengan password baru");
  try {
    await api("/api/password", { body: { old: old.value, new: next.value } });
    form.reset();
    msg.textContent = "Password diganti. Sesi lain sudah dikeluarkan.";
  } catch (e) {
    if (e.status === 400) errorSlot(form, "old").textContent = e.message;
    else if (!(e.status === 422 && showFieldError(form, e.message))) msg.textContent = `Gagal: ${e.message}`;
  }
}

// ---- connection tests ------------------------------------------------------------------------
async function runTest(kind) {
  const btn = $(`test-${kind}`);
  const msg = $(`test-${kind}-msg`);
  const reply = kind === "llm" ? $("test-llm-reply") : null;
  btn.disabled = true;
  msg.className = "note";
  msg.textContent = kind === "llm" ? "Menghubungi model AI…" : "Mengirim…";
  if (reply) reply.textContent = "";
  try {
    const r = await api(`/api/test/${kind}`, { body: {} });
    msg.className = r.ok ? "note" : "error";
    msg.textContent = `${r.ok ? "Berhasil" : "Gagal"}: ${r.detail}`;
    if (reply && r.model) {
      reply.textContent = `model ${r.model}` + (r.reply != null ? ` · jawaban: “${r.reply}”` : "");
    }
  } catch (e) {
    msg.className = "error";
    msg.textContent = `Gagal: ${e.message}`;
  } finally {
    btn.disabled = false;
  }
}

// ---- wiring ----------------------------------------------------------------------------------
$("settings-form").addEventListener("submit", saveSettings);
$("password-form").addEventListener("submit", changePassword);
$("period-new").addEventListener("click", newPeriod);
$("test-telegram").addEventListener("click", () => runTest("telegram"));
$("test-llm").addEventListener("click", () => runTest("llm"));

async function refreshPeriod() {
  try {
    renderPeriod(await api("/api/state"));
  } catch (e) {
    console.warn("state:", e.message);
  }
}

async function main() {
  const state = await initShell();
  if (state) renderPeriod(state);
  else setPeriodBlocked("");  // state unknown: the server still refuses with 409 when busy
  connectWs(({ type }) => {
    if (type === "position") refreshPeriod();
  });
  await loadSettings();
}

main();
