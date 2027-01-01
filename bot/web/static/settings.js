// Setting (spec 6.10): BotSettings form with ranges, new paper period, password change.
import { api, confirmDialog, connectWs, el, fmtWib, initShell, setBotEnabled } from "/static/shell.js";
import { infoIcon } from "/static/info.js";
import { accountLabel, periodSummary } from "/static/labels.js";
import { FIELDS, GROUPS, hostOf } from "/static/setting-fields.js";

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
      placeholder: s[`${f.key}_set`] ? "tersimpan, isi untuk mengganti" : "belum diisi" });
  }
  if (f.scheme) return el("input", { ...base, type: "text", inputmode: "url", autocomplete: "off", spellcheck: "false", value: s[f.key] });
  return el("input", { ...base, type: "number", inputmode: f.int ? "numeric" : "decimal",
    min: f.min, max: f.max, step: f.int ? 1 : f.step, value: String(s[f.key]), required: true });
}

function labelRow(id, label, info) {
  return el("div", { class: "label-row" }, el("label", { for: id, text: label }), infoIcon(label, info));
}

function fieldRow(f, s) {
  const input = fieldInput(f, s);
  const hint = [f.min !== undefined ? `${f.min}–${f.max}` : "", f.hint || "", f.restart ? "perlu restart bot" : ""]
    .filter(Boolean).join(", ");
  const field = el("div", { class: "field" },
    labelRow(input.id, f.label, f.info),
    input,
    hint ? el("span", { class: "hint", text: hint }) : null,
    el("p", { class: "error", "data-error": f.key }));
  return f.clear && s[`${f.key}_set`] ? el("div", {}, field, clearToggle(f, input)) : field;
}

/** Toggle hapus nilai rahasia yang tersimpan; baru terjadi saat Simpan ditekan. */
function clearToggle(f, input) {
  const hint = input.placeholder;
  const box = el("input", { type: "checkbox", name: `clear_${f.key}`, onchange: () => {
    input.disabled = box.checked;
    if (box.checked) input.value = "";
    input.placeholder = box.checked ? "akan dihapus saat Simpan" : hint;
  } });
  return el("label", { class: "check" }, box, el("span", { text: f.clear }),
    infoIcon(f.clear, "Aktifkan lalu tekan Simpan untuk menghapus nilai yang tersimpan. Notifikasi Telegram berhenti sampai diisi lagi."));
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
  const planner = el("input", { id: "s-planner_enabled", name: "planner_enabled", type: "checkbox", checked: s.planner_enabled });
  const spike = el("input", { id: "s-spike_enabled", name: "spike_enabled", type: "checkbox", checked: s.spike_enabled });
  $("settings-fields").replaceChildren(
    el("label", { class: "check", for: enabled.id }, enabled,
      el("span", {}, "Bot aktif", el("span", { class: "check-note", text: "Kalau nonaktif: tanpa entry baru, posisi terbuka tetap dikelola" })),
      infoIcon("Bot aktif", "Saklar untuk entry AI. Kalau dimatikan, AI tidak membuat order baru, tetapi order limit yang sudah menunggu masih bisa terisi dan posisi yang terbuka tetap dijaga sampai ditutup. AI Perencana dan Lonjakan juga berhenti membuka posisi baru. Akun pembanding T1 dan T1-LONG tetap berjalan.")),
    el("p", { class: "error", "data-error": "bot_enabled" }),
    el("label", { class: "check", for: planner.id }, planner,
      el("span", {}, "AI Perencana", el("span", { class: "check-note",
        text: "Akun paper terpisah, menambah biaya AI. Kalau nonaktif: tanpa entry baru, posisi terbuka tetap dijaga" })),
      infoIcon("AI Perencana", "Akun paper terpisah dari akun AI. AI menulis skenario tiap jam, lalu kode masuk saat candle 15 menit mengonfirmasi. Posisi diperiksa tiap 15 menit dan bisa ditambah sekali. Pemakaian kuota atau biaya AI bertambah, sampai 96 panggilan per hari bila posisi terus terbuka. Kalau dimatikan, skenario dihapus dan tidak ada entry baru atau tambahan posisi, tetapi posisi yang terbuka tetap dijaga. Akun ini juga berhenti bila Bot aktif dimatikan.")),
    el("p", { class: "error", "data-error": "planner_enabled" }),
    el("label", { class: "check", for: spike.id }, spike,
      el("span", {}, "Lonjakan", el("span", { class: "check-note",
        text: "Akun paper terpisah, tanpa biaya AI. Kalau nonaktif: tanpa entry baru, posisi terbuka tetap dijaga" })),
      infoIcon("Lonjakan", "Akun paper yang langsung mengikuti lonjakan harga dan tembus rentang 24 jam dengan volume kuat, tanpa AI, lalu keluar lewat trailing stop. Saat masuk searah lonjakan, posisi AI Perencana yang berlawanan ditutup; posisi akun AI tidak disentuh. Kalau dimatikan, tidak ada entry baru dan posisi AI Perencana tidak ditutup, tetapi posisi Lonjakan yang terbuka tetap dijaga. Akun ini juga berhenti bila Bot aktif dimatikan.")),
    el("p", { class: "error", "data-error": "spike_enabled" }),
    ...GROUPS.map((g) => groupBox(g, s, shown.get(g.title) ?? false)));
  $("settings-save").disabled = false;
}

/** Reads the form; returns {values} or {errors: {key: message}}. Rahasia yang kosong = tidak diubah. */
function readSettings(form) {
  const values = { bot_enabled: form.elements.bot_enabled.checked,
    planner_enabled: form.elements.planner_enabled.checked, spike_enabled: form.elements.spike_enabled.checked };
  const errors = {};
  for (const f of FIELDS) {
    const raw = form.elements[f.key].value.trim();
    if (f.secret) {
      if (form.elements[`clear_${f.key}`]?.checked) values[f.key] = null;
      else if (raw) values[f.key] = raw;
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

/** `#s-<key>` (tautan dari halaman Proses): buka grup isian itu lalu fokus. */
function openFromHash() {
  if (!location.hash.startsWith("#s-")) return;
  const form = $("settings-form");
  const key = location.hash.slice(3);
  const input = document.getElementById("s-" + key);  // form.elements[key] bisa bukan isian (mis. "length")
  if (!input) return;
  revealField(form, key);
  input.scrollIntoView({ block: "center" });
}

async function loadSettings() {
  try {
    view.saved = await api("/api/settings");
    renderSettings(view.saved);
    openFromHash();
  } catch (e) {
    $("settings-fields").replaceChildren(el("div", { class: "error", text: e.message }));
  }
}

// ---- paper period ------------------------------------------------------------------------
let period = null;  // periode yang sedang tampil

function renderPeriod(state) {
  period = state.period;
  $("period-head").textContent = `#${period.id}, sejak ${fmtWib(period.started_ts, true)} WIB`;
  $("period-new").disabled = false;
}

function periodError(text) {
  $("period-msg").className = "error";
  $("period-msg").textContent = text;
}

async function newPeriod() {
  const btn = $("period-new"), msg = $("period-msg");
  btn.disabled = true;
  msg.className = "note";
  msg.textContent = "";
  try {
    const { id } = period, state = await api("/api/state");  // posisi dan R terbaru untuk konfirmasinya
    const ok = state.period.id !== id || await confirmDialog("Mulai periode baru untuk semua akun?", periodSummary(state), "Mulai");
    if (!ok) return;
    msg.textContent = "Menunggu harga live\u2026";
    const p = await api("/api/periods", { body: { number: id } });
    const versions = Object.entries(p.versions).map(([account, n]) => `${accountLabel(account)} versi ${n}`);
    msg.textContent = `${[`Periode #${p.id} dimulai`, ...versions].join(", ")}.`;
  } catch (e) {
    periodError(`Gagal: ${e.message}`);
  } finally {
    btn.disabled = false;
    await refreshState();
  }
}

// ---- versions of AI Perencana and Lonjakan -----------------------------------------------------
const versions = { AIP: null, SPK: null };  // versi yang sedang tampil

function renderVersion(account, v) {
  versions[account] = v;
  $(`version-head-${account}`).textContent = `Versi ${v.number}${v.started_ts ? `, sejak ${fmtWib(v.started_ts, true)}` : ""}${v.trades ? "" : ", belum ada trade"}`;
  $(`version-new-${account}`).disabled = !v.trades;
  versionMsg(account, "");
}

const renderVersions = (state) => {
  renderVersion("AIP", state.planner.version);
  renderVersion("SPK", state.spike.version);
};

function versionMsg(account, text) {
  $(`version-msg-${account}`).className = "note error";
  $(`version-msg-${account}`).textContent = text;
}

async function newVersion(account) {
  const { number } = versions[account];
  const ok = await confirmDialog(
    `Tutup ${accountLabel(account)} versi ${number} dan mulai versi ${number + 1}?`,
    `Hasil dan rapor ${accountLabel(account)} dihitung lagi dari 0. Saldo, Daily Brake, Setting, dan akun lain tidak berubah. `
      + "Posisi yang masih terbuka tetap dijaga dan hasilnya masuk versi lama. Tidak bisa dibatalkan.",
    "Mulai versi baru",
  );
  if (!ok) return;
  $(`version-new-${account}`).disabled = true;
  try {
    renderVersion(account, await api(`/api/versions?account=${account}`, { body: { number } }));
  } catch (e) {
    $(`version-new-${account}`).disabled = false;
    if (e.status === 409) await refreshState();  // versinya sudah diganti dari perangkat lain
    versionMsg(account, `Gagal: ${e.message}`);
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

// ---- tes Telegram ------------------------------------------------------------------------------
async function testTelegram() {
  const btn = $("test-telegram");
  const msg = $("test-telegram-msg");
  btn.disabled = true;
  msg.className = "note";
  msg.textContent = "Mengirim…";
  try {
    const r = await api("/api/test/telegram", { body: {} });
    msg.className = r.ok ? "note" : "error";
    msg.textContent = `${r.ok ? "Berhasil" : "Gagal"}: ${r.detail}`;
  } catch (e) {
    msg.className = "error";
    msg.textContent = `Gagal: ${e.message}`;
  } finally {
    btn.disabled = false;
  }
}

// ---- koneksi AI ------------------------------------------------------------------------------
const KINDS = {
  openai: { label: "OpenAI-compatible", url: "https://api.deepinfra.com/v1/openai", model: "Qwen/Qwen3.5-397B-A17B" },
  anthropic: { label: "Anthropic (Claude)", url: "https://api.anthropic.com", model: "claude-haiku-5-5" },
};
const THINKING = { auto: "bawaan model", on: "aktif", off: "mati" };

/** Pesan di bawah tabel, atau di kartu koneksi yang dipakai (where "llm-active-msg"). */
function llmMsg(text, isError = false, where = "llm-list-msg") {
  $(where).className = isError ? "error" : "note";
  $(where).textContent = text;
}

const llmType = (c) => `${KINDS[c.kind].label}, ${hostOf(c.base_url)}`;
const llmKeyWarning = (c) => (c.key_ok ? null : el("div", { class: "llm-sub down", text: "API key tidak terbaca, isi ulang lewat Ubah" }));

function llmActiveCard(c) {
  return [
    el("div", {}, el("span", { class: "llm-name", text: c.name }), el("span", { class: "st-badge st-accepted", text: "Dipakai" })),
    el("div", { class: "llm-sub", text: c.model }),
    el("div", { class: "llm-sub", text: `${llmType(c)}, thinking ${THINKING[c.thinking]}` }),
    llmKeyWarning(c),
    el("div", { class: "actions" },
      el("button", { class: "btn", type: "button", text: "Tes", onclick: (ev) => testLlm(c, ev.currentTarget, "llm-active-msg") })),
  ].filter(Boolean);
}

function llmTable(list) {
  const cell = (label, ...content) => el("td", { "data-label": label }, ...content);
  const btn = (text, onclick) => el("button", { class: "btn", type: "button", text, onclick });
  return el("table", { class: "llm-table" },
    el("thead", {}, el("tr", {}, ["Nama", "Model", "Tipe", "Thinking", "Aksi"].map((t) => el("th", { text: t })))),
    el("tbody", {}, list.map((c) => el("tr", {},
      cell("Nama", el("span", { class: "llm-name", text: c.name }),
        c.active ? el("span", { class: "st-badge st-accepted", text: "Dipakai" }) : null, llmKeyWarning(c)),
      cell("Model", c.model),
      cell("Tipe", KINDS[c.kind].label, el("div", { class: "llm-sub", text: hostOf(c.base_url) })),
      cell("Thinking", THINKING[c.thinking]),
      el("td", {}, el("div", { class: "llm-btns" },
        c.active ? null : btn("Pakai", () => useLlm(c)),
        btn("Tes", (ev) => testLlm(c, ev.currentTarget)),
        btn("Ubah", () => editLlm(c)),
        c.active ? null : btn("Hapus", () => deleteLlm(c))))))));
}

function renderLlm(list) {
  const active = list.find((c) => c.active);
  $("llm-sum").textContent = `${list.length} koneksi, ${active ? active.name : "belum ada yang dipakai"}`;
  $("llm-active").replaceChildren(...(active ? llmActiveCard(active)
    : [el("div", { class: "muted", text: "Belum ada koneksi yang dipakai, jadi AI tidak bisa memutuskan. Pilih di Kelola koneksi." })]));
  llmMsg("", false, "llm-active-msg");
  $("llm-list").replaceChildren(list.length ? llmTable(list) : el("div", { class: "muted", text: "Belum ada koneksi." }));
}

async function loadLlm() {
  try {
    renderLlm(await api("/api/llm"));
  } catch (e) {
    for (const id of ["llm-active", "llm-list"]) $(id).replaceChildren(el("div", { class: "error", text: e.message }));
  }
}

async function useLlm(c) {
  if (!await confirmDialog(`Pakai ${c.name}?`, `Entry Agent, Position Manager, dan AI Perencana memakai ${c.model} mulai panggilan berikutnya.`, "Pakai")) return;
  try {
    renderLlm(await api(`/api/llm/${c.id}/activate`, { body: {} }));
    llmMsg(`${c.name} sekarang dipakai bot.`);
  } catch (e) {
    llmMsg(`Gagal: ${e.message}`, true);
  }
}

async function deleteLlm(c) {
  if (!await confirmDialog(`Hapus ${c.name}?`, "API key yang tersimpan ikut terhapus dan tidak bisa dikembalikan.", "Hapus", true)) return;
  try {
    renderLlm(await api(`/api/llm/${c.id}`, { method: "DELETE" }));
    llmMsg(`${c.name} dihapus.`);
  } catch (e) {
    llmMsg(`Gagal: ${e.message}`, true);
  }
}

async function testLlm(c, btn, where) {
  btn.disabled = true;
  llmMsg(`Menghubungi ${c.name}…`, false, where);
  try {
    const r = await api(`/api/llm/${c.id}/test`, { body: {} });
    if (r.ok) {
      const tokens = r.completion_tokens == null ? "" : `, ${r.completion_tokens} token keluar`;
      llmMsg(`${c.name} berhasil: ${r.detail} Jawaban: “${r.reply}”${tokens}`, false, where);
    } else llmMsg(`${c.name} gagal: ${r.detail}`, true, where);
  } catch (e) {
    llmMsg(`${c.name} gagal: ${e.message}`, true, where);
  } finally {
    btn.disabled = false;
  }
}

function llmField(name, label, input, info, hint) {
  input.id = `llm-${name}`;
  input.name = name;
  return el("div", { class: "field" }, labelRow(input.id, label, info), input,
    hint ? el("span", { class: "hint", text: hint }) : null,
    el("p", { class: "error", "data-error": name }));
}

function options(map, selected) {
  return Object.entries(map).map(([v, text]) => el("option", { value: v, text, selected: v === selected }));
}

/** Form tambah (c kosong) atau ubah koneksi. API key tersimpan tidak pernah ditampilkan. */
function editLlm(c) {
  const text = (value, attrs = {}) => el("input", { type: "text", autocomplete: "off", spellcheck: "false", value: value || "", ...attrs });
  const kind = el("select", {}, options(Object.fromEntries(Object.entries(KINDS).map(([k, v]) => [k, v.label])), c?.kind || "openai"));
  const url = text(c?.base_url, { inputmode: "url", maxlength: 200 });
  const model = text(c?.model, { maxlength: 100 });
  const hints = () => { url.placeholder = KINDS[kind.value].url; model.placeholder = KINDS[kind.value].model; };
  kind.addEventListener("change", hints);
  hints();
  const msg = el("p", { class: "error", role: "alert" });
  const close = () => { dlg.close(); dlg.remove(); };
  const saveBtn = el("button", { class: "btn primary", type: "submit", text: "Simpan" });
  const form = el("form", { novalidate: true },
    el("div", { class: "modal-body" },
      el("h3", { class: "modal-title", text: c ? "Ubah koneksi AI" : "Tambah koneksi AI" }),
      llmField("name", "Nama koneksi", text(c?.name, { maxlength: 60, placeholder: "DeepInfra - Qwen" }),
        "Nama bebas untuk membedakan koneksi di daftar. Tidak memengaruhi cara kerja AI."),
      llmField("kind", "Tipe API", kind,
        "Format yang dipakai penyedia. Pilih Anthropic untuk API Claude langsung; penyedia lain seperti DeepInfra atau NanoGPT memakai OpenAI-compatible."),
      llmField("base_url", "URL", url,
        "Alamat API dari dokumentasi penyedia. Contoh untuk tipe yang dipilih tampil di kolom yang kosong."),
      llmField("model", "Model", model,
        "Nama model persis seperti di daftar model penyedia, termasuk huruf besar-kecil dan garis miring."),
      llmField("thinking", "Thinking", el("select", {}, options(
        { auto: "Bawaan model (tidak dikirim)", on: "Aktif", off: "Mati" }, c?.thinking || "off")),
        "Apakah model berpikir dulu sebelum menjawab. Bawaan model berarti bot tidak mengirim pilihan ini dan penyedia yang menentukan.",
        "Aktif lebih lambat dan memakai lebih banyak token. Kalau tes ditolak penyedia, pilih bawaan model."),
      llmField("api_key", "API key", el("input", { type: "password", autocomplete: "new-password",
        placeholder: c ? "tersimpan, isi untuk mengganti" : "" }),
        "Kunci rahasia dari akun Anda di penyedia AI; pemakaian ditagih ke akun itu. Setelah disimpan, nilainya tidak ditampilkan lagi.",
        "disimpan terenkripsi"),
      msg),
    el("div", { class: "modal-actions" },
      el("button", { class: "btn", type: "button", text: "Batal", onclick: close }), saveBtn));
  const dlg = el("dialog", { class: "modal" }, form);
  dlg.addEventListener("cancel", (ev) => { ev.preventDefault(); close(); });
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    clearErrors(form);
    msg.textContent = "";
    saveBtn.disabled = true;
    const body = Object.fromEntries(new FormData(form));
    try {
      renderLlm(await api(c ? `/api/llm/${c.id}` : "/api/llm", { method: c ? "PUT" : "POST", body }));
      close();
      llmMsg(`${body.name.trim()} tersimpan.`);
    } catch (e) {
      if (!(e.status === 422 && showFieldError(form, e.message))) msg.textContent = `Gagal menyimpan: ${e.message}`;
    } finally {
      saveBtn.disabled = false;
    }
  });
  document.body.append(dlg);
  dlg.showModal();
  form.elements.name.focus();
}

const PASSWORD_INFO = {
  "pw-old": "Password yang sekarang dipakai untuk login ke halaman ini.",
  "pw-new": "Password login yang baru, minimal 10 karakter. Setelah diganti, perangkat lain yang sedang login otomatis keluar.",
  "pw-confirm": "Ketik ulang password baru untuk memastikan tidak salah ketik.",
};

function addPasswordInfo() {
  for (const [id, info] of Object.entries(PASSWORD_INFO)) {
    const label = document.querySelector(`label[for="${id}"]`);
    label.replaceWith(labelRow(id, label.textContent, info));
  }
}

// ---- wiring ----------------------------------------------------------------------------------
addPasswordInfo();
$("settings-form").addEventListener("submit", saveSettings);
$("password-form").addEventListener("submit", changePassword);
$("period-new").addEventListener("click", newPeriod);
for (const account of Object.keys(versions)) $(`version-new-${account}`).addEventListener("click", () => newVersion(account));
$("test-telegram").addEventListener("click", testTelegram);
$("llm-add").addEventListener("click", () => editLlm(null));

async function refreshState() {
  try {
    const state = await api("/api/state");
    renderPeriod(state);
    renderVersions(state);
  } catch (e) {
    console.warn("state:", e.message);
  }
}

async function main() {
  const shell = initShell();
  const loads = [loadSettings(), loadLlm()];
  const state = await shell;
  if (state) {
    renderPeriod(state);
    renderVersions(state);
  } else {
    periodError("Periode gagal dimuat, muat ulang halaman.");
    for (const account of Object.keys(versions)) versionMsg(account, "Versi gagal dimuat, muat ulang halaman.");
  }
  connectWs(({ type }) => {
    if (type === "position") refreshState();
  });
  await Promise.all(loads);
}

main();
