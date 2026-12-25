// Ikon "i" di samping nama isian: arahkan mouse untuk melihat penjelasan, klik atau ketuk untuk menahannya terbuka.
import { el } from "/static/shell.js";

const GAP = 8;
const HIDE_DELAY = 150;  // cukup untuk memindahkan mouse dari ikon ke kotaknya

let owner = null;   // ikon yang penjelasannya sedang tampil
let pinned = false; // dibuka lewat klik: tidak tertutup saat mouse pergi
let timer = 0;
// popover = lapisan teratas, jadi tidak terpotong kartu dan tetap tampil di dalam dialog.
const tip = el("div", { class: "info-tip", id: "info-tip", popover: "manual", role: "status" });

function hide() {
  clearTimeout(timer);
  if (tip.matches(":popover-open")) tip.hidePopover();
  owner?.setAttribute("aria-expanded", "false");
  owner = null;
  pinned = false;
}

function hideSoon() {
  clearTimeout(timer);
  if (!pinned) timer = setTimeout(hide, HIDE_DELAY);
}

function place(btn) {
  const b = btn.getBoundingClientRect();
  const { width, height } = tip.getBoundingClientRect();
  const left = Math.min(Math.max(GAP, b.left + b.width / 2 - width / 2), innerWidth - width - GAP);
  const below = b.bottom + GAP;
  const top = below + height > innerHeight - GAP && b.top - GAP - height >= GAP ? b.top - GAP - height : below;
  tip.style.left = `${left}px`;
  tip.style.top = `${top}px`;
}

function show(btn, text) {
  clearTimeout(timer);
  if (owner === btn) return;
  hide();
  owner = btn;
  (btn.closest("label") || btn).after(tip);  // di luar label, supaya klik di kotak tidak menggeser toggle
  tip.showPopover();
  tip.textContent = text;  // diisi setelah tampil supaya dibacakan pembaca layar
  place(btn);
  btn.setAttribute("aria-expanded", "true");
}

/** Tombol ikon info untuk isian `label`. */
export function infoIcon(label, text) {
  const btn = el("button", { class: "info", type: "button", text: "i", "aria-label": `Penjelasan ${label}`,
    "aria-expanded": "false", "aria-controls": tip.id });
  btn.addEventListener("pointerenter", (ev) => { if (ev.pointerType === "mouse") show(btn, text); });
  btn.addEventListener("pointerleave", (ev) => { if (ev.pointerType === "mouse") hideSoon(); });
  btn.addEventListener("blur", hideSoon);
  btn.addEventListener("click", () => {
    if (owner === btn && pinned) return hide();
    show(btn, text);
    pinned = true;
  });
  return btn;
}

tip.addEventListener("pointerenter", () => clearTimeout(timer));
tip.addEventListener("pointerleave", (ev) => { if (ev.pointerType === "mouse") hideSoon(); });
document.addEventListener("pointerdown", (ev) => {
  if (owner && !tip.contains(ev.target) && !owner.contains(ev.target)) hide();
});
document.addEventListener("keydown", (ev) => {
  if (ev.key !== "Escape" || !owner) return;
  ev.preventDefault();  // Esc pertama menutup penjelasan, bukan dialog di belakangnya
  hide();
}, true);
document.addEventListener("scroll", (ev) => { if (owner && ev.target !== tip) hide(); }, true);
addEventListener("resize", hide);
