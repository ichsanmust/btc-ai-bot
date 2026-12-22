"""Laporan HTML mandiri (tanpa file luar) untuk satu percobaan replay dan perbandingan dua percobaan."""
from __future__ import annotations

from datetime import datetime, timezone
from html import escape

MIN_TRADES = 30
DASH = "—"
STOP_TEXT = {"max_calls": "dihentikan: batas panggilan", "data_end": "data habis"}
LIMITS = [
    "Asumsi waktu berpikir AI nol: setiap keputusan selesai sebelum tick berikutnya (waktu berpikir tidak dihitung).",
    "Tick adalah tiruan dari candle 5m (30 tick per candle), bukan data tick asli.",
    "Open interest kosong di replay.",
    "Bila mask aktif, harga disamarkan dengan faktor acak; angka bulat (level psikologis) ikut tersamar. "
    "Harga dan waktu di laporan ini sudah dikembalikan ke nilai asli.",
    "Counterfactual Position Manager dihitung dari candle 5m.",
    "MFE/MAE memakai seluruh candle 5m pertama dan terakhir, sehingga sedikit terlalu besar.",
    "Trade yang masih terbuka saat percobaan berhenti ditandai ke harga pasar (mark-to-market) dan ikut dihitung.",
]

CSS = """
:root{--bg:#000000;--card:#0a0c0f;--surface:#16181c;--surface-hover:#1d2026;--line:#2f3336;--line-strong:#464c52;
--text:#e7e9ea;--text-soft:#b8bec3;--muted:#71767b;--up:#00ba7c;--down:#f4212e;--down-text:#ff7b82;
--accent:#1d9bf0;--manage:#f59e0b;--fs-xs:12px;--fs-sm:13px;--fs-base:14px;--radius:16px;--radius-sm:10px}
*{box-sizing:border-box}
body{margin:0;padding:24px;background:var(--bg);color:var(--text);
font:var(--fs-base)/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,system-ui,sans-serif}
h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 10px}h3{font-size:14px;margin:16px 0 6px;color:var(--text-soft)}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:16px;margin:12px 0}
.muted{color:var(--muted)}.up{color:var(--up)}.down{color:var(--down-text)}.warn{color:var(--manage)}
table{border-collapse:collapse;width:100%;font-size:var(--fs-sm)}
th,td{padding:6px 10px;border-bottom:1px solid var(--line);text-align:right;vertical-align:top}
th:first-child,td:first-child,td.l,th.l{text-align:left}
th{color:var(--muted);font-weight:500;position:sticky;top:0;background:var(--card)}
.scroll{max-height:420px;overflow:auto;border:1px solid var(--line);border-radius:var(--radius-sm)}
.tag{display:inline-block;padding:1px 8px;border:1px solid var(--line-strong);border-radius:999px;font-size:var(--fs-xs)}
ul{margin:6px 0;padding-left:20px}select,button{background:var(--surface);color:var(--text);
border:1px solid var(--line);border-radius:var(--radius-sm);padding:4px 8px;font-size:var(--fs-sm)}
pre{white-space:pre-wrap;margin:0;font:inherit}
"""

FILTER_JS = """
function applyFilter(){var a=document.getElementById('f-action').value,s=document.getElementById('f-status').value;
document.querySelectorAll('#dec tbody tr').forEach(function(r){
r.style.display=((!a||r.dataset.action===a)&&(!s||r.dataset.status===s))?'':'none';});}
"""


def _e(v) -> str:
    return escape(str(v), quote=True)


def _num(v, nd=2, sign=False) -> str:
    if v is None:
        return DASH
    return f"{v:+.{nd}f}" if sign else f"{v:.{nd}f}"


def _pct(v) -> str:
    return DASH if v is None else f"{v * 100:.0f}%"


def _ts(ts) -> str:
    if ts is None:
        return DASH
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M")


def _px(v) -> str:
    return DASH if v is None else f"{v:,.2f}"


def _cls(v) -> str:
    return "" if v is None or v == 0 else ("up" if v > 0 else "down")


def _td(text, cls="") -> str:
    return f'<td class="{cls}">{text}</td>' if cls else f"<td>{text}</td>"


def _table(head: list[str], rows: list[str], wrap_id: str = "") -> str:
    h = "".join(f"<th>{_e(x)}</th>" for x in head)
    idattr = f' id="{wrap_id}"' if wrap_id else ""
    return f'<div class="scroll"><table{idattr}><thead><tr>{h}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def _page(title: str, body: str, script: str = "") -> str:
    js = f"<script>{script}</script>" if script else ""
    return (f'<!doctype html><html lang="id"><head><meta charset="utf-8"><title>{_e(title)}</title>'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><style>{CSS}</style></head>'
            f"<body>{body}{js}</body></html>")


def _stopped_text(w: dict) -> str:
    st, n = w.get("stopped"), w.get("open_at_stop")
    if not st:
        return f"batas waktu, {n} trade T1 terbuka (ditandai pasar)" if n else DASH
    txt = STOP_TEXT.get(st, str(st))
    if n:
        txt += f" ({n} trade terbuka ditandai ke harga pasar)"
    return txt


def _header(meta: dict) -> str:
    wins = meta.get("windows") or []
    calls = sum(w.get("calls") or 0 for w in wins)
    ptok = sum(w.get("prompt_tokens") or 0 for w in wins)
    ctok = sum(w.get("completion_tokens") or 0 for w in wins)
    open_n = sum(w.get("open_at_stop") or 0 for w in wins)
    dirty = ' <span class="tag warn">dirty: ada perubahan belum di-commit</span>' if meta.get("dirty") else ""
    masked = "ya" if meta.get("masked") else "tidak"
    dur = meta.get("duration_s")
    dur_txt = DASH if dur is None else f"{dur / 60:.1f} menit"
    settings = meta.get("settings") or {}
    env_vals = meta.get("env") or {}
    env_txt = " · ".join(f"{_e(k)} {_e(v)}" for k, v in env_vals.items())
    env_html = f'<div class="muted">Env trading: {env_txt}</div>' if env_txt else ""
    set_rows = "".join(f"<tr><td class='l'>{_e(k)}</td><td>{_e(v)}</td></tr>" for k, v in sorted(settings.items()))
    win_rows = []
    for w in wins:
        m = w.get("mask") or {}
        win_rows.append(
            f"<tr><td class='l'>{_e(w.get('name', ''))}</td><td class='l'>{_e(w.get('regime', DASH))}</td>"
            f"<td>{_e(w.get('start_real', DASH))}</td>"
            f"<td>{_e(m.get('time_shift', DASH))} / {_e(m.get('price_factor', DASH))}</td>"
            f"<td>{_e(w.get('calls', DASH))}</td><td>{_e(w.get('prompt_tokens', DASH))}</td>"
            f"<td>{_e(w.get('completion_tokens', DASH))}</td><td class='l'>{_e(_stopped_text(w))}</td></tr>")
    win_tbl = _table(["Jendela", "Rezim", "Mulai (asli)", "Geser waktu / faktor harga", "Panggilan",
                      "Token prompt", "Token jawaban", "Status"], win_rows)
    limits = "".join(f"<li>{_e(x)}</li>" for x in LIMITS)
    return (
        f"<h1>Laporan replay: {_e(meta.get('label', DASH))}</h1>"
        f'<div class="muted">run {_e(meta.get("run_id", DASH))} · commit {_e(meta.get("commit", DASH))}{dirty}'
        f' · model {_e(meta.get("model", DASH))} · seed {_e(meta.get("seed", DASH))} · mask {masked}'
        f" · durasi {_e(dur_txt)}</div>"
        f'<div class="card"><div>Panggilan LLM: {calls} · token prompt {ptok} · token jawaban {ctok}'
        f" · trade terbuka saat berhenti: {open_n}</div>{win_tbl}</div>"
        f'<div class="card"><h3>Keterbatasan</h3><ul>{limits}</ul></div>'
        f'<details class="card"><summary>Setting ({len(settings)})</summary>{env_html}'
        f'<table><tbody>{set_rows}</tbody></table></details>')


def _summary_rows(name: str, m: dict) -> list[str]:
    return _stat_rows(name, [("AI", m["ai"]), ("T1", m["t1"])])


def _stat_rows(name: str, items: list[tuple[str, dict]]) -> list[str]:
    rows = []
    for label, s in items:
        warn = ""
        if s["trades"] < MIN_TRADES:
            warn = f' <span class="warn">⚠ &lt; {MIN_TRADES} trade</span>'
        rows.append(
            f"<tr><td class='l'>{_e(name)}</td><td class='l'>{_e(label)}</td><td>{s['trades']}{warn}</td>"
            f"<td>{_pct(s['win_rate'])}</td>" + _td(_num(s["avg_r"], 2, True), _cls(s["avg_r"]))
            + _td(_num(s["total_r"], 2, True), _cls(s["total_r"]))
            + f"<td>{_num(s['max_dd_r'])}</td><td>{_num(s['avg_mfe_r'])}</td><td>{_num(s['avg_mae_r'])}</td>"
            f"<td class='l'>{_e(', '.join(f'{k}:{v}' for k, v in sorted(s['exits'].items())) or DASH)}</td></tr>")
    return rows


SUMMARY_HEAD = ["Jendela", "Akun", "Trade", "Win rate", "Rata-rata R", "Total R", "Max DD (R)",
                "MFE rata-rata", "MAE rata-rata", "Keluar"]


def _pm_section(per_window: dict[str, dict], total: dict) -> str:
    def rows(name, m):
        pm = m["pm"]
        if not pm["by_action"]:
            return [f"<tr><td class='l'>{_e(name)}</td><td class='l'>{DASH}</td><td>{DASH}</td><td>{DASH}</td>"
                    f"<td>{DASH}</td><td>{DASH}</td></tr>"]
        out = []
        for a, b in sorted(pm["by_action"].items()):
            diff = b["actual_r"] - b["hold_r"]
            out.append(f"<tr><td class='l'>{_e(name)}</td><td class='l'>{_e(a)}</td><td>{b['n']}</td>"
                       f"<td>{_num(b['actual_r'], 2, True)}</td><td>{_num(b['hold_r'], 2, True)}</td>"
                       + _td(_num(diff, 2, True), _cls(diff)) + "</tr>")
        return out
    body = [r for n, m in per_window.items() for r in rows(n, m)] + rows("TOTAL", total)
    return ("<h2>Position Manager</h2><p class='muted'>R aktual vs R bila posisi dibiarkan (hold), per aksi "
            "pertama PM. Selisih positif berarti PM menolong.</p>"
            + _table(["Jendela", "Aksi", "Jumlah", "R aktual", "R hold", "Selisih"], body))


def _decisions_summary(per_window: dict[str, dict], total: dict) -> str:
    def acts(m):
        return ", ".join(f"{_e(r)} {_e(a)}:{n}" for r in ("ENTRY", "MANAGE")
                         for a, n in sorted((m.get("decisions") or {}).get(r, {}).items())) or DASH

    def rejects(m):
        g = m.get("guard_rejects") or {}
        return ", ".join(f"{_e(k)}:{v}" for k, v in sorted(g.items())) or DASH
    rows = [f"<tr><td class='l'>{_e(n)}</td><td class='l'>{acts(m)}</td><td class='l'>{rejects(m)}</td></tr>"
            for n, m in [*per_window.items(), ("TOTAL", total)]]
    return ("<h2>Keputusan per aksi dan penolakan Risk Guard</h2>"
            + _table(["Jendela", "Keputusan per aksi (peran aksi:jumlah)", "Penolakan Risk Guard per alasan"], rows))


def _audit_section(total: dict) -> str:
    a = total["no_trade_audit"]
    if not a:
        return f"<h2>Audit NO_TRADE</h2><p class='muted'>Tidak ada keputusan NO_TRADE ({DASH}).</p>"
    n = len(a)
    valid = [x for x in a if x["long"] is not None]
    cnt = lambda key, res: sum(1 for x in valid if x[key] == res)
    ups = [x["up6h_atr"] for x in valid if x["up6h_atr"] is not None]
    dns = [x["dn6h_atr"] for x in valid if x["dn6h_atr"] is not None]
    avg = lambda xs: _num(sum(xs) / len(xs)) if xs else DASH
    rows = [
        f"<tr><td class='l'>LONG (SL 1 ATR, TP 1,5 ATR, 24 jam)</td><td>{cnt('long', 'TP')}</td>"
        f"<td>{cnt('long', 'SL')}</td><td>{cnt('long', 'NONE')}</td></tr>",
        f"<tr><td class='l'>SHORT (SL 1 ATR, TP 1,5 ATR, 24 jam)</td><td>{cnt('short', 'TP')}</td>"
        f"<td>{cnt('short', 'SL')}</td><td>{cnt('short', 'NONE')}</td></tr>"]
    return ("<h2>Audit NO_TRADE</h2>"
            f"<p class='muted'>{n} keputusan NO_TRADE, {len(valid)} bisa diaudit. Rata-rata gerak 6 jam ke depan: "
            f"naik {avg(ups)} ATR, turun {avg(dns)} ATR.</p>"
            + _table(["Skenario", "TP kena", "SL kena", "Tidak keduanya"], rows))


def _trades_section(total: dict) -> str:
    rows = []
    for t in total["trades"]:
        pm = ", ".join(f"{_e(p['action'])}" for p in t["pm"]) or DASH
        exit_txt = "terbuka (ditandai pasar)" if t["marked"] else _e(t["exit_reason"] or "?")
        rows.append(
            f"<tr><td class='l'>{_e(t['account'])}</td><td class='l'>{_e(t['side'])}</td>"
            f"<td class='l'>{_e(t['category'])}</td><td class='l'>{_ts(t['filled_ts'])}</td>"
            f"<td class='l'>{_ts(t['closed_ts'])}</td><td>{_px(t['fill_price'])}</td>"
            f"<td>{_px(t['sl_initial'])}</td><td>{_px(t['tp_initial'])}</td><td>{_px(t['exit_price'])}</td>"
            f"<td class='l'>{exit_txt}</td>" + _td(_num(t["r"], 2, True), _cls(t["r"]))
            + f"<td>{_num(t['mfe_r'])}</td><td>{_num(t['mae_r'])}</td><td class='l'>{pm}</td>"
            f"<td class='l'><pre>{_e(t['ai_reason'] or '')}</pre></td></tr>")
    return ("<h2>Daftar trade</h2>" + _table(
        ["Akun", "Sisi", "Kategori", "Masuk", "Keluar", "Harga masuk", "SL", "TP", "Harga keluar", "Alasan keluar",
         "R", "MFE", "MAE", "PM", "Alasan AI"], rows))


def _decisions_section(total: dict) -> str:
    dl = total["decision_list"]
    actions = sorted({d["action"] for d in dl})
    statuses = sorted({d["status"] for d in dl})
    opt = lambda xs: '<option value="">semua</option>' + "".join(
        f'<option value="{_e(x)}">{_e(x)}</option>' for x in xs)
    rows = []
    for d in dl:
        rows.append(
            f'<tr data-action="{_e(d["action"])}" data-status="{_e(d["status"])}">'
            f"<td class='l'>{_ts(d['ts'])}</td><td class='l'>{_e(d['role'])}</td><td class='l'>{_e(d['trigger'])}</td>"
            f"<td class='l'>{_e(d['action'])}</td><td class='l'>{_e(d['status'])}</td>"
            f"<td class='l'>{_e(d['guard_reason'] or '')}</td><td class='l'><pre>{_e(d['reason'])}</pre></td></tr>")
    return ("<h2>Daftar keputusan</h2><p>Aksi <select id='f-action' onchange='applyFilter()'>" + opt(actions)
            + "</select> Status <select id='f-status' onchange='applyFilter()'>" + opt(statuses) + "</select></p>"
            + _table(["Waktu", "Peran", "Pemicu", "Aksi", "Status", "Alasan guard", "Alasan"], rows, "dec"))


def render_run(meta: dict, per_window: dict[str, dict], total: dict) -> str:
    srows = [r for n, m in per_window.items() for r in _summary_rows(n, m)] + _summary_rows("TOTAL", total)
    ai = total["ai"]
    headline = (f"<div class='card'><b>Utama: rata-rata R per trade</b> — AI "
                f"<span class='{_cls(ai['avg_r'])}'>{_num(ai['avg_r'], 2, True)}</span> ({ai['trades']} trade), "
                f"T1 <span class='{_cls(total['t1']['avg_r'])}'>{_num(total['t1']['avg_r'], 2, True)}</span> "
                f"({total['t1']['trades']} trade)")
    if ai["trades"] < MIN_TRADES or total["t1"]["trades"] < MIN_TRADES:
        headline += (f"<div class='warn'>Peringatan: jumlah trade kurang dari {MIN_TRADES}; "
                     "hasil belum bermakna secara statistik.</div>")
    headline += "</div>"
    body = (_header(meta) + "<h2>Ringkasan AI vs T1</h2>" + headline + _table(SUMMARY_HEAD, srows)
            + "<h2>AI per jalur</h2>" + _table(["Jendela", "Jalur"] + SUMMARY_HEAD[2:],
                                              _stat_rows("TOTAL", list(total["ai_categories"].items())))
            + _decisions_summary(per_window, total) + _pm_section(per_window, total) + _audit_section(total) + _trades_section(total)
            + _decisions_section(total))
    return _page(f"Replay {meta.get('label', '')}", body, FILTER_JS)


def _entry_map(per: dict[str, dict]) -> dict[tuple, dict]:
    """(jendela, waktu asli, peran) -> keputusan Entry, plus trade AI yang terisi dalam sejam setelahnya."""
    out = {}
    for name, m in per.items():
        ai_trades = [t for t in m["trades"] if t["account"] == "AI"]
        for d in m["decision_list"]:
            if d["role"] == "MANAGE":
                continue
            fills = [t for t in ai_trades if d["ts"] <= t["filled_ts"] < d["ts"] + 3600]
            out[(name, d["ts"], d["role"])] = {**d, "trades": fills}
    return out


def _trade_outcome(trades: list[dict]) -> str:
    if not trades:
        return DASH
    return ", ".join(f"{_e(t['side'])} {_num(t['r'], 2, True)}R" + (" (ditandai pasar)" if t["marked"] else "")
                     for t in trades)


def _diff_rows(name: str, a: dict, b: dict) -> list[str]:
    rows = []
    for acc, label in (("ai", "AI"), ("t1", "T1")):
        for key, title, nd, pct in (("trades", "Trade", 0, False), ("win_rate", "Win rate", 0, True),
                                    ("avg_r", "Rata-rata R", 2, False), ("total_r", "Total R", 2, False),
                                    ("max_dd_r", "Max DD (R)", 2, False)):
            va, vb = a[acc][key], b[acc][key]
            fmt = _pct if pct else (lambda v, nd=nd: _num(v, nd))
            diff = None if va is None or vb is None else vb - va
            dtxt = DASH if diff is None else (f"{diff * 100:+.0f} poin" if pct else _num(diff, nd, True))
            cls = _cls(-diff if diff is not None and key == "max_dd_r" else diff)  # DD lebih kecil = lebih baik
            rows.append(f"<tr><td class='l'>{_e(name)}</td><td class='l'>{label}</td><td class='l'>{title}</td>"
                        f"<td>{fmt(va)}</td><td>{fmt(vb)}</td>" + _td(dtxt, cls) + "</tr>")
    return rows


def render_compare(meta_a, total_a, per_a, meta_b, total_b, per_b) -> str:
    la, lb = _e(meta_a.get("label", "A")), _e(meta_b.get("label", "B"))
    rows = []
    for name in per_a:
        if name in per_b:
            rows += _diff_rows(name, per_a[name], per_b[name])
    rows += _diff_rows("TOTAL", total_a, total_b)
    only = [n for n in list(per_a) + list(per_b) if (n in per_a) != (n in per_b)]
    note = (f"<p class='warn'>Jendela tidak ada di kedua percobaan (dilewati): {_e(', '.join(only))}</p>"
            if only else "")
    ea, eb = _entry_map(per_a), _entry_map(per_b)
    diffs = []
    for key in sorted(set(ea) & set(eb), key=lambda k: (k[0], k[1], k[2])):
        x, y = ea[key], eb[key]
        if x["action"] == y["action"]:
            continue
        diffs.append(
            f"<tr><td class='l'>{_e(key[0])}</td><td class='l'>{_ts(key[1])}</td><td class='l'>{_e(key[2])}</td>"
            f"<td class='l'>{_e(x['action'])}</td><td class='l'>{_trade_outcome(x['trades'])}</td>"
            f"<td class='l'>{_e(y['action'])}</td><td class='l'>{_trade_outcome(y['trades'])}</td></tr>")
    diff_tbl = (_table(["Jendela", "Waktu (asli)", "Peran", f"Aksi {la}", f"Hasil {la}", f"Aksi {lb}", f"Hasil {lb}"],
                       diffs) if diffs else f"<p class='muted'>Tidak ada jam dengan aksi Entry berbeda ({DASH}).</p>")
    warn = ""
    if min(total_a["ai"]["trades"], total_b["ai"]["trades"]) < MIN_TRADES:
        warn = f"<p class='warn'>Peringatan: jumlah trade AI kurang dari {MIN_TRADES}; selisih belum bermakna.</p>"
    body = (f"<h1>Perbandingan replay: {la} vs {lb}</h1>"
            f'<div class="muted">A: {la} · model {_e(meta_a.get("model", DASH))} · commit {_e(meta_a.get("commit", DASH))}'
            f' · B: {lb} · model {_e(meta_b.get("model", DASH))} · commit {_e(meta_b.get("commit", DASH))}</div>'
            f'<div class="card"><h3>Keterbatasan</h3><ul>{"".join(f"<li>{_e(x)}</li>" for x in LIMITS)}</ul></div>'
            f"{warn}{note}<h2>Selisih metrik (B - A)</h2>"
            + _table(["Jendela", "Akun", "Metrik", f"A: {la}", f"B: {lb}", "Selisih"], rows)
            + "<h2>Jam dengan aksi Entry berbeda</h2>" + diff_tbl)
    return _page(f"Bandingkan {meta_a.get('label', '')} vs {meta_b.get('label', '')}", body)
