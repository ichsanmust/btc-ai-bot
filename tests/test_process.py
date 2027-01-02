import json
import math
from types import SimpleNamespace

import pytest

from bot import rules
from bot.broker import FeeConfig, PaperBroker
from bot.config import Env
from bot.engine.runner import JOBS
from bot.engine.scenario import Scenario
from bot.engine.trigger_watcher import ADVERSE_WINDOW_S, PriceWindow
from bot.models import AIDecision, Trade
from bot.process_log import ProcessLog, stages_of
from bot.settings_store import save_settings, set_state
from bot.timeutil import next_boundary
from bot.web import process
from bot.web.process import build_process
from tests.test_ai_runner import PRICE, T0
from tests.test_planner import LONG
from tests.test_runner import order
from tests.test_status import fake_runner, with_planner
from tests.test_web import SECRETS, login, rig, sf  # noqa: F401  (fixtures)

H = 3600
NOT_YET = "Belum ada sejak bot start"


@pytest.fixture(autouse=True)
def ai_connected(monkeypatch):
    monkeypatch.setattr(process, "ai_ready", lambda s: True)


def trade(status="OPEN", side="LONG", entry=100_000.0, sl=99_000.0, **kw):
    d = dict(id=7, status=status, side=side, entry_price=entry, fill_price=entry if status == "OPEN" else None,
             sl_current=sl, tp=102_000.0, trail_active=False, expires_ts=T0 + 4 * H, base_price=None, added_ts=None)
    return SimpleNamespace(**(d | kw))


def make(now=T0, *, health=None, atr=500.0, ticks=(), trace=None, **kw):
    r = fake_runner(**({"last_tick": now} | kw))
    broker = SimpleNamespace(active_trade=r.ai_broker.active_trade, unrealized_r=lambda t, price: 0.5)
    r.ai_broker = broker
    r.env = Env(_env_file=None, **SECRETS)
    r.trace = trace or ProcessLog()
    r.started_at = now - 100
    r.market = SimpleNamespace(atr1h=lambda: atr)
    r.ai._window = PriceWindow(ADVERSE_WINDOW_S)
    for ts, p in sorted(ticks):
        r.ai._window.add(ts, p)
    ok = {"status": "ok", "db": True, "feed_connected": True, "last_tick_age_s": 1, "loops_ok": True}
    r.health = lambda: ok | (health or {})
    return r


def build(session_factory, runner, now=T0):
    with session_factory() as s:
        data = build_process(s, runner, now)
    json.dumps(data, allow_nan=False)
    return data


def add_trade(s, **kw):
    d = dict(account="AI", period_id=1, category="FIRST", side="LONG", order_type="MARKET", status="CLOSED",
             entry_price=PRICE, fill_price=PRICE, sl_initial=99_000.0, sl_current=99_000.0, tp_initial=101_000.0,
             tp=101_000.0, qty=0.01, qty_open=0.0, leverage=5, liq_price=80_000.0, risk_usdt=10.0,
             max_hold_hours=24, created_ts=T0 - 600, closed_ts=T0 - 300, exit_reason="SL", exit_price=99_000.0,
             realized_pnl_usdt=-10.0, r_multiple=-1.0)
    s.add(Trade(**(d | kw)))


def add_decision(s, ts=T0 - 60, agent="Entry Agent", action="NO_TRADE", status="NO_ACTION", **kw):
    d = dict(role="MANAGE" if agent == "Position Manager" else "ENTRY", trigger="HOUR_CLOSE", model="m",
             prompt="PROMPT-RAHASIA", raw_response="RAW-RAHASIA", parsed=None)
    s.add(AIDecision(ts=ts, agent=agent, action=action, status=status, **(d | kw)))


def states(run):
    return {st["id"]: (st["state"], st["text"]) for st in run["stages"]}


# ---- headline ---------------------------------------------------------------------------------
def test_headline_wait(session_factory):
    data = build(session_factory, make())
    h = data["headline"]
    assert h["state"] == "wait" and h["next_ts"] == next_boundary(T0, H, 5)
    assert data["now"] == T0 and data["server_started_ts"] == T0 - 100
    assert data["position"] is None


def test_headline_problem_when_price_stops(session_factory):
    data = build(session_factory, make(health={"last_tick_age_s": 90}))
    assert data["headline"]["state"] == "problem" and "90" in data["headline"]["detail"]
    data = build(session_factory, make(health={"last_tick_age_s": None}, price=None))
    assert data["headline"]["state"] == "problem"


def test_headline_problem_beats_position(session_factory):
    data = build(session_factory, make(health={"loops_ok": False}, ai_trade=trade()))
    assert data["headline"]["state"] == "problem" and data["position"] is not None


def test_headline_ai(session_factory):
    current = {"agent": "Entry Agent", "trigger": "HOUR_CLOSE", "model": "m", "started_ts": T0, "trade_id": None}
    h = build(session_factory, make(current=current))["headline"]
    assert h["state"] == "ai" and "Entry Agent" in h["detail"] and "cek per jam" in h["detail"]


def test_headline_problem_when_ai_fails(session_factory):
    with session_factory() as s:
        add_decision(s, action="FAILED", status="FAILED")
        s.commit()
    h = build(session_factory, make())["headline"]
    assert h["state"] == "problem" and "Entry Agent" in h["detail"]
    # yang bertugas sekarang Position Manager
    assert build(session_factory, make(ai_trade=trade()))["headline"]["state"] == "position"
    with session_factory() as s:  # jam berikutnya dilewati filter tren: kegagalan lama tidak lagi berlaku
        add_decision(s, ts=T0 - 30, model="trend-filter")
        s.commit()
    assert build(session_factory, make())["headline"]["state"] == "wait"


def test_manager_failure_counts_only_for_its_own_position(session_factory):
    with session_factory() as s:
        add_decision(s, agent="Position Manager", action="FAILED", status="FAILED", trade_id=6)
        s.commit()
    assert build(session_factory, make(ai_trade=trade()))["headline"]["state"] == "position"
    with session_factory() as s:
        add_decision(s, ts=T0 - 30, agent="Position Manager", action="FAILED", status="FAILED", trade_id=7)
        s.commit()
    assert "Position Manager" in build(session_factory, make(ai_trade=trade()))["headline"]["detail"]


def test_headline_problem_without_ai_connection(session_factory, monkeypatch):
    monkeypatch.undo()
    assert build(session_factory, make())["headline"]["title"] == "Koneksi AI belum siap"
    with session_factory() as s:
        save_settings(s, {"bot_enabled": False})
    assert build(session_factory, make())["headline"]["state"] == "off"


def test_headline_problem_when_job_fails_until_it_succeeds(session_factory):
    trace = ProcessLog()
    trace.job(JOBS[0].name, T0 - 60, False)
    h = build(session_factory, make(trace=trace))["headline"]
    assert h["title"] == "Pekerjaan gagal" and JOBS[0].label in h["detail"]
    trace.job(JOBS[0].name, T0 - 30, True)
    trace.job("equity", T0 - 30, False)  # pekerjaan kecil cukup di Jadwal
    assert build(session_factory, make(trace=trace))["headline"]["state"] == "wait"


@pytest.mark.parametrize("bad", ["abc", {"a": 1}, [1, {"ts": 1}]])
def test_damaged_rules_log_is_ignored(session_factory, bad):
    with session_factory() as s:
        set_state(s, "rules_log", bad)
    assert build(session_factory, make())["updates"] == []


def test_headline_off(session_factory):
    with session_factory() as s:
        save_settings(s, {"bot_enabled": False})
    assert build(session_factory, make())["headline"]["state"] == "off"
    h = build(session_factory, make(ai_trade=trade()))["headline"]
    assert h["state"] == "off" and "dijaga" in h["detail"]
    h = build(session_factory, make(ai_trade=trade(status="PENDING", expires_ts=T0 + 900)))["headline"]
    assert h["state"] == "off" and "masih bisa terisi" in h["detail"] and "dijaga" not in h["detail"]
    assert h["next_ts"] == T0 + 900


def test_headline_blocked(session_factory):
    with session_factory() as s:
        save_settings(s, {"max_entries_per_day": 1})
        add_trade(s, exit_reason="TP", realized_pnl_usdt=10.0, r_multiple=1.0)
        s.commit()
    h = build(session_factory, make())["headline"]
    assert h["state"] == "blocked" and "entry harian" in h["detail"]
    h = build(session_factory, make(pending=REENTRY))["headline"]  # batas harian juga menahan re-entry
    assert "Re-entry" not in h["detail"]


REENTRY = {"trade_id": 3, "side": "LONG", "sl_price": 99_300.0, "ts": T0 - 600, "used": False}


def test_cooldown_headline_mentions_waiting_reentry(session_factory):
    with session_factory() as s:
        add_trade(s, exit_reason="SL", realized_pnl_usdt=-10.0, r_multiple=-1.0)
        s.commit()
    h = build(session_factory, make(pending=REENTRY))["headline"]
    assert h["state"] == "blocked" and "Re-entry masih bisa terjadi" in h["detail"]


def test_from_db_survives_damaged_guard_detail(session_factory):
    for raw in ("bukan json", "[1]", None):
        with session_factory() as s:
            add_decision(s, action="LONG", status="REJECTED", guard_reason="rr_too_low", guard_detail=raw)
            s.commit()
        assert states(build(session_factory, make())["run"])["guard"][0] == "stop"


def test_headline_position(session_factory):
    data = build(session_factory, make(ai_trade=trade()))
    h = data["headline"]
    assert h["state"] == "position" and "#7" in h["title"] and h["next_ts"] == next_boundary(T0, H, 5)


def test_headline_order_and_pending_order_has_no_position(session_factory):
    data = build(session_factory, make(ai_trade=trade(status="PENDING"), price=None, atr=math.nan))
    h = data["headline"]
    assert h["state"] == "order" and h["next_ts"] == T0 + 4 * H
    assert data["position"] is None


# ---- position and triggers --------------------------------------------------------------------
def near_sl_price(data):
    return next(t["price"] for t in data["position"]["triggers"] if t["name"] == "Dekat stop loss")


def test_position_long_triggers(session_factory):
    ticks = [(T0 - 2000, 105_000.0), (T0 - 100, 101_000.0), (T0 - 10, 100_200.0)]
    data = build(session_factory, make(ai_trade=trade(), ticks=ticks, price=100_200.0))
    p = data["position"]
    assert (p["side"], p["id"], p["r"], p["entry"], p["sl"], p["tp"], p["price"]) == (
        "LONG", 7, 0.5, 100_000.0, 99_000.0, 102_000.0, 100_200.0)
    assert near_sl_price(data) == 99_200.0
    prices = {t["name"]: t["price"] for t in p["triggers"]}
    assert prices["Harga berbalik cepat"] == 100_500.0  # 101.000 (15 menit terakhir) - 1x ATR
    assert prices["Volume melonjak"] is None


def test_position_short_triggers(session_factory):
    t = trade(side="SHORT", sl=101_000.0, trail_active=True)
    data = build(session_factory, make(ai_trade=t, ticks=[(T0 - 10, 99_500.0)]))
    assert near_sl_price(data) == 100_800.0 and data["position"]["tp"] is None
    prices = {t["name"]: t["price"] for t in data["position"]["triggers"]}
    assert prices["Harga berbalik cepat"] == 100_000.0


def test_position_without_price_or_atr(session_factory):
    data = build(session_factory, make(ai_trade=trade(sl=100_500.0), price=None, atr=math.nan))
    p = data["position"]
    assert p["r"] is None and p["price"] is None
    names = [t["name"] for t in p["triggers"]]
    assert "Dekat stop loss" not in names  # SL sudah di sisi untung
    assert all(t["price"] is None for t in p["triggers"])


# ---- run --------------------------------------------------------------------------------------
def test_no_decision_no_run(session_factory):
    assert build(session_factory, make())["run"] is None


def test_live_run_from_memory(session_factory):
    log = ProcessLog()
    log.begin("entry", "HOUR_CLOSE", T0 - 5)
    log.stage("brake", "pass", "Lolos", T0 - 5)
    log.job("oi", T0 - 30, True)
    log.event("ai", "Entry Agent dipanggil", T0 - 4)
    data = build(session_factory, make(trace=log))
    run = data["run"]
    assert run["from_db"] is False and run["kind"] == "entry" and run["started_ts"] == T0 - 5
    assert [st["id"] for st in run["stages"]] == [i for i, _ in stages_of("AI")]
    assert run["stages"][0] == {"id": "brake", "name": "Daily Brake", "state": "pass", "text": "Lolos",
                                "ts": T0 - 5}
    assert data["events"] == [{"kind": "ai", "text": "Entry Agent dipanggil", "ts": T0 - 4, "account": None}]
    oi = next(j for j in data["jobs"] if j["name"] == "oi")
    assert oi["every"] == 300 and oi["last_ts"] == T0 - 30 and oi["ok"] is True and "step" not in oi
    assert oi["next_ts"] > T0 and oi["label"] and oi["info"]
    other = next(j for j in data["jobs"] if j["name"] == "1h")
    assert other["last_ts"] is None and other["ok"] is None


def test_from_db_trend_filter_row(session_factory):
    with session_factory() as s:
        add_decision(s, model="trend-filter")
        s.commit()
    run = build(session_factory, make())["run"]
    assert run["from_db"] is True and run["kind"] == "entry" and run["trigger"] == "HOUR_CLOSE"
    got = states(run)
    assert got["brake"][0] == "pass" and got["data"][0] == "pass" and got["trend"][0] == "stop"
    assert got["entry"] == got["guard"] == got["manage"] == ("skip", NOT_YET)


def test_from_db_entry_accepted_rejected_and_failed(session_factory):
    with session_factory() as s:
        add_decision(s, ts=T0 - 300, action="LONG", status="ACCEPTED")
        s.commit()
    got = states(build(session_factory, make())["run"])
    assert got["entry"] == ("pass", "LONG") and got["guard"] == ("pass", "Order dibuka")
    with session_factory() as s:
        add_decision(s, ts=T0 - 200, action="SHORT", status="REJECTED", guard_reason="rr_too_low")
        s.commit()
    got = states(build(session_factory, make())["run"])
    assert got["guard"][0] == "stop" and "R:R" in got["guard"][1]
    with session_factory() as s:
        add_decision(s, ts=T0 - 100, action="FAILED", status="FAILED")
        s.commit()
    got = states(build(session_factory, make())["run"])
    assert got["entry"] == ("stop", "AI gagal menjawab") and got["guard"] == ("skip", NOT_YET)


def test_from_db_position_manager_row(session_factory):
    with session_factory() as s:
        add_decision(s, agent="Position Manager", action="HOLD", trade_id=1)
        s.commit()
    run = build(session_factory, make())["run"]
    got = states(run)
    assert run["kind"] == "manage" and got["manage"] == ("pass", "HOLD") and got["data"][0] == "pass"
    assert got["brake"] == got["guard"] == ("skip", NOT_YET)


# ---- rules ------------------------------------------------------------------------------------
def by_id(data):
    return {r["id"]: r for r in data["rules"]}


def test_rules_and_live_values(session_factory):
    with session_factory() as s:
        add_trade(s)
        s.commit()
    got = by_id(build(session_factory, make()))
    assert list(got) == [r.id for r in rules.RULES]
    assert got["max_losing_streak"]["live"] == "1 dari 3"
    assert got["max_entries_per_day"]["live"] == "1 dari 5"
    assert got["max_daily_loss_pct"]["live"] == "rugi 1% dari 5%"
    assert got["sl_cooldown_minutes"]["live"] == "sisa 115 menit"
    assert got["reentry_window_minutes"]["live"] == "tidak aktif"
    assert {i for i, r in got.items() if r["live"] is not None} == {
        "max_entries_per_day", "max_losing_streak", "max_daily_loss_pct", "sl_cooldown_minutes",
        "reentry_window_minutes"}
    assert got["entry_prompt"]["value"] is None and got["manage_prompt"]["value"] is None
    assert got["ai_model"]["value"] == "belum diatur"
    assert set(got["min_rr"]) == {"id", "group", "name", "info", "source", "setting", "value", "live", "changed"}
    assert got["min_rr"]["changed"] is None


def test_reentry_live_while_waiting(session_factory):
    pending = {"trade_id": 3, "side": "LONG", "sl_price": 99_300.0, "ts": T0 - 600, "used": False}
    got = by_id(build(session_factory, make(pending=pending)))
    assert got["reentry_window_minutes"]["live"].startswith("menunggu sampai ")


def test_changed_and_updates_hide_prompt_hashes(session_factory):
    log = [{"ts": T0 - 10, "id": "entry_prompt", "name": "Instruksi Entry Agent", "source": "ai", "kind": "changed",
            "old": "abcd1234", "new": "ef567890"},
           {"ts": T0 - 20, "id": "min_rr", "name": "Min R:R", "source": "setting", "kind": "changed",
            "old": "1,2", "new": "1,5"},
           {"ts": T0 - 30, "id": "min_rr", "name": "Min R:R", "source": "setting", "kind": "changed",
            "old": "1", "new": "1,2"}]
    with session_factory() as s:
        set_state(s, rules.LOG_KEY, log)
    data = build(session_factory, make())
    assert [u["id"] for u in data["updates"]] == ["entry_prompt", "min_rr", "min_rr"]
    assert data["updates"][0]["old"] is None and data["updates"][0]["new"] is None
    assert by_id(data)["min_rr"]["changed"]["new"] == "1,5"
    assert by_id(data)["entry_prompt"]["changed"]["new"] is None
    assert "abcd1234" not in json.dumps(data) and "ef567890" not in json.dumps(data)


# ---- API --------------------------------------------------------------------------------------
def test_api_requires_login_and_hides_secrets(rig, sf):  # noqa: F811
    assert rig.client.get("/api/process").status_code == 401
    login(rig.client)
    r = rig.client.get("/api/process")  # harga None, tanpa keputusan, loop belum jalan
    assert r.status_code == 200
    body = r.json()
    assert body["run"] is None and body["headline"]["state"] == "problem"
    with sf() as s:
        add_decision(s)
        s.commit()
    text = rig.client.get("/api/process").text
    for secret in (*SECRETS.values(), "PROMPT-RAHASIA", "RAW-RAHASIA", "mexc.com"):
        assert secret not in text
    assert rig.client.get("/process").status_code == 200


# ---- AI Perencana (akun AIP) ------------------------------------------------------------------
def make_aip(sf, on=True, *, fresh=False, scenarios=(), **kw):
    r = make(**kw)
    planner, broker = with_planner(sf, r, on=on)
    planner._fresh, planner.scenarios = fresh, list(scenarios)
    return r, planner, broker


def aip(sf, runner, now=T0):
    with sf() as s:
        data = build_process(s, runner, now, "AIP")
    json.dumps(data, allow_nan=False)
    return data


def scenario(**kw):
    return Scenario(**(LONG | {"ts": T0 - 60, "renewed_ts": T0 - 60} | kw))


def plan_row(s, ts=T0 - 60, action="REPLACE", status="ACCEPTED", **kw):
    add_decision(s, ts=ts, agent="AI Perencana", action=action, status=status, account="AIP", role="PLAN", **kw)


def test_planner_headline_off_and_waiting(session_factory):
    r, planner, _ = make_aip(session_factory, on=False)
    h = aip(session_factory, r)["headline"]
    assert (h["state"], h["title"], h["next_ts"]) == ("off", "AI Perencana belum dinyalakan", None)
    with session_factory() as s:
        save_settings(s, {"planner_enabled": True, "bot_enabled": False})
    assert aip(session_factory, r)["headline"]["title"] == "Bot nonaktif"
    with session_factory() as s:
        save_settings(s, {"bot_enabled": True})
    data = aip(session_factory, r)
    h = data["headline"]
    assert data["account"] == "AIP" and h["state"] == "wait" and h["next_ts"] == next_boundary(T0, H, 8)
    assert "rencana" in h["title"]
    planner._fresh = True
    assert aip(session_factory, r)["headline"]["next_ts"] == next_boundary(T0, 900, 8)
    planner._fresh, planner.scenarios = False, [scenario(), scenario()]
    h = aip(session_factory, r)["headline"]
    assert (h["state"], h["title"]) == ("wait", "Memantau 2 skenario") and "zona" in h["detail"]
    planner.scenarios[0].state = "ARMED"
    assert "konfirmasi" in aip(session_factory, r)["headline"]["detail"]
    assert aip(session_factory, r)["planner"]["scenarios"][0]["state"] == "ARMED"


def test_planner_headline_position_blocked_and_busy(session_factory):
    r, planner, broker = make_aip(session_factory)
    t = broker.open(order(), "PLAN", 24, T0 - 600, price=PRICE)
    h = aip(session_factory, r)["headline"]
    assert h["state"] == "position" and f"#{t.id}" in h["title"] and "15 menit" in h["detail"]
    assert h["next_ts"] == next_boundary(T0, 900, 8)
    with session_factory() as s:
        save_settings(s, {"planner_enabled": False})
    h = aip(session_factory, r)["headline"]
    assert h["state"] == "off" and "tetap dijaga" in h["detail"] and h["next_ts"] == next_boundary(T0, 900, 8)
    planner.current = {"agent": "Position Manager", "trigger": "M15_CLOSE", "model": "m", "started_ts": T0,
                       "trade_id": t.id}
    h = aip(session_factory, r)["headline"]
    assert h["state"] == "ai" and "cek tiap 15 menit" in h["detail"]


def test_planner_headline_blocked_by_the_day_limit_only(session_factory):
    r, *_ = make_aip(session_factory)
    with session_factory() as s:
        add_trade(s, account="AIP", category="PLAN", created_ts=T0 - 9 * 86400, closed_ts=T0 - 9 * 86400,
                  r_multiple=-15.0)
        s.commit()
    assert aip(session_factory, r)["headline"]["state"] == "wait"  # total rugi tidak lagi menahan entry
    with session_factory() as s:
        for _ in range(4):
            add_trade(s, account="AIP", category="PLAN", exit_reason="TP", r_multiple=1.0, realized_pnl_usdt=10.0)
        s.commit()
    h = aip(session_factory, r)["headline"]
    assert h["state"] == "blocked" and "entry harian" in h["detail"]
    assert build(session_factory, r)["headline"]["state"] == "wait"  # akun AI tidak ikut tertahan


def test_trouble_is_per_account(session_factory):
    r, *_ = make_aip(session_factory)
    with session_factory() as s:
        plan_row(s, action="FAILED", status="FAILED")
        s.commit()
    data = aip(session_factory, r)
    assert data["trouble"] == {"AI": False, "AIP": True, "SPK": False} and "AI Perencana" in data["headline"]["detail"]
    data = build(session_factory, r)
    assert data["account"] == "AI" and data["trouble"] == {"AI": False, "AIP": True, "SPK": False}
    assert data["headline"]["state"] == "wait"


@pytest.mark.parametrize("job, want", [("15m", (False, True)), ("1h", (True, False)), ("5m", (True, False)),
                                       ("funding", (True, True))])
def test_failed_job_belongs_to_its_account(session_factory, job, want):
    trace = ProcessLog()
    trace.job(job, T0 - 30, False)
    r, *_ = make_aip(session_factory, trace=trace)
    assert aip(session_factory, r)["trouble"] == {"AI": want[0], "AIP": want[1], "SPK": False}


def test_switched_off_planner_has_no_trouble_of_its_own(session_factory):
    trace = ProcessLog()
    trace.job("15m", T0 - 30, False)
    r, *_ = make_aip(session_factory, on=False, trace=trace)
    with session_factory() as s:
        plan_row(s, action="FAILED", status="FAILED")
        s.commit()
    assert aip(session_factory, r)["trouble"]["AIP"] is False
    r.health = lambda: {"loops_ok": False, "last_tick_age_s": 1}
    assert aip(session_factory, r)["trouble"] == {"AI": True, "AIP": True, "SPK": True}


def test_planner_position_triggers_use_the_first_entry(session_factory):
    r, planner, broker = make_aip(session_factory, price=100_700.0)
    t = broker.open(order(), "PLAN", 24, T0 - 600, price=PRICE)
    broker.add(t.id, 100_600.0, 99_900.0, 2, 50_400.0, T0 - 300)
    planner._window.add(T0 - 10, 101_000.0)
    p = aip(session_factory, r)["position"]
    assert p["entry"] > t.fill_price == p["base_price"] and p["added_ts"] == T0 - 300
    assert [x["name"] for x in p["triggers"]] == ["Dekat stop loss", "Harga berbalik cepat"]
    assert p["triggers"][0]["price"] == round(99_900.0 + 0.2 * (t.fill_price - 99_900.0), 1)
    assert p["triggers"][1]["price"] == 100_500.0
    assert p["r"] == round(broker.unrealized_r(broker.active_trade(), 100_700.0), 2)


def test_planner_run_live_and_from_db(session_factory):
    log = ProcessLog()
    log.begin("entry", "HOUR_CLOSE", T0 - 9)
    r, *_ = make_aip(session_factory, trace=log)
    assert aip(session_factory, r)["run"] is None
    with session_factory() as s:
        plan_row(s, ts=T0 - 300)
        s.commit()
    run = aip(session_factory, r)["run"]
    got = states(run)
    assert [st["id"] for st in run["stages"]] == [i for i, _ in stages_of("AIP")]
    assert run["kind"] == "plan" and run["from_db"] is True
    assert got["plan"] == ("pass", "REPLACE") and got["guard"][0] == "pass" and got["brake"][0] == "pass"
    assert got["confirm"] == got["manage"] == ("skip", NOT_YET)
    with session_factory() as s:
        plan_row(s, ts=T0 - 200, action="NONE", status="NO_ACTION")
        s.commit()
    got = states(aip(session_factory, r)["run"])
    assert got["plan"] == ("stop", "NONE") and got["guard"] == ("skip", NOT_YET)
    with session_factory() as s:
        plan_row(s, ts=T0 - 150, status="REJECTED", guard_reason="zone_invalid")
        s.commit()
    assert states(aip(session_factory, r)["run"])["guard"][0] == "stop"
    with session_factory() as s:
        add_decision(s, ts=T0 - 100, agent="Position Manager", action="ADD", status="ACCEPTED", account="AIP",
                     trade_id=1)
        s.commit()
    run = aip(session_factory, r)["run"]
    assert run["kind"] == "manage" and states(run)["manage"] == ("pass", "ADD")
    log.begin("confirm", "M15_CLOSE", T0 - 5, "AIP")
    run = aip(session_factory, r)["run"]
    assert run["kind"] == "confirm" and run["from_db"] is False
    assert [st["id"] for st in run["stages"]] == [i for i, _ in stages_of("AIP")]


def test_planner_live_rule_values(session_factory):
    assert by_id(build(session_factory, make()))["planner_max_entries"]["live"] is None
    r, *_ = make_aip(session_factory)
    with session_factory() as s:
        add_trade(s, account="AIP", category="PLAN", exit_reason="TP", r_multiple=1.2, realized_pnl_usdt=12.0)
        s.commit()
    for data in (build(session_factory, r), aip(session_factory, r)):
        got = by_id(data)
        assert got["planner_max_entries"]["live"] == "1 dari 4"
        assert got["planner_max_losing_streak"]["live"] == "0 dari 3"
        assert got["spike_max_entries"]["live"] is None  # Lonjakan tidak ada di runner ini
    assert by_id(build(session_factory, r))["max_entries_per_day"]["live"] == "0 dari 5"
    own = {i for i, rule in by_id(aip(session_factory, r)).items() if rule["live"] is not None}
    assert own == {"max_daily_loss_pct", "planner_max_entries", "planner_max_losing_streak"}


def test_api_process_account(rig, sf):  # noqa: F811
    login(rig.client)
    body = rig.client.get("/api/process", params={"account": "AIP"}).json()
    assert body["account"] == "AIP" and set(body["trouble"]) == {"AI", "AIP", "SPK"} and "scenarios" in body["planner"]
    assert rig.client.get("/api/process").json()["account"] == "AI"
    assert rig.client.get("/api/process", params={"account": "auto"}).json()["account"] == "AI"
    assert rig.client.get("/api/process", params={"account": "T1"}).status_code == 422


def test_one_response_carries_the_runs_of_every_account(sf):  # noqa: F811
    """Halaman Proses cukup satu permintaan: dulu tiga, dan tetap "Memuat" sampai ketiganya selesai."""
    r, *_ = make_aip(sf)
    with sf() as s:
        add_decision(s, account="AI")
        add_decision(s, account="AIP", agent="AI Perencana", role="PLAN", action="REPLACE", status="ACCEPTED")
        s.commit()
        for account in ("AI", "AIP", "SPK"):
            data = build_process(s, r, T0, account)
            others = {o["account"]: o for o in data["others"]}
            assert set(others) == {"AI", "AIP", "SPK"} - {account}
            for name, other in others.items():
                alone = build_process(s, r, T0, name)
                assert other == {"account": name, "run": alone["run"], "headline": {"state": alone["headline"]["state"]}}


def test_process_picks_the_account_in_a_position(sf):  # noqa: F811
    r, *_ = make_aip(sf)
    with sf() as s:
        assert build_process(s, r, T0, "auto")["account"] == "AI"
        r.planner_broker.active_trade = lambda: trade(status="PENDING", category="PLAN")
        assert build_process(s, r, T0, "auto")["account"] == "AI"  # order menunggu belum posisi
        r.planner_broker.active_trade = lambda: trade(category="PLAN", realized_pnl_usdt=0.0, qty_open=0.01, fees_usdt=0.0, funding_usdt=0.0, risk_usdt=10.0)
        assert build_process(s, r, T0, "auto")["account"] == "AIP"


def test_process_reads_each_fact_once(sf):  # noqa: F811
    """Dulu 66 query per permintaan: setting dibaca 11 kali, hitungan hari AIP 4 kali."""
    from collections import Counter

    from sqlalchemy import event
    (r, _), seen = make_spk(sf), Counter()
    with sf() as s:
        listen = (s.get_bind(), "before_cursor_execute", lambda c, cur, sql, params, *a: seen.update([(sql, str(params))]))
        event.listen(*listen)
        try:
            build_process(s, r, T0, "AIP")
        finally:
            event.remove(*listen)
    assert [k for k, n in seen.items() if n > 1] == []
    assert sum(seen.values()) <= 36


# ---- akun Lonjakan -----------------------------------------------------------------------------
def make_spk(sf, on=True, **kw):
    r = make(**kw)
    with_planner(sf, r, on=True)
    r.follow_broker = PaperBroker("SPK", sf, FeeConfig(0.02, 0.0, 0.02))
    r.follow = SimpleNamespace(account="SPK")
    with sf() as s:
        save_settings(s, {"spike_enabled": on})
    return r, r.follow_broker


def spk(sf, runner, now=T0):
    with sf() as s:
        data = build_process(s, runner, now, "SPK")
    json.dumps(data, allow_nan=False)
    return data


def test_lonjakan_headline_off_waiting_blocked_and_position(session_factory):
    r, broker = make_spk(session_factory, on=False)
    h = spk(session_factory, r)["headline"]
    assert (h["state"], h["title"], h["next_ts"]) == ("off", "Akun Lonjakan belum dinyalakan", None)
    with session_factory() as s:
        save_settings(s, {"spike_enabled": True, "bot_enabled": False})
    assert spk(session_factory, r)["headline"]["title"] == "Bot nonaktif"
    with session_factory() as s:
        save_settings(s, {"bot_enabled": True})
    data = spk(session_factory, r)
    assert data["headline"]["state"] == "wait" and data["headline"]["next_ts"] == next_boundary(T0, 900, 8)
    assert data["run"] is None and data["position"] is None
    t = broker.open(order(), "SPIKE", 72, T0 - 600, price=PRICE, trail=True)
    data = spk(session_factory, r)
    assert data["headline"]["state"] == "position" and f"#{t.id}" in data["headline"]["title"]
    p = data["position"]
    assert p["follows"] is True and p["triggers"] == [] and p["tp"] is None and p["id"] == t.id
    with session_factory() as s:
        save_settings(s, {"spike_enabled": False})
    h = spk(session_factory, r)["headline"]
    assert h["state"] == "off" and "tetap dijaga" in h["detail"] and h["next_ts"] is not None


def test_lonjakan_day_limit_and_live_values_are_its_own(session_factory):
    r, _ = make_spk(session_factory)
    with session_factory() as s:
        for _ in range(3):
            add_trade(s, account="SPK", category="SPIKE", r_multiple=-1.0, realized_pnl_usdt=-10.0)
        s.commit()
    data = spk(session_factory, r)
    assert data["headline"]["state"] == "blocked" and aip(session_factory, r)["headline"]["state"] == "wait"
    got = by_id(data)
    assert got["spike_max_losing_streak"]["live"] == "3 dari 3" and got["planner_max_losing_streak"]["live"] == "0 dari 3"
    assert got["max_daily_loss_pct"]["live"] == "rugi 2,9% dari 5%"


@pytest.mark.parametrize("job, want", [("15m", True), ("5m", True), ("1h", False)])
def test_a_failed_job_of_lonjakan(session_factory, job, want):
    trace = ProcessLog()
    trace.job(job, T0 - 30, False)
    r, _ = make_spk(session_factory, trace=trace)
    assert spk(session_factory, r)["trouble"]["SPK"] is want


@pytest.mark.parametrize("failed, want", [({"SPK"}, (False, True)), ({"AIP"}, (True, False)),
                                          ({"AIP", "SPK"}, (True, True)), (set(), (True, True))])
def test_a_failed_15m_check_is_shown_on_the_account_that_failed(session_factory, failed, want):
    trace = ProcessLog()
    trace.job("15m", T0 - 30, False)
    r, _ = make_spk(session_factory, trace=trace)
    with session_factory() as s:
        save_settings(s, {"planner_enabled": True})
    r.failed_15m = failed
    got = spk(session_factory, r)["trouble"]
    assert (got["AIP"], got["SPK"]) == want
