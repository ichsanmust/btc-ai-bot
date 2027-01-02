"""Data halaman Proses: apa yang sedang dikerjakan bot, posisi, pekerjaan berkala, dan aturan. Hanya membaca;
prompt, jawaban mentah AI, hash prompt, dan rahasia tidak ikut dikirim."""
from __future__ import annotations

import json
import math
from dataclasses import replace

from sqlalchemy.orm import Session

from bot import llm_connections, rules
from bot.ai.agents import NO_DATA_MODEL, TREND_FILTER_MODEL
from bot.broker import entry_ref
from bot.daily_brake import load_day_state
from bot.engine import follow
from bot.engine import planner as plan
from bot.engine import trigger_watcher as tw
from bot.engine.runner import FEED_STALE_S, JOBS
from bot.guard_text import format_number, guard_lines
from bot.models import FOLLOW_CATEGORIES, AIDecision
from bot.process_log import stages_of
from bot.settings_store import BotSettings, load_settings, read_once
from bot.timeutil import fmt_wib, next_boundary
from bot.web.status import (BRAKE_LABEL, NO_AI_TEXT, build_status, last_decision, planner_blocked, planner_day, planner_info,
                            planner_next_ts, spike_blocked, spike_day, spike_info, spike_trade)

MINOR_JOBS = {"oi", "equity", "counterfactual", "report"}  # gagalnya cukup terlihat di Jadwal
OTHER_JOBS = {"AI": {"15m"}, "AIP": {"1h", "5m"}, "SPK": {"1h"}}  # pekerjaan milik akun lain
UNKNOWN = "Belum ada sejak bot start"
TRIGGER_LABEL = {
    tw.HOUR_CLOSE: "cek per jam",
    tw.EMERGENCY_MOVE: "harga berbalik cepat",
    tw.EMERGENCY_VOLUME: "volume melonjak",
    tw.EMERGENCY_NEAR_SL: "dekat stop loss",
    tw.STOP_HUNT: "re-entry setelah stop loss",
    plan.M15_CLOSE: "cek tiap 15 menit",
    plan.PLAN_MOVE: "harga bergerak jauh dari rencana",
    plan.PLAN_START: "rencana pertama",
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


def _trouble(s: Session, trade, settings: BotSettings, blocked: bool, done: dict,
             account: str = "AI") -> tuple[str, str] | None:
    """AI atau pekerjaan utama yang terakhir kali gagal. Hanya agen yang sedang bertugas yang dinilai, dari keputusan
    terakhirnya: jam yang dilewati filter tren atau posisi baru menghapus kegagalan lama."""
    managing = trade is not None and trade.status == "OPEN"
    active = managing or settings.bot_enabled
    if active:
        if not ai_ready(s):
            return "Koneksi AI belum siap", "AI tidak bisa dipanggil. Periksa koneksi AI di Setting."
        name = "Position Manager" if managing else plan.NAME if account == "AIP" else "Entry Agent"
        last = last_decision(s, name, account, trade.id if managing else None)
        if last is not None and last["status"] == "FAILED" and (managing or not blocked):
            if last["no_data"]:
                return "Data pasar gagal diambil", (f"Cek {name} pada {_hm(last['ts'])} WIB dilewati. "
                                                    "Dicoba lagi pada pengecekan berikutnya.")
            return "AI gagal menjawab", (f"{name} tidak mendapat jawaban yang bisa dipakai pada {_hm(last['ts'])} WIB. "
                                         "Dicoba lagi pada pengecekan berikutnya.")
    skip = MINOR_JOBS | OTHER_JOBS[account]
    if account == "AIP" and not active:
        skip = skip | {"15m"}
    return _failed_jobs(done, skip)


def _own_jobs(runner, done: dict, account: str) -> dict:
    """Cek 15 menit memuat dua akun: kegagalan akun satunya bukan masalah akun ini."""
    failed = getattr(runner, "failed_15m", None)
    return {k: v for k, v in done.items() if k != "15m"} if failed and account not in failed else done


def _failed_jobs(done: dict, skip: set[str]) -> tuple[str, str] | None:
    failed = [j.label for j in JOBS if j.name not in skip and done.get(j.name, {}).get("ok") is False]
    return ("Pekerjaan gagal", f"{', '.join(failed)}. Dicoba lagi pada jadwal berikutnya.") if failed else None


def _health_headline(health: dict) -> dict | None:
    """Masalah umum, sama untuk semua akun."""
    age = health["last_tick_age_s"]
    if not health["loops_ok"]:
        return _headline("problem", "Ada masalah", "Jadwal bot berhenti. Cek log server, lalu restart bot.")
    if age is not None and health.get("feed_late"):
        return _headline("problem", "Harga telat", f"Harga yang diproses berumur {age} detik. SL dan TP tetap diperiksa "
                         "berurutan, keputusan baru menunggu harga terkini.")
    if age is None or age > FEED_STALE_S:
        detail = "Belum ada harga sejak bot start." if age is None else f"Tidak ada harga baru selama {age} detik."
        return _headline("problem", "Data harga berhenti", detail)
    return None


def _thinking(ai: dict) -> dict:
    label = TRIGGER_LABEL.get(ai["trigger"], ai["trigger"])
    return _headline("ai", "AI sedang berpikir", f"{ai['agent']} sedang menjawab. Pemicu: {label}.")


def build_headline(status: dict, health: dict, trade, reentry_until: int | None = None,
                   trouble: tuple[str, str] | None = None) -> dict:
    """Satu keadaan terpenting, urut prioritas: problem, ai, off, blocked, position, order, wait."""
    problem = _health_headline(health)
    if problem is not None:
        return problem
    if status["ai_busy"] is not None:
        return _thinking(status["ai_busy"])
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


def _planner_headline(s: Session, planner, info: dict, health: dict, trade, trouble: tuple[str, str] | None,
                      now: int) -> dict:
    """Seperti build_headline, untuk akun AIP."""
    problem = _health_headline(health)
    if problem is not None:
        return problem
    if planner is not None and planner.current is not None:
        return _thinking(planner.current)
    on = info["enabled"]
    next_ts = planner_next_ts(planner, trade, now) if planner is not None and (on or trade is not None) else None
    if trouble is not None:
        return _headline("problem", *trouble, next_ts)
    held = None if trade is None else f"posisi {trade.side} #{trade.id}"
    if not on:
        title = ("AI Perencana belum dinyalakan" if not info["switched_on"]
                 else "AI Perencana tidak tersedia" if planner is None else "Bot nonaktif")
        detail = ("AI Perencana tidak membuka posisi baru." if held is None
                  else f"Tidak ada entry baru. Posisi {trade.side} #{trade.id} tetap dijaga.")
        return _headline("off", title, detail, next_ts)
    if held is not None:
        return _headline("position", f"Menjaga {held}",
                         f"Mengikuti {follow.FOLLOW_TEXT[trade.category]}. SL digeser tiap 5 menit, tanpa AI."
                         if trade.category in FOLLOW_CATEGORIES else
                         "Position Manager mengecek tiap 15 menit, atau lebih cepat bila darurat.", next_ts)
    blocked = planner_blocked(s, planner, now)
    if blocked is not None:
        return _headline("blocked", "Entry ditahan", blocked, next_ts)
    scenarios = info["scenarios"]
    if scenarios:
        detail = ("Harga sudah masuk zona, menunggu konfirmasi candle 15 menit."
                  if any(x["state"] == "ARMED" for x in scenarios) else "Menunggu harga masuk zona entry.")
        return _headline("wait", f"Memantau {len(scenarios)} skenario", detail, next_ts)
    when = "pada batas 15 menit berikutnya" if planner._fresh else "pada pergantian jam"
    return _headline("wait", "Menunggu rencana berikutnya", f"AI Perencana menulis rencana {when}.", next_ts)


def _spike_headline(s: Session, runner, info: dict, health: dict, trade, done: dict, now: int) -> dict:
    """Seperti build_headline, untuk akun Lonjakan: tanpa AI, jadi masalahnya hanya data dan jadwal."""
    problem = _health_headline(health)
    if problem is not None:
        return problem
    on, missing = info["enabled"], getattr(runner, "follow", None) is None
    next_ts = next_boundary(now, 900, 8) if on or trade is not None else None
    trouble = _failed_jobs(done, MINOR_JOBS | OTHER_JOBS["SPK"]) if on or trade is not None else None
    if trouble is not None:
        return _headline("problem", *trouble, next_ts)
    if not on:
        title = ("Akun Lonjakan belum dinyalakan" if not info["switched_on"]
                 else "Akun Lonjakan tidak tersedia" if missing else "Bot nonaktif")
        return _headline("off", title, "Lonjakan tidak diikuti." if trade is None
                         else f"Tidak ada entry baru. Posisi {trade.side} #{trade.id} tetap dijaga.", next_ts)
    if trade is not None:
        return _headline("position", f"Menjaga posisi {trade.side} #{trade.id}",
                         f"Mengikuti {follow.FOLLOW_TEXT[trade.category]}. SL digeser tiap 5 menit, tanpa AI.", next_ts)
    blocked = spike_blocked(s, now)
    if blocked is not None:
        return _headline("blocked", "Entry ditahan", blocked, next_ts)
    return _headline("wait", "Menunggu lonjakan",
                     "Candle 15 menit berikutnya diperiksa untuk lonjakan dan tembus volume kuat.", next_ts)


def _hm(ts: int) -> str:
    return fmt_wib(ts)[11:16]


def _triggers(engine, market, trade, price: float | None, now: int, volume: bool = True) -> list[dict]:
    """Harga yang akan memanggil Position Manager di luar jadwal, memakai konstanta trigger_watcher."""
    out = []
    if getattr(trade, "category", None) in FOLLOW_CATEGORIES:  # AI tidak mengelola trade ini
        return out
    long = trade.side == "LONG"
    dist = (entry_ref(trade) - trade.sl_current) * (1 if long else -1)
    if dist > 0:
        near = trade.sl_current + tw.NEAR_SL_FRACTION * dist * (1 if long else -1)
        out.append({"name": "Dekat stop loss", "price": round(near, 1),
                    "text": f"Harga tinggal {_num(tw.NEAR_SL_FRACTION * 100)}% jarak ke SL."})
    atr = _finite(market.atr1h()) if market is not None else None
    window = getattr(engine, "_window", None)
    ticks = [] if window is None else [p for _, p in window.extremes(now - tw.ADVERSE_WINDOW_S)]
    move = None
    if atr is not None and atr > 0 and price is not None and ticks:
        step = tw.ADVERSE_MOVE_ATR * atr
        move = round(max(ticks) - step if long else min(ticks) + step, 1)
    size = f"{_num(tw.ADVERSE_MOVE_ATR)}\u00d7 ATR 1 jam"
    out.append({"name": "Harga berbalik cepat", "price": move,
                "text": f"Berbalik lebih dari {size} dari titik terbaik {tw.ADVERSE_WINDOW_S // 60} menit terakhir."})
    if volume:
        out.append({"name": "Volume melonjak", "price": None,
                    "text": f"Volume 5 menit lebih dari {_num(tw.VOLUME_MULT)}\u00d7 rata-rata "
                            f"{tw.VOLUME_LOOKBACK} candle sebelumnya dan harganya melawan posisi."})
    return out


def _position(runner, trade, now: int, account: str = "AI") -> dict | None:
    if trade is None or trade.status != "OPEN":
        return None
    planned = account == "AIP"
    engine, broker = {"AI": lambda: (runner.ai, runner.ai_broker), "AIP": lambda: (runner.planner, runner.planner_broker),
                      "SPK": lambda: (runner.follow, runner.follow_broker)}[account]()
    price = _finite(runner.price)
    r = None if price is None else _finite(broker.unrealized_r(trade, price))
    r = None if r is None else round(r, 2)
    follows = getattr(trade, "category", None) in FOLLOW_CATEGORIES  # keluar hanya lewat trailing stop, tanpa panggilan darurat
    out = {"side": trade.side, "follows": follows, "id": trade.id, "r": r, "entry": trade.fill_price, "sl": trade.sl_current,
           "tp": None if trade.trail_active else trade.tp, "price": price,
           "triggers": _triggers(engine, getattr(runner, "market", None), trade, price, now, volume=account == "AI")}
    if planned:  # entry = harga rata-rata, base_price = harga masuk pertama
        out |= {"base_price": trade.base_price, "added_ts": trade.added_ts}
    return out


def _stage_list(stages: dict, account: str) -> list[dict]:
    return [{"id": sid, "name": name} | stages[sid] for sid, name in stages_of(account)]


def _stages_from_decision(d: AIDecision) -> dict:
    """Hanya tahap yang dibuktikan baris keputusan; sisanya tidak diketahui."""
    stages = {sid: {"state": "skip", "text": UNKNOWN, "ts": None} for sid, _ in stages_of(d.account)}

    def put(sid: str, state: str, text: str) -> None:
        stages[sid] = {"state": state, "text": text, "ts": d.ts}

    manage, planned = d.role == "MANAGE", d.role == "PLAN"
    if d.model == NO_DATA_MODEL:
        put("data", "stop", "Data pasar gagal diambil")
        return stages
    put("data", "pass", "Lengkap")
    if not manage:
        put("brake", "pass", "Lolos")
    if not manage and not planned:
        if d.model == TREND_FILTER_MODEL:
            put("trend", "stop", "Tren 4 jam dan 1 hari tidak searah")
            return stages
        put("trend", "pass", "Searah")
    sid = "manage" if manage else "plan" if planned else "entry"
    if d.status == "FAILED":
        put(sid, "stop", "AI gagal menjawab")
        return stages
    put(sid, "stop" if d.action in ("NO_TRADE", "NONE") else "pass", d.action)
    if d.status == "ACCEPTED":
        put("guard", "pass", "Aksi dijalankan" if manage else "Skenario dipantau" if planned else "Order dibuka")
    elif d.status == "REJECTED":
        try:
            detail = json.loads(d.guard_detail) if d.guard_detail else None
        except ValueError:
            detail = None
        detail = detail if isinstance(detail, dict) else None
        put("guard", "stop", guard_lines(d.guard_reason or "", detail)[0])
    return stages


def _run(s: Session, live: dict | None, account: str = "AI") -> dict | None:
    if live is not None:
        return live | {"from_db": False, "stages": _stage_list(live["stages"], account)}
    d = (s.query(AIDecision).options(*NO_AI_TEXT).filter(AIDecision.account == account)
         .order_by(AIDecision.ts.desc(), AIDecision.id.desc()).first())
    if d is None:
        return None
    return {"kind": {"MANAGE": "manage", "PLAN": "plan"}.get(d.role, "entry"), "trigger": d.trigger,
            "started_ts": d.ts, "ended_ts": d.ts, "from_db": True,
            "stages": _stage_list(_stages_from_decision(d), account)}


def _jobs(done: dict, now: int) -> list[dict]:
    idle = {"last_ts": None, "ok": None}
    return [{"name": j.name, "label": j.label, "info": j.info, "every": j.every,
             "next_ts": next_boundary(now, j.every, j.delay)} | done.get(j.name, idle) for j in JOBS]


def _live_values(s: Session, runner, settings: BotSettings, now: int) -> dict[str, str]:
    """Posisi sekarang terhadap batas, untuk aturan yang punya hitungan berjalan."""
    day = load_day_state(s, "AI", now)
    cooldown = 0 if day.last_sl_ts is None else day.last_sl_ts + settings.sl_cooldown_minutes * 60 - now
    until = _reentry_until(runner, settings, now)
    return {
        "max_entries_per_day": f"{day.entries} dari {settings.max_entries_per_day}",
        "max_losing_streak": f"{day.losing_streak} dari {settings.max_losing_streak}",
        "max_daily_loss_pct": _daily_loss(day, settings),
        "sl_cooldown_minutes": f"sisa {math.ceil(cooldown / 60)} menit" if cooldown > 0 else "tidak aktif",
        "reentry_window_minutes": (f"menunggu sampai {_hm(until)} WIB" if until else "tidak aktif"),
    }


def _own_values(s: Session, runner, now: int) -> dict[str, str]:
    """Hitungan berjalan akun AIP dan SPK, ditampilkan di semua akun."""
    planner = getattr(runner, "planner", None)
    days = ([("planner", planner_day(s, planner, now))] if planner is not None else []) + (
        [("spike", spike_day(s, now))] if getattr(runner, "follow", None) is not None else [])
    return {k: v for name, (settings, day) in days for k, v in (
        (f"{name}_max_entries", f"{day.entries} dari {settings.max_entries_per_day}"),
        (f"{name}_max_losing_streak", f"{day.losing_streak} dari {settings.max_losing_streak}"))}


def _daily_loss(day, settings: BotSettings) -> str:
    loss = -day.realized_pnl_usdt / day.start_equity * 100 if day.start_equity else 0.0
    return f"rugi {_num(max(0.0, round(loss, 1)))}% dari {_num(settings.max_daily_loss_pct)}%"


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


def build_process(s: Session, runner, now: int, account: str = "AI") -> dict:
    """`account` "auto": akun yang berposisi (AI Perencana, lalu Lonjakan), selain itu AI; sama dengan Dashboard."""
    with read_once(s):
        return _build_process(s, runner, now, account)


def _build_process(s: Session, runner, now: int, account: str) -> dict:
    status = build_status(s, runner, now)
    settings = load_settings(s)
    planner = getattr(runner, "planner", None)
    info = planner_info(s, planner, now)
    snap = runner.trace.snapshot()
    health = runner.health()
    updates = _updates(s)

    trade = runner.ai_broker.active_trade()
    ai_head = build_headline(status, health, trade, _reentry_until(runner, settings, now),
                             _trouble(s, trade, settings, bool(status["next_ai"]["blocked"]), snap["jobs"]))
    plan_trade = None if planner is None else runner.planner_broker.active_trade()
    plan_settings, _ = planner_day(s, planner, now)
    plan_blocked = plan_trade is None and planner_blocked(s, planner, now) is not None
    if planner is None:  # tanpa mesinnya tidak ada tugas yang bisa gagal
        plan_settings = replace(plan_settings, bot_enabled=False)
    plan_trouble = _trouble(s, plan_trade, plan_settings, plan_blocked, _own_jobs(runner, snap["jobs"], "AIP"), "AIP")
    plan_head = _planner_headline(s, planner, info, health, plan_trade, plan_trouble, now)
    spk_trade = spike_trade(runner)
    spk_head = _spike_headline(s, runner, spike_info(s, runner), health, spk_trade, _own_jobs(runner, snap["jobs"], "SPK"), now)
    heads = {"AI": ai_head, "AIP": plan_head, "SPK": spk_head}
    if account == "auto":
        account = next((k for k, t in (("AIP", plan_trade), ("SPK", spk_trade)) if t is not None and t.status == "OPEN"), "AI")
    runs = {k: None if k == "SPK" else _run(s, snap["runs"].get(k), k) for k in heads}  # Lonjakan tanpa tahap AI

    live = _live_values(s, runner, settings, now)
    if account == "AIP":
        live = {"max_daily_loss_pct": _daily_loss(planner_day(s, planner, now)[1], settings)}
        trade = plan_trade
    elif account == "SPK":
        live = {"max_daily_loss_pct": _daily_loss(spike_day(s, now)[1], settings)}
        trade = spk_trade
    live |= _own_values(s, runner, now)
    return {
        "now": now,
        "server_started_ts": runner.started_at,
        "account": account,
        "headline": heads[account],
        "trouble": {k: h["state"] == "problem" for k, h in heads.items()},
        "planner": info,
        "run": runs[account],
        # linimasa dan ruang kontrol memakai semua akun, jadi halaman tidak perlu meminta tiap akun
        "others": [{"account": k, "run": run, "headline": {"state": heads[k]["state"]}}
                   for k, run in runs.items() if k != account],
        "position": _position(runner, trade, now, account),
        "jobs": _jobs(snap["jobs"], now),
        "events": snap["events"],
        "rules": _rules(rules.RuleCtx(settings, runner.env), live, updates),
        "updates": updates,
    }
