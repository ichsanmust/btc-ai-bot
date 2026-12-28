"""Data halaman Proses: apa yang sedang dikerjakan bot, posisi, pekerjaan berkala, dan aturan. Hanya membaca;
prompt, jawaban mentah AI, hash prompt, dan rahasia tidak ikut dikirim."""
from __future__ import annotations

import json
import math

from sqlalchemy.orm import Session

from bot import llm_connections, rules
from bot.ai.agents import NO_DATA_MODEL, TREND_FILTER_MODEL
from bot.daily_brake import load_day_state
from bot.engine import trigger_watcher as tw
from bot.engine.runner import FEED_STALE_S, JOBS
from bot.guard_text import format_number, guard_lines
from bot.models import AIDecision
from bot.process_log import stages_of
from bot.settings_store import BotSettings, load_settings
from bot.timeutil import fmt_wib, next_boundary
from bot.web.status import BRAKE_LABEL, build_status

MINOR_JOBS = {"oi", "equity", "counterfactual"}  # gagalnya cukup terlihat di Jadwal
UNKNOWN = "Belum ada sejak bot start"
TRIGGER_LABEL = {
    tw.HOUR_CLOSE: "cek per jam",
    tw.EMERGENCY_MOVE: "harga berbalik cepat",
    tw.EMERGENCY_VOLUME: "volume melonjak",
    tw.EMERGENCY_NEAR_SL: "dekat stop loss",
    tw.STOP_HUNT: "re-entry setelah stop loss",
}


def _finite(v) -> float | None:
    return v if v is not None and math.isfinite(v) else None


def _headline(state: str, title: str, detail: str, next_ts: int | None = None) -> dict:
    return {"state": state, "title": title, "detail": detail, "next_ts": next_ts}


def ai_ready(s: Session) -> bool:
    try:
        return llm_connections.readable(llm_connections.find(s))
    except llm_connections.NotReady:
        return False


def _trouble(s: Session, trade, settings: BotSettings, blocked: bool, done: dict) -> tuple[str, str] | None:
    """AI atau pekerjaan utama yang terakhir kali gagal. Hanya agen yang sedang bertugas yang dinilai, dari keputusan
    terakhirnya: jam yang dilewati filter tren atau posisi baru menghapus kegagalan lama."""
    managing = trade is not None and trade.status == "OPEN"
    if managing or settings.bot_enabled:
        if not ai_ready(s):
            return "Koneksi AI belum siap", "AI tidak bisa dipanggil. Periksa koneksi AI di Setting."
        name = "Position Manager" if managing else "Entry Agent"
        q = s.query(AIDecision).filter(AIDecision.agent == name, AIDecision.account == "AI")
        if managing:
            q = q.filter(AIDecision.trade_id == trade.id)
        last = q.order_by(AIDecision.ts.desc(), AIDecision.id.desc()).first()
        if last is not None and last.status == "FAILED" and (managing or not blocked):
            if last.model == NO_DATA_MODEL:
                return "Data pasar gagal diambil", (f"Cek {name} pada {_hm(last.ts)} WIB dilewati. "
                                                    "Dicoba lagi pada pengecekan berikutnya.")
            return "AI gagal menjawab", (f"{name} tidak mendapat jawaban yang bisa dipakai pada {_hm(last.ts)} WIB. "
                                         "Dicoba lagi pada pengecekan berikutnya.")
    failed = [j.label for j in JOBS if j.name not in MINOR_JOBS and done.get(j.name, {}).get("ok") is False]
    if failed:
        return "Pekerjaan gagal", f"{', '.join(failed)}. Dicoba lagi pada jadwal berikutnya."
    return None


def build_headline(status: dict, health: dict, trade, reentry_until: int | None = None,
                   trouble: tuple[str, str] | None = None) -> dict:
    """Satu keadaan terpenting, urut prioritas: problem, ai, off, blocked, position, order, wait."""
    age = health["last_tick_age_s"]
    if not health["loops_ok"]:
        return _headline("problem", "Ada masalah", "Jadwal bot berhenti. Cek log server, lalu restart bot.")
    if age is None or age > FEED_STALE_S:
        detail = "Belum ada harga sejak bot start." if age is None else f"Tidak ada harga baru selama {age} detik."
        return _headline("problem", "Data harga berhenti", detail)
    ai = status["ai_busy"]
    if ai is not None:
        label = TRIGGER_LABEL.get(ai["trigger"], ai["trigger"])
        return _headline("ai", "AI sedang berpikir", f"{ai['agent']} sedang menjawab. Pemicu: {label}.")
    next_ai = status["next_ai"]
    if trouble is not None:
        return _headline("problem", *trouble, next_ai["ts"])
    if not status["bot_enabled"]:
        if trade is not None and trade.status == "OPEN":
            return _headline("off", "Bot nonaktif", f"AI tidak membuat order baru. Posisi {trade.side} #{trade.id} "
                             "tetap dijaga.", next_ai["ts"])
        if trade is not None:
            return _headline("off", "Bot nonaktif", f"AI tidak membuat order baru, tetapi order limit {trade.side} "
                             f"#{trade.id} di {format_number(trade.entry_price)} masih bisa terisi.", trade.expires_ts)
        return _headline("off", "Bot nonaktif", "AI tidak membuat order baru.")
    if next_ai["blocked"]:
        # hanya cooldown yang dilewati re-entry; batas harian menahan keduanya
        waiting = reentry_until if BRAKE_LABEL["sl_cooldown"] in next_ai["blocked"] else None
        again = f". Re-entry masih bisa terjadi sampai {_hm(waiting)} WIB" if waiting else ""
        return _headline("blocked", "Entry ditahan", f"{next_ai['blocked']}{again}", next_ai["ts"])
    if trade is not None and trade.status == "OPEN":
        return _headline("position", f"Menjaga posisi {trade.side} #{trade.id}",
                         "Position Manager mengecek lagi pada jam berikutnya, atau lebih cepat bila darurat.",
                         next_ai["ts"])
    if trade is not None:
        until = "" if trade.expires_ts is None else f" Batal bila belum terisi sampai {_hm(trade.expires_ts)} WIB."
        return _headline("order", f"Menunggu order {trade.side} #{trade.id} terisi",
                         f"Order limit di {format_number(trade.entry_price)}.{until}", trade.expires_ts)
    return _headline("wait", "Menunggu", "Entry Agent mencari setup pada pengecekan berikutnya.", next_ai["ts"])


def _hm(ts: int) -> str:
    return fmt_wib(ts)[11:16]


def _triggers(runner, trade, price: float | None, now: int) -> list[dict]:
    """Harga yang akan memanggil Position Manager di luar jadwal, memakai konstanta trigger_watcher."""
    out = []
    long = trade.side == "LONG"
    dist = (trade.fill_price - trade.sl_current) * (1 if long else -1)
    if dist > 0:
        near = trade.sl_current + tw.NEAR_SL_FRACTION * dist * (1 if long else -1)
        out.append({"name": "Dekat stop loss", "price": round(near, 1),
                    "text": f"Harga tinggal {_num(tw.NEAR_SL_FRACTION * 100)}% jarak ke SL."})
    market = getattr(runner, "market", None)
    atr = _finite(market.atr1h()) if market is not None else None
    ticks = [p for ts, p in list(getattr(runner.ai, "_ticks", ())) if ts >= now - tw.ADVERSE_WINDOW_S]
    move = None
    if atr is not None and atr > 0 and price is not None and ticks:
        step = tw.ADVERSE_MOVE_ATR * atr
        move = round(max(ticks) - step if long else min(ticks) + step, 1)
    size = f"{_num(tw.ADVERSE_MOVE_ATR)}\u00d7 ATR 1 jam"
    out.append({"name": "Harga berbalik cepat", "price": move,
                "text": f"Berbalik lebih dari {size} dari titik terbaik {tw.ADVERSE_WINDOW_S // 60} menit terakhir."})
    out.append({"name": "Volume melonjak", "price": None,
                "text": f"Volume 5 menit lebih dari {_num(tw.VOLUME_MULT)}\u00d7 rata-rata "
                        f"{tw.VOLUME_LOOKBACK} candle sebelumnya dan harganya melawan posisi."})
    return out


def _position(runner, trade, now: int) -> dict | None:
    if trade is None or trade.status != "OPEN":
        return None
    price = _finite(runner.price)
    r = None if price is None else _finite(runner.ai_broker.unrealized_r(trade, price))
    r = None if r is None else round(r, 2)
    return {"side": trade.side, "id": trade.id, "r": r, "entry": trade.fill_price, "sl": trade.sl_current,
            "tp": None if trade.trail_active else trade.tp, "price": price,
            "triggers": _triggers(runner, trade, price, now)}


def _stage_list(stages: dict) -> list[dict]:
    return [{"id": sid, "name": name} | stages[sid] for sid, name in stages_of("AI")]


def _stages_from_decision(d: AIDecision) -> dict:
    """Hanya tahap yang dibuktikan baris keputusan; sisanya tidak diketahui."""
    stages = {sid: {"state": "skip", "text": UNKNOWN, "ts": None} for sid, _ in stages_of("AI")}

    def put(sid: str, state: str, text: str) -> None:
        stages[sid] = {"state": state, "text": text, "ts": d.ts}

    manage = d.role == "MANAGE"
    if d.model == NO_DATA_MODEL:
        put("data", "stop", "Data pasar gagal diambil")
        return stages
    put("data", "pass", "Lengkap")
    if not manage:
        put("brake", "pass", "Lolos")
        if d.model == TREND_FILTER_MODEL:
            put("trend", "stop", "Tren 4 jam dan 1 hari tidak searah")
            return stages
        put("trend", "pass", "Searah")
    sid = "manage" if manage else "entry"
    if d.status == "FAILED":
        put(sid, "stop", "AI gagal menjawab")
        return stages
    put(sid, "stop" if d.action == "NO_TRADE" else "pass", d.action)
    if d.status == "ACCEPTED":
        put("guard", "pass", "Aksi dijalankan" if manage else "Order dibuka")
    elif d.status == "REJECTED":
        try:
            detail = json.loads(d.guard_detail) if d.guard_detail else None
        except ValueError:
            detail = None
        detail = detail if isinstance(detail, dict) else None
        put("guard", "stop", guard_lines(d.guard_reason or "", detail)[0])
    return stages


def _run(s: Session, live: dict | None) -> dict | None:
    if live is not None:
        return live | {"from_db": False, "stages": _stage_list(live["stages"])}
    d = s.query(AIDecision).filter(AIDecision.account == "AI").order_by(AIDecision.ts.desc(), AIDecision.id.desc()).first()
    if d is None:
        return None
    return {"kind": "manage" if d.role == "MANAGE" else "entry", "trigger": d.trigger, "started_ts": d.ts,
            "ended_ts": d.ts, "from_db": True, "stages": _stage_list(_stages_from_decision(d))}


def _jobs(done: dict, now: int) -> list[dict]:
    idle = {"last_ts": None, "ok": None}
    return [{"name": j.name, "label": j.label, "info": j.info, "every": j.every,
             "next_ts": next_boundary(now, j.every, j.delay)} | done.get(j.name, idle) for j in JOBS]


def _live_values(s: Session, runner, settings: BotSettings, now: int) -> dict[str, str]:
    """Posisi sekarang terhadap batas, untuk aturan yang punya hitungan berjalan."""
    day = load_day_state(s, "AI", now)
    loss = -day.realized_pnl_usdt / day.start_equity * 100 if day.start_equity else 0.0
    cooldown = 0 if day.last_sl_ts is None else day.last_sl_ts + settings.sl_cooldown_minutes * 60 - now
    until = _reentry_until(runner, settings, now)
    return {
        "max_entries_per_day": f"{day.entries} dari {settings.max_entries_per_day}",
        "max_losing_streak": f"{day.losing_streak} dari {settings.max_losing_streak}",
        "max_daily_loss_pct": f"rugi {_num(max(0.0, round(loss, 1)))}% dari {_num(settings.max_daily_loss_pct)}%",
        "sl_cooldown_minutes": f"sisa {math.ceil(cooldown / 60)} menit" if cooldown > 0 else "tidak aktif",
        "reentry_window_minutes": (f"menunggu sampai {_hm(until)} WIB" if until else "tidak aktif"),
    }


def _reentry_until(runner, settings: BotSettings, now: int) -> int | None:
    """Batas waktu re-entry yang masih menunggu, atau None."""
    pr = getattr(runner.ai, "pending_reentry", None)
    if not pr or pr.get("used") or not settings.bot_enabled:
        return None
    until = pr["ts"] + settings.reentry_window_minutes * 60
    return until if now < until else None


def _num(v: float) -> str:
    return f"{v:g}".replace(".", ",")


def _rules(ctx: rules.RuleCtx, live: dict, updates: list[dict]) -> list[dict]:
    changed: dict[str, dict] = {}
    for entry in updates:  # terbaru dulu
        changed.setdefault(entry["id"], entry)
    return [{"id": r.id, "group": r.group, "name": r.name, "info": r.info, "source": r.source, "setting": r.setting,
             "value": None if r.source == "ai" else r.value(ctx), "live": live.get(r.id),
             "changed": changed.get(r.id)} for r in rules.RULES]


def _updates(s: Session) -> list[dict]:
    return [e | {"old": None, "new": None} if e["source"] == "ai" else e
            for e in rules.stored_log(s)]


def build_process(s: Session, runner, now: int) -> dict:
    status = build_status(s, runner, now)
    settings = load_settings(s)
    trade = runner.ai_broker.active_trade()
    snap = runner.trace.snapshot()
    updates = _updates(s)
    return {
        "now": now,
        "server_started_ts": runner.started_at,
        "headline": build_headline(status, runner.health(), trade, _reentry_until(runner, settings, now),
                                   _trouble(s, trade, settings, bool(status["next_ai"]["blocked"]), snap["jobs"])),
        "run": _run(s, snap["runs"].get("AI")),
        "position": _position(runner, trade, now),
        "jobs": _jobs(snap["jobs"], now),
        "events": snap["events"],
        "rules": _rules(rules.RuleCtx(settings, runner.env), _live_values(s, runner, settings, now), updates),
        "updates": updates,
    }
