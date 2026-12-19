"""Telegram texts for the Cycle page signals (spec 2026-12-19-cycle-sinyal §Alert). Info only."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from bot.cycle.detect import DCL_MIN_DAYS

WIB = timezone(timedelta(hours=7))
NOTE = "Info, bukan saran investasi. Bot tidak membuka posisi dari sinyal ini."


def _d(ts: int) -> str:
    return datetime.fromtimestamp(ts, WIB).strftime("%d %b %Y")


def _px(v: float) -> str:
    return f"{v:,.0f}"


def _new_text(s: dict) -> str:
    dist = abs(s["entry"] - s["sl"]) / s["entry"] * 100
    if s["side"] == "long":
        head = "Cycle: sinyal LONG swing (DCL terkonfirmasi)"
        out = f"Keluar: close hari ke-40 siklus ({_d(s['dcl_ts'] + DCL_MIN_DAYS * 86400)}) atau stop"
    else:
        head = "Cycle: sinyal SHORT swing (DCL jebol di fase bear)"
        out = "Keluar: saat DCL berikutnya terkonfirmasi atau stop"
    return "\n".join([head, f"Entry: {_px(s['entry'])} (close {_d(s['entry_ts'])})",
                      f"Stop: {_px(s['sl'])} ({dist:.1f}% dari entry)", out, NOTE])


def _exit_text(s: dict) -> str:
    pct = (s["exit"] / s["entry"] - 1) * 100 * (1 if s["side"] == "long" else -1)
    return "\n".join([f"Cycle: {s['side'].upper()} {_d(s['entry_ts'])} selesai ({s['reason']})",
                      f"Entry {_px(s['entry'])} → keluar {_px(s['exit'])} ({_d(s['exit_ts'])})",
                      f"Hasil: {s['r']:+.2f}R ({pct:+.1f}%)", NOTE])


def _zone_text(z: dict) -> str:
    if z["kind"] == "jendela WCL":
        why = f"jendela WCL berikutnya {_d(z['start'])} – {_d(z['end'])}"
    else:
        why = "hari ke-40 siklus DCL tanpa DCL baru"
    return "\n".join([f"Cycle: masuk zona waspada ({why}) sejak {_d(z['start'])}",
                      "Data lama: peluang turun lebih besar di zona ini. Tidak ada sinyal long baru sampai DCL berikutnya terkonfirmasi.",
                      NOTE])


def alert_events(state: dict) -> list[tuple[str, str, int]]:
    """(key, text, when it happened) for every alertable event; the caller keeps the keys already sent."""
    out: list[tuple[str, str, int]] = []
    for s in state.get("signals") or []:
        out.append((f"{s['side']}:{s['entry_ts']}", _new_text(s), s["entry_ts"]))
        if not s["open"]:
            out.append((f"exit:{s['side']}:{s['entry_ts']}", _exit_text(s), s["exit_ts"]))
    for z in state.get("zones") or []:
        out.append((f"zone:{z['kind']}:{z['start']}", _zone_text(z), z["start"]))
    return out
