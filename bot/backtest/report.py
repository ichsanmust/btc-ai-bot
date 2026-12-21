"""Laporan HTML backtest: satu hasil run atau perbandingan beberapa run (spec §7). Gaya dari laporan replay."""
from __future__ import annotations

import math
from datetime import datetime, timezone

from bot.backtest.metrics import passes, summarize
from bot.backtest.sim import SimTrade
from bot.performance import T1_EXPECTED
from bot.replay.report import _cls, _e, _page, _table, _td

COLORS = {"R1": "#1d9bf0", "R1-NY": "#f59e0b", "T1": "#00ba7c", "VBO": "#a855f7", "T1-LONG": "#14b8a6"}
COLS = [("n", "Trade", 0), ("win_rate", "Win %", 1), ("pf", "PF", 2), ("avg_r", "R/trade", 3),
        ("total_r", "Total R", 1), ("max_dd_r", "Max DD (R)", 1), ("avg_hold_h", "Pegang (jam)", 1),
        ("trades_per_week", "Trade/minggu", 2), ("cost_r", "Biaya R/trade", 3)]


def _fmt(v, nd) -> str:
    if isinstance(v, float) and math.isinf(v):
        return "∞"
    return f"{v:.{nd}f}" if isinstance(v, float) else str(v)


def _date(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def trades_from_rows(rows: list[dict]) -> list[SimTrade]:
    out = []
    for r in rows:
        t = SimTrade(r["strategy"], r["side"], float(r["fill_price"]), float(r["sl_initial"]), float(r["sl_initial"]),
                     None, 0.0, float(r["risk_usdt"]), 0.0, int(r["filled_ts"]), 0)
        t.closed_ts, t.r, t.fees, t.funding = int(r["closed_ts"]), float(r["r"]), float(r["fees"]), float(r["funding"])
        t.exit_reason, t.exit_price = r["exit_reason"], float(r["exit_price"])
        out.append(t)
    return out


def _summary_table(runs: list[dict]) -> str:
    rows = []
    for run in runs:
        for name, per in run["periods"].items():
            s = per["summary"]
            cells = "".join(_td(_fmt(s[k], nd), _cls(s[k]) if k in ("avg_r", "total_r") else "") for k, _, nd in COLS)
            rows.append(f"<tr><td class='l'><b>{_e(run['strategy'])}</b> {_e(name)} "
                        f"<span class='muted'>{_date(per['start'])} → {_date(per['end'])}</span></td>{cells}</tr>")
    return _table(["Strategi / periode"] + [c[1] for c in COLS], rows)


def _years_table(runs: list[dict]) -> str:
    years = sorted({int(y) for r in runs for p in r["periods"].values() for y in p["summary"]["by_year"]})
    rows = []
    for run in runs:
        merged: dict[int, float] = {}
        for p in run["periods"].values():
            for y, v in p["summary"]["by_year"].items():
                merged[int(y)] = merged.get(int(y), 0.0) + v
        rows.append(f"<tr><td class='l'>{_e(run['strategy'])}</td>"
                    + "".join(_td(_fmt(merged[y], 1) if y in merged else "—", _cls(merged.get(y))) for y in years)
                    + "</tr>")
    return _table(["Strategi"] + [str(y) for y in years], rows)


def _curve_svg(runs: list[dict], w: int = 900, h: int = 280) -> str:
    series = []
    for run in runs:
        pts, eq = [], 0.0
        for t in sorted(run["trades"], key=lambda t: t.closed_ts):
            eq += t.r
            pts.append((t.closed_ts, eq))
        series.append((run["strategy"], pts))
    allp = [p for _, pts in series for p in pts]
    if not allp:
        return "<p class='muted'>Tidak ada trade.</p>"
    x0, x1 = min(p[0] for p in allp), max(p[0] for p in allp)
    y0, y1 = min(0.0, *(p[1] for p in allp)), max(0.0, *(p[1] for p in allp))
    sx = lambda x: 40 + (x - x0) / max(x1 - x0, 1) * (w - 60)  # noqa: E731
    sy = lambda y: 10 + (y1 - y) / max(y1 - y0, 1e-9) * (h - 30)  # noqa: E731
    lines = [f'<line x1="40" x2="{w - 20}" y1="{sy(0):.1f}" y2="{sy(0):.1f}" stroke="#464c52" stroke-dasharray="4"/>',
             f'<text x="4" y="{sy(y1) + 4:.1f}" fill="#71767b" font-size="11">{y1:.0f}R</text>',
             f'<text x="4" y="{sy(y0):.1f}" fill="#71767b" font-size="11">{y0:.0f}R</text>']
    legend = []
    for i, (name, pts) in enumerate(series):
        c = COLORS.get(name, "#b8bec3")
        poly = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in pts)
        lines.append(f'<polyline fill="none" stroke="{c}" stroke-width="1.5" points="{poly}"/>')
        legend.append(f'<span class="tag" style="border-color:{c};color:{c}">{_e(name)}</span>')
    return (f"<div>{' '.join(legend)}</div><svg viewBox='0 0 {w} {h}' width='100%' role='img' "
            f"aria-label='Kurva R kumulatif'>{''.join(lines)}</svg>"
            f"<p class='muted'>{_date(x0)} → {_date(x1)}</p>")


def _hours_table(run: dict) -> str:
    counts = [0] * 24
    for t in run["trades"]:
        counts[((t.filled_ts + 7 * 3600) % 86400) // 3600] += 1
    hours = [h for h in range(24) if counts[h]]
    return _table(["Jam entry (WIB)"] + [f"{h:02d}" for h in hours],
                  ["<tr><td class='l'>Trade</td>" + "".join(_td(counts[h]) for h in hours) + "</tr>"])


def _rejections(runs: list[dict]) -> str:
    rows = []
    for run in runs:
        for name, per in run["periods"].items():
            rej = ", ".join(f"{k}: {v}" for k, v in sorted(per["rejections"].items())) or "—"
            rows.append(f"<tr><td class='l'>{_e(run['strategy'])} {_e(name)}</td>{_td(per['signals'])}"
                        f"<td class='l'>{_e(rej)}</td></tr>")
    return _table(["Strategi / periode", "Sinyal", "Ditolak (alasan: jumlah)"], rows)


def _verdicts(runs: list[dict]) -> str:
    t1 = next((r for r in runs if r["strategy"] == "T1" and "OOS" in r["periods"]), None)
    items = []
    for run in runs:
        if run["strategy"] == "T1" or not {"IS", "OOS"} <= set(run["periods"]):
            continue
        if t1 is None:
            items.append(f"<li>{_e(run['strategy'])}: butuh hasil T1 dengan periode OOS untuk dinilai.</li>")
            continue
        ok, why = passes(run["periods"]["IS"]["summary"], run["periods"]["OOS"]["summary"],
                         t1["periods"]["OOS"]["summary"])
        verdict = "<b class='up'>LOLOS</b>" if ok else "<b class='down'>TIDAK LOLOS</b>"
        items.append(f"<li>{_e(run['strategy'])}: {verdict}"
                     + ("" if ok else "<ul>" + "".join(f"<li>{_e(x)}</li>" for x in why) + "</ul>") + "</li>")
    if t1 is not None and {"IS", "OOS"} <= set(t1["periods"]):
        start = min(p["start"] for p in t1["periods"].values())
        end = max(p["end"] for p in t1["periods"].values())
        s = summarize(t1["trades"], start, end)
        items.append(f"<li>T1 seluruh periode: PF {_fmt(s['pf'], 2)} (acuan {T1_EXPECTED['pf']}), "
                     f"{s['trades_per_month']:.1f} trade/bulan (acuan {T1_EXPECTED['trades_per_month']}), "
                     f"win {s['win_rate']:.1f}% (acuan {T1_EXPECTED['win_rate']}%), R/trade {s['avg_r']:+.3f} "
                     f"(acuan +{T1_EXPECTED['avg_r']}). Acuan dari project lama, model biaya bisa berbeda.</li>")
    return "<ul>" + "".join(items) + "</ul>" if items else "<p class='muted'>Kriteria butuh periode IS dan OOS.</p>"


def render(runs: list[dict], title: str) -> str:
    body = [f"<h1>{_e(title)}</h1><p class='muted'>Backtest tanpa AI, data Binance BTCUSDT, fee + slippage + "
            "funding. Hasil dalam R (1R = 1% ekuitas saat entry).</p>",
            "<h2>Kriteria lolos (spec §6)</h2>", _verdicts(runs),
            "<h2>Ringkasan</h2>", _summary_table(runs),
            "<h2>R per tahun</h2>", _years_table(runs),
            "<h2>Kurva R kumulatif</h2><div class='card'>", _curve_svg(runs), "</div>"]
    for run in runs:
        if run["strategy"] == "R1-NY":
            body += ["<h2>Jam entry R1-NY</h2>", _hours_table(run)]
    body += ["<h2>Sinyal dan penolakan</h2>", _rejections(runs)]
    return _page(title, "".join(body))
