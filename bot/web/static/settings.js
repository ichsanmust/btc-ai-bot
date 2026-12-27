// Setting (spec 6.10): BotSettings form with ranges, new paper period, password change.
import { api, connectWs, el, fmtWib, initShell, setBotEnabled } from "/static/shell.js";
import { infoIcon } from "/static/info.js";

// Ranges mirror bot/settings_store.py _RANGES and bot/env_settings.py; the server validates again (422 "<field>: ...").
// Semua grup terlipat dan menampilkan ringkasan nilainya, supaya halaman tetap pendek.
const pct = (v) => `${v}%`;
const GROUPS = [
  { title: "Risiko", summary: (s) => `${pct(s.risk_per_trade_pct)} per trade, leverage maks ${s.max_leverage}×`, fields: [
    { key: "risk_per_trade_pct", label: "Risk per trade (%)", min: 0.1, max: 5, step: 0.1,
      info: "Berapa persen saldo akun AI yang hilang kalau satu trade kena stop loss (belum termasuk fee dan slippage). Contoh: saldo 1.000 USDT dan risk 1% berarti rugi sekitar 10 USDT. Ukuran posisi dihitung otomatis dari angka ini. Akun T1 dan T1-LONG tetap memakai 1%." },
    { key: "max_leverage", label: "Maks leverage", min: 1, max: 100, int: true,
      info: "Batas leverage tertinggi untuk semua akun. Bot memilih leverage terendah yang cukup untuk ukuran posisinya. Kalau butuh lebih dari batas ini, entry dibatalkan." },
    { key: "min_rr", label: "Min R:R", min: 1, max: 5, step: 0.1,
      info: "Perbandingan minimal antara target untung dan risiko rugi. Contoh: 1,5 berarti jarak ke take profit minimal 1,5 kali jarak ke stop loss. Entry AI di bawah angka ini ditolak." },
    { key: "max_daily_loss_pct", label: "Maks rugi harian (%)", min: 1, max: 20, step: 0.1,
      info: "Kalau rugi bersih dari trade yang sudah ditutup hari ini mencapai persen ini dari saldo awal hari, AI berhenti membuka posisi baru sampai hari berganti (00.00 WIB). Posisi yang masih terbuka tidak ikut dihitung." },
    { key: "max_entries_per_day", label: "Maks entry per hari", min: 1, max: 20, int: true,
      info: "Jumlah entry AI paling banyak dalam satu hari WIB. Order limit yang akhirnya tidak terisi juga dihitung." },
    { key: "max_losing_streak", label: "Maks rugi berturut", min: 1, max: 10, int: true,
      info: "Kalau AI rugi sebanyak ini berturut-turut dalam satu hari WIB, entry baru dihentikan sampai hari berganti. Satu trade yang tidak rugi mengulang hitungan dari nol." },
  ] },
  { title: "Waktu", summary: (s) => `posisi maks ${s.max_hold_hours} jam, cooldown ${s.sl_cooldown_minutes} menit`, fields: [
    { key: "max_hold_hours", label: "Maks lama posisi (jam)", min: 1, max: 72, int: true,
      info: "Posisi AI yang masih terbuka setelah selama ini ditutup otomatis di harga pasar, untung atau rugi. Perubahan hanya berlaku untuk posisi baru." },
    { key: "sl_cooldown_minutes", label: "Cooldown setelah SL (menit)", min: 0, max: 1440, int: true,
      info: "Waktu tunggu setelah AI kena stop loss sebelum boleh membuka posisi baru biasa. Re-entry tidak ikut menunggu. Isi 0 untuk tanpa jeda." },
    { key: "reentry_window_minutes", label: "Jendela re-entry (menit)", min: 0, max: 720, int: true,
      info: "Setelah kena stop loss, harga kadang cepat berbalik ke arah semula. Selama waktu ini, kalau harga kembali melewati level SL, AI ditanya sekali lagi apakah mau masuk lagi. Makin besar angkanya, makin lama peluang itu ditunggu." },
  ] },
  { title: "Simulasi paper", summary: (s) => `taker ${pct(s.taker_fee_pct)}, maker ${pct(s.maker_fee_pct)}, slippage ${pct(s.slippage_pct)}`,
    note: "Biaya baru langsung dipakai semua akun, termasuk saat posisi yang sudah terbuka ditutup.", fields: [
    { key: "taker_fee_pct", label: "Fee taker (%)", min: 0, max: 1, step: 0.001,
      info: "Biaya simulasi untuk order yang langsung dieksekusi: entry market, stop loss, dan penutupan di harga pasar. Dihitung dari nilai posisi, bukan dari margin." },
    { key: "maker_fee_pct", label: "Fee maker (%)", min: 0, max: 1, step: 0.001,
      info: "Biaya simulasi untuk order yang menunggu di harga tertentu: entry limit dan take profit. Dihitung dari nilai posisi, bukan dari margin." },
    { key: "slippage_pct", label: "Slippage (%)", min: 0, max: 1, step: 0.001,
      info: "Selisih antara harga yang terlihat dan harga yang didapat. Simulasi membuat harga entry market, stop loss, dan penutupan pasar lebih buruk sebesar persen ini. Entry limit dan take profit tidak terkena." },
    { key: "liq_buffer_pct", label: "Jarak aman likuidasi (%)", min: 0, max: 5, step: 0.05, hint: "jarak likuidasi di luar SL",
      info: "Harga likuidasi harus berada di luar stop loss dengan jarak minimal sebesar persen ini, supaya posisi kena SL dulu sebelum terlikuidasi. Kalau tidak terpenuhi, entry dibatalkan." },
    { key: "mmr_fallback", label: "MMR cadangan", min: 0.0001, max: 0.1, step: 0.0001, restart: true,
      hint: "misalnya 0.004 = 0,4%, dipakai bila MEXC tidak menjawab",
      info: "Maintenance margin rate: margin minimal yang diminta bursa, dipakai untuk menghitung harga likuidasi. Bot mengambil angka aslinya dari MEXC saat start; nilai ini hanya dipakai kalau pengambilan itu gagal." },
    { key: "paper_start_equity", label: "Equity awal paper (USDT)", min: 100, max: 1000000, step: 1,
      hint: "dipakai saat periode paper baru dimulai",
      info: "Saldo awal akun AI, T1, dan T1-LONG setiap kali periode paper baru dimulai. Mengubahnya tidak mengubah saldo periode yang sedang berjalan." },
  ] },
  { title: "Telegram & MEXC", summary: (s) => `Telegram ${s.telegram_bot_token_set && s.telegram_chat_id_set ? "terisi" : "belum diisi"}, ${hostOf(s.mexc_base_url)}`, fields: [
    { key: "telegram_bot_token", label: "Token bot Telegram", secret: true, clear: "Hapus token tersimpan",
      info: "Kunci bot Telegram yang mengirim notifikasi. Didapat dari @BotFather di Telegram, bentuknya angka:huruf. Tanpa token, notifikasi tidak dikirim. Setelah disimpan, nilainya tidak ditampilkan lagi." },
    { key: "telegram_chat_id", label: "Chat ID Telegram", secret: true, clear: "Hapus chat ID tersimpan",
      info: "Tujuan notifikasi: ID chat pribadi atau grup (angka, untuk grup biasanya diawali minus), atau @nama channel. Setelah menyimpan, coba tombol Tes kirim Telegram." },
    { key: "mexc_base_url", label: "Alamat REST MEXC", scheme: "https://", restart: true,
      info: "Alamat untuk mengambil data dari MEXC, misalnya candle. Ganti hanya kalau alamat biasa tidak bisa dibuka dan Anda memakai alamat pengganti (mirror)." },
    { key: "mexc_ws_url", label: "Alamat WebSocket MEXC", scheme: "wss://", restart: true,
      info: "Alamat untuk menerima harga live dari MEXC. Kalau salah, bot tidak menerima harga langsung. Ganti hanya kalau memakai alamat pengganti (mirror)." },
  ] },
];
const FIELDS = GROUPS.flatMap((g) => g.fields);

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
  $("settings-fields").replaceChildren(
    el("label", { class: "check", for: enabled.id }, enabled,
      el("span", {}, "Bot aktif", el("span", { class: "check-note", text: "Kalau nonaktif: tanpa entry baru, posisi terbuka tetap dikelola" })),
      infoIcon("Bot aktif", "Saklar untuk entry AI. Kalau dimatikan, AI tidak membuat order baru, tetapi order limit yang sudah menunggu masih bisa terisi dan posisi yang terbuka tetap dijaga sampai ditutup. Akun pembanding T1 dan T1-LONG tetap berjalan.")),
    el("p", { class: "error", "data-error": "bot_enabled" }),
    ...GROUPS.map((g) => groupBox(g, s, shown.get(g.title) ?? false)));
  $("settings-save").disabled = false;
}

/** Reads the form; returns {values} or {errors: {key: message}}. Rahasia yang kosong = tidak diubah. */
function readSettings(form) {
  const values = { bot_enabled: form.elements.bot_enabled.checked };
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
  $("period-head").textContent = `#${state.period.id}, sejak ${fmtWib(state.period.started_ts, true)} WIB`;
  const busy = ["AI", "T1", "T1L"].filter((a) => state.positions[a]);
  setPeriodBlocked(busy.length ? `Tidak bisa: ${busy.map((a) => (a === "T1L" ? "T1-LONG" : a)).join(", ")} masih punya posisi terbuka atau order pending.` : "");
}

function confirmDialog(title, message, confirmLabel = "Lanjutkan", danger = false) {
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
    $("period-head").textContent = `#${p.id}, sejak ${fmtWib(p.started_ts, true)} WIB`;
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
  if (!await confirmDialog(`Pakai ${c.name}?`, `Entry Agent dan Position Manager memakai ${c.model} mulai panggilan berikutnya.`, "Pakai")) return;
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
$("test-telegram").addEventListener("click", testTelegram);
$("llm-add").addEventListener("click", () => editLlm(null));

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
  await Promise.all([loadSettings(), loadLlm()]);
}

main();
