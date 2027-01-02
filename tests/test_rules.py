import asyncio
import json

import pytest

from bot import broker, env_settings, risk_guard, rules, trailing
from bot.ai import agents
from bot.config import Env
from bot.engine import breakout, follow, pair, planner, scenario, spike, t1_baseline, trigger_watcher
from bot.engine.runner import JOBS
from bot.market import context, flow
from bot.guard_text import GUARD_REASON_ID, RETIRED_REASONS
from bot.rules import GROUPS, NOT_RULES, RULES, RuleCtx, diff, snapshot, sync_rules
from bot.settings_store import _RANGES, BotSettings, get_state, save_settings, set_state
from tests.conftest import NOW
from tests.test_runner import make_runner
from tests.test_web import ORIGIN, SECRETS, login, rig, sf  # noqa: F401 (fixtures)

MODULES = (agents, risk_guard, trigger_watcher, trailing, breakout, spike, broker, t1_baseline, context, flow, scenario,
           planner, follow, pair)


def test_every_numeric_constant_is_registered():
    covered = {c for r in RULES for c in r.covers} | NOT_RULES
    for m in MODULES:
        short = m.__name__.rsplit(".", 1)[-1]
        for k, v in vars(m).items():
            if k.isupper() and (k == "T1_PARAMS" or (isinstance(v, (int, float)) and not isinstance(v, bool))):
                assert f"{short}.{k}" in covered, f"daftarkan {short}.{k} di bot/rules.py"


def test_every_guard_reason_has_one_rule():
    reasons = [x for r in RULES for x in r.reasons]
    assert sorted(reasons) == sorted(GUARD_REASON_ID.keys() - RETIRED_REASONS)


def test_every_setting_is_registered():
    keys = {r.setting for r in RULES if r.setting}
    assert set(_RANGES) | {"bot_enabled", "llm_model"} | set(env_settings.RANGES) <= keys


def test_rules_are_well_formed():
    ids = [r.id for r in RULES]
    assert len(ids) == len(set(ids))
    assert {r.group for r in RULES} == set(GROUPS)
    for r in RULES:
        assert r.source in ("setting", "code", "ai")
        assert (r.source == "setting") == bool(r.setting), r.id
        if r.source != "setting":
            assert r.info, r.id
        for text in (r.name, r.info or "", r.value(RuleCtx(BotSettings(), Env(_env_file=None)))):
            assert not any(ch in text for ch in "\u00b7\u2192\u2190\u2014"), (r.id, text)


def test_every_job_has_label_and_info():
    assert all(j.label and j.info for j in JOBS)


def test_values_follow_settings_and_constants(monkeypatch):
    ctx = RuleCtx(BotSettings(paper_start_equity=1_000_000, min_rr=1.5), Env(_env_file=None))
    before = snapshot(ctx)
    assert before["paper_start_equity"]["value"] == "1000000 USDT"
    assert before["min_rr"]["value"] == "1,5"
    assert before["sl_distance"]["value"] == "0,5 sampai 3\u00d7 ATR 1 jam"
    assert before["ai_model"]["value"] == "belum diatur"
    assert len(before["entry_prompt"]["value"]) == 8
    monkeypatch.setattr(risk_guard, "SL_MAX_ATR", 4)
    after = snapshot(ctx)
    assert [c["id"] for c in diff(before, after, 1)] == ["sl_distance"]


def test_same_number_other_type_is_not_a_change():
    a, b = (snapshot(RuleCtx(BotSettings(risk_per_trade_pct=v), Env(_env_file=None))) for v in (3, 3.0))
    assert diff(a, b, 1) == []


def test_new_and_removed():
    old = {"a": {"name": "A", "value": "1", "source": "code"}}
    new = {"b": {"name": "B", "value": "2", "source": "setting"}}
    assert diff(old, new, 7) == [
        {"ts": 7, "id": "b", "name": "B", "source": "setting", "kind": "new", "old": None, "new": "2"},
        {"ts": 7, "id": "a", "name": "A", "source": "code", "kind": "removed", "old": "1", "new": None},
    ]


@pytest.mark.parametrize("bad", [[], "abc", {"min_rr": "x"}])
def test_damaged_snapshot_heals(session_factory, bad):
    with session_factory() as s:
        set_state(s, "rules_snapshot", bad)
        assert sync_rules(s, Env(_env_file=None), 1) == []
        assert get_state(s, "rules_snapshot")["min_rr"]["value"] == "1,5"


def test_first_sync_only_stores_snapshot(session_factory):
    env = Env(_env_file=None)
    with session_factory() as s:
        assert sync_rules(s, env, NOW) == []
        assert get_state(s, "rules_log") == []
        assert get_state(s, "rules_snapshot")["min_rr"]["value"] == "1,5"
        assert sync_rules(s, env, NOW + 1) == []


def test_setting_change_logged(session_factory):
    env = Env(_env_file=None)
    with session_factory() as s:
        save_settings(s, {"risk_per_trade_pct": 3})
        sync_rules(s, env, NOW)
        save_settings(s, {"risk_per_trade_pct": 1})
        [c] = sync_rules(s, env, NOW + 1)
        assert (c["id"], c["kind"], c["old"], c["new"], c["ts"]) == ("risk_per_trade_pct", "changed", "3%", "1%",
                                                                   NOW + 1)
        assert get_state(s, "rules_log") == [c]
        save_settings(s, {"risk_per_trade_pct": 2})
        sync_rules(s, env, NOW + 2)
        assert [x["ts"] for x in get_state(s, "rules_log")] == [NOW + 2, NOW + 1]  # terbaru dulu


def test_log_is_capped(session_factory):
    env = Env(_env_file=None)
    with session_factory() as s:
        sync_rules(s, env, NOW)
        for i in range(105):
            save_settings(s, {"max_hold_hours": 1 + i % 2})
            sync_rules(s, env, NOW + i)
        log = get_state(s, "rules_log")
        assert len(log) == 100 and log[0]["ts"] == NOW + 104


def test_no_secrets_in_rules(session_factory):
    env = Env(_env_file=None, mexc_base_url="https://rahasia-host.example.com",
              mexc_ws_url="wss://rahasia-ws.example.com/edge", llm_base_url="https://llm-rahasia.example.com",
              **SECRETS)
    with session_factory() as s:
        sync_rules(s, env, NOW)
        save_settings(s, {"max_hold_hours": 2})
        sync_rules(s, env, NOW + 1)
        blob = json.dumps([get_state(s, "rules_snapshot"), get_state(s, "rules_log")])
    for secret in (*SECRETS.values(), "rahasia-host", "rahasia-ws", "llm-rahasia"):
        assert secret not in blob


async def test_start_syncs_rules_and_emits_events(session_factory):
    r, _, _, _ = make_runner(session_factory)
    with session_factory() as s:
        sync_rules(s, r.env, NOW)
        save_settings(s, {"risk_per_trade_pct": 2})
    r.stream.run, r.drain_timeout = _no_stream, 0.05
    await r.start()
    try:
        texts = [e["text"] for e in r.trace.snapshot()["events"] if e["kind"] == "setting"]
        assert texts == ["Risiko per trade: 1% menjadi 2%"]
    finally:
        await r.stop()


def test_event_text_per_kind():
    base = {"name": "Instruksi Entry Agent", "old": "a", "new": "b"}
    assert rules.event_text(base | {"source": "ai", "kind": "changed"}) == "Instruksi Entry Agent berubah"
    assert rules.event_text(base | {"source": "code", "kind": "new"}) == "Instruksi Entry Agent: aturan baru"
    assert rules.event_text(base | {"source": "code", "kind": "removed"}) == "Instruksi Entry Agent dihapus"


async def _no_stream():
    await asyncio.Event().wait()


def _boom(*a, **k):
    raise RuntimeError("sync rusak")


async def test_broken_sync_does_not_stop_start(session_factory, monkeypatch):
    monkeypatch.setattr(rules, "sync_rules", _boom)
    r, _, _, _ = make_runner(session_factory)
    r.stream.run, r.drain_timeout = _no_stream, 0.05
    await r.start()
    try:
        assert r.loops_ok
    finally:
        await r.stop()


def test_broken_sync_does_not_fail_settings_save(rig, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rules, "sync_rules", _boom)
    login(rig.client)
    r = rig.client.post("/api/settings", json={"risk_per_trade_pct": 2}, headers=ORIGIN)
    assert r.status_code == 200 and r.json()["risk_per_trade_pct"] == 2


def test_settings_save_logs_change_with_live_env(rig, sf):  # noqa: F811
    with sf() as s:
        sync_rules(s, rig.env, NOW)
    login(rig.client)
    r = rig.client.post("/api/settings", json={"taker_fee_pct": 0.05}, headers=ORIGIN)
    assert r.status_code == 200
    with sf() as s:
        [c] = get_state(s, "rules_log")
    assert c["id"] == "taker_fee_pct" and c["new"] == "0,05%"
    assert [e["text"] for e in rig.runner.trace.snapshot()["events"]] == [rules.event_text(c)]


def test_planner_limits_show_up_in_the_live_activity(rig, sf):  # noqa: F811
    with sf() as s:
        sync_rules(s, rig.env, NOW)
    login(rig.client)
    body = {"planner_risk_pct": 1.5, "planner_max_entries": 6, "planner_max_losing_streak": 2}
    assert rig.client.post("/api/settings", json=body, headers=ORIGIN).status_code == 200
    want = {"Risiko per trade AI Perencana: 1% menjadi 1,5%", "Maks entry per hari AI Perencana: 4 menjadi 6",
            "Maks rugi berturut AI Perencana: 3 menjadi 2"}
    for account in ("AI", "AIP"):
        events = rig.client.get(f"/api/process?account={account}").json()["events"]
        assert {e["text"] for e in events if e["kind"] == "setting"} == want


def test_llm_changes_are_logged(rig, sf):  # noqa: F811
    login(rig.client)

    def body(name, model):
        return {"name": name, "kind": "openai", "base_url": "https://api.example.com/v1", "model": model,
                "thinking": "off", "api_key": "sk-test-123456"}

    def newest():
        with sf() as s:
            return (get_state(s, "rules_log") or [{}])[0]

    a = rig.client.post("/api/llm", json=body("A", "model-a"), headers=ORIGIN).json()[0]
    with sf() as s:
        sync_rules(s, rig.env, NOW)
    assert rig.client.post(f"/api/llm/{a['id']}/activate", headers=ORIGIN).status_code == 200
    assert newest()["new"] == "model-a"
    assert rig.client.put(f"/api/llm/{a['id']}", json=body("A", "model-a2"), headers=ORIGIN).status_code == 200
    assert (newest()["old"], newest()["new"]) == ("model-a", "model-a2")
