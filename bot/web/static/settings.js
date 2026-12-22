// Setting (spec 6.10): BotSettings form with ranges, new paper period, password change.
import { api, connectWs, el, fmtWib, initShell, setBotEnabled } from "/static/shell.js";

// Ranges mirror bot/settings_store.py _RANGES; the server validates again (422 "<field>: ...").
const FIELDS = [
  { key: "risk_per_trade_pct", label: "Risk per trade (%)", min: 0.1, max: 5, step: 0.1 },
  { key: "max_entries_per_day", label: "Maks entry per hari", min: 1, max: 20, int: true },
  { key: "max_losing_streak", label: "Maks rugi berturut", min: 1, max: 10, int: true },
  { key: "max_daily_loss_pct", label: "Maks rugi harian (%)", min: 1, max: 20, step: 0.1 },
  { key: "min_rr", label: "Min R:R", min: 1, max: 5, step: 0.1 },
  { key: "max_hold_hours", label: "Maks lama posisi (jam)", min: 1, max: 72, int: true },
  { key: "sl_cooldown_minutes", label: "Cooldown setelah SL (menit)", min: 0, max: 1440, int: true },
  { key: "reentry_window_minutes", label: "Jendela re-entry (menit)", min: 0, max: 720, int: true },
  { key: "max_leverage", label: "Maks leverage", min: 1, max: 100, int: true },
  { key: "paper_start_equity", label: "Equity awal paper (USDT)", min: 100, max: 1000000, step: 1,
    hint: "dipakai saat periode paper baru dimulai" },
];
const MODEL_MAX = 100;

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
function numberField(f, value) {
  const input = el("input", { id: `s-${f.key}`, name: f.key, type: "number", inputmode: f.int ? "numeric" : "decimal",
    min: f.min, max: f.max, step: f.int ? 1 : f.step, value: String(value), required: true });
  return el("div", { class: "field" },
    el("label", { for: input.id, text: f.label }),
    input,
    el("span", { class: "hint", text: `${f.min}–${f.max}${f.hint ? ` · ${f.hint}` : ""}` }),
    el("p", { class: "error", "data-error": f.key }));
}

function renderSettings(s) {
  const enabled = el("input", { id: "s-bot_enabled", name: "bot_enabled", type: "checkbox", checked: s.bot_enabled });
  const breakout = el("input", { id: "s-breakout_enabled", name: "breakout_enabled", type: "checkbox", checked: s.breakout_enabled });
  const model = el("input", { id: "s-llm_model", name: "llm_model", type: "text", maxlength: MODEL_MAX,
    value: s.llm_model, placeholder: "kosong = LLM_MODEL dari .env", autocomplete: "off" });
  $("settings-fields").replaceChildren(
    el("label", { class: "check", for: enabled.id }, enabled,
      el("span", {}, "Bot aktif ", el("span", { class: "muted", text: "· nonaktif = tanpa entry baru, posisi terbuka tetap dikelola" }))),
    el("p", { class: "error", "data-error": "bot_enabled" }),
    // bot yang belum di-restart belum mengenal setting ini dan menolak kunci asing
    ...("breakout_enabled" in s ? [
      el("label", { class: "check", for: breakout.id }, breakout,
        el("span", {}, "Entry breakout ", el("span", { class: "muted", text: "· AI juga dipanggil saat harga melonjak > 3× ATR" }))),
      el("p", { class: "error", "data-error": "breakout_enabled" })] : []),
    el("div", { class: "form-grid" }, FIELDS.map((f) => numberField(f, s[f.key]))),
    el("div", { class: "field" },
      el("label", { for: model.id, text: "Model LLM (NanoGPT)" }), model,
      el("p", { class: "error", "data-error": "llm_model" })));
  $("settings-save").disabled = false;
}

/** Reads the form; returns {values} or {errors: {key: message}}. */
function readSettings(form) {
  const values = { bot_enabled: form.elements.bot_enabled.checked, llm_model: form.elements.llm_model.value.trim() };
  if (form.elements.breakout_enabled) values.breakout_enabled = form.elements.breakout_enabled.checked;
  const errors = {};
  if (values.llm_model.length > MODEL_MAX) errors.llm_model = `maks ${MODEL_MAX} karakter`;
  for (const f of FIELDS) {
    const raw = form.elements[f.key].value.trim();
    const n = Number(raw);
    if (raw === "" || !Number.isFinite(n)) errors[f.key] = "harus angka";
    else if (f.int && !Number.isInteger(n)) errors[f.key] = "harus bilangan bulat";
    else if (n < f.min || n > f.max) errors[f.key] = `di luar rentang ${f.min}–${f.max}`;
    else values[f.key] = n;
  }
  return Object.keys(errors).length ? { errors } : { values };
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
    form.querySelector(`[name="${Object.keys(errors)[0]}"]`).focus();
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
    $("settings-msg").textContent = "Tersimpan.";
  } catch (e) {
    if (!(e.status === 422 && showFieldError(form, e.message))) msg.textContent = `Gagal menyimpan: ${e.message}`;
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
