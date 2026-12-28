import json

from bot.ai.agents import EntryAgent, PlannerAgent, PlannerPositionManager, PositionManager
from bot.ai.llm import LLMError, LLMResult
from bot.models import AIDecision
from bot.performance import performance_summary
from bot.web.process import _stages_from_decision
from bot.web.status import _last_decision, _llm_today

GOOD = json.dumps({"action": "LONG", "entry": 100, "stop_loss": 99, "take_profit": 102, "reason": "ok"})


class FakeLLM:
    def __init__(self, outs):
        self.outs = list(outs)
        self.calls = 0

    async def chat(self, model, system, user):
        self.calls += 1
        o = self.outs.pop(0)
        if isinstance(o, Exception):
            raise o
        return LLMResult(o, 10, 5, 7)


async def test_agent_retries_once_then_fails_safe(session_factory, session):
    llm = FakeLLM(["garbage", LLMError("timeout")])
    ea = EntryAgent(llm, session_factory)
    d, did = await ea.decide({}, {}, "ENTRY", "SCHEDULED", "m")
    assert d is None and llm.calls == 2 and ea.consecutive_failures == 1
    row = session.get(AIDecision, did)
    assert row.status == "FAILED"

    llm = FakeLLM(["garbage", "x"])
    pm = PositionManager(llm, session_factory)
    md, did = await pm.decide({}, {}, {}, "ROUTINE", "m", trade_id=3)
    assert md.action == "HOLD" and "AI gagal menjawab" in md.reason and pm.consecutive_failures == 1
    assert session.get(AIDecision, did).status == "FAILED"

    llm.outs = [GOOD]
    ea.llm = FakeLLM([GOOD])
    d, _ = await ea.decide({}, {}, "ENTRY", "SCHEDULED", "m")
    assert d.action == "LONG" and ea.consecutive_failures == 0


async def test_agent_retry_succeeds_second_time(session_factory):
    llm = FakeLLM(["bad", GOOD])
    ea = EntryAgent(llm, session_factory)
    d, _ = await ea.decide({}, {}, "ENTRY", "T", "m")
    assert d.action == "LONG" and ea.consecutive_failures == 0


async def test_agent_logs_tokens_and_agent_name(session_factory, session):
    ea = EntryAgent(FakeLLM([GOOD]), session_factory)
    d, did = await ea.decide({"a": 1}, {}, "REENTRY", "SL_HIT", "model-x")
    row = session.get(AIDecision, did)
    assert (row.agent, row.role, row.trigger, row.model) == ("Entry Agent", "REENTRY", "SL_HIT", "model-x")
    assert (row.prompt_tokens, row.completion_tokens, row.latency_ms) == (10, 5, 7)
    assert row.status == "PENDING" and row.action == "LONG" and row.raw_response == GOOD  # guard decides
    assert json.loads(row.parsed)["stop_loss"] == 99 and "Entry Agent" in row.prompt

    ea.mark(did, "REJECTED", "R:R rendah")
    session.expire_all()
    row = session.get(AIDecision, did)
    assert row.status == "REJECTED" and row.guard_reason == "R:R rendah" and row.guard_detail is None

    ea.mark(did, "REJECTED", "rr_too_low", {"rr": 1.2, "min_rr": 1.5, "order_type": "MARKET"})
    session.expire_all()
    row = session.get(AIDecision, did)
    assert row.guard_reason == "rr_too_low"
    assert json.loads(row.guard_detail) == {"rr": 1.2, "min_rr": 1.5, "order_type": "MARKET"}

    ea2 = EntryAgent(FakeLLM([json.dumps({"action": "NO_TRADE", "reason": "sepi"})]), session_factory)
    _, did2 = await ea2.decide({}, {}, "ENTRY", "T", "m")
    assert session.get(AIDecision, did2).status == "NO_ACTION"

    pm = PositionManager(FakeLLM([json.dumps({"action": "HOLD", "reason": "ok"})]), session_factory)
    _, did3 = await pm.decide({}, {}, {}, "ROUTINE", "m", trade_id=9)
    r3 = session.get(AIDecision, did3)
    assert (r3.agent, r3.role, r3.status, r3.trade_id) == ("Position Manager", "MANAGE", "NO_ACTION", 9)


async def test_actionable_decisions_logged_pending_until_marked(session_factory, session):
    pm = PositionManager(FakeLLM([json.dumps({"action": "CLOSE_NOW", "reason": "x"})]), session_factory)
    d, did = await pm.decide({}, {}, {}, "ROUTINE", "m", trade_id=4)
    assert d.action == "CLOSE_NOW" and session.get(AIDecision, did).status == "PENDING"
    pm.mark(did, "ACCEPTED")
    session.expire_all()
    assert session.get(AIDecision, did).status == "ACCEPTED"


async def test_agent_uses_supplied_timestamp_or_callable(session_factory, session):
    ea = EntryAgent(FakeLLM([GOOD]), session_factory)
    _, did1 = await ea.decide({}, {}, "ENTRY", "SCHEDULED", "m", ts=1_700_000_123)
    assert session.get(AIDecision, did1).ts == 1_700_000_123

    pm = PositionManager(FakeLLM([json.dumps({"action": "HOLD", "reason": "ok"})]), session_factory)
    _, did2 = await pm.decide({}, {}, {}, "ROUTINE", "m", trade_id=5, ts=lambda: 1_700_000_456)
    assert session.get(AIDecision, did2).ts == 1_700_000_456


def test_record_skip_writes_no_trade_zero_tokens(session_factory, session):
    ea = EntryAgent(FakeLLM([]), session_factory)
    did = ea.record_skip("REENTRY", "HOUR_CLOSE", "Filter tren: 4h FLAT, 1d UP", 1234)
    row = session.get(AIDecision, did)
    assert (row.role, row.agent, row.model, row.action, row.status) == (
        "REENTRY", "Entry Agent", "trend-filter", "NO_TRADE", "NO_ACTION")
    assert (row.prompt_tokens, row.completion_tokens, row.ts, row.trigger) == (0, 0, 1234, "HOUR_CLOSE")
    assert json.loads(row.parsed)["reason"] == "Filter tren: 4h FLAT, 1d UP"
    assert json.loads(row.parsed)["action"] == "NO_TRADE"


def test_record_no_data_is_failed_but_not_an_llm_failure(session_factory, session):
    did = EntryAgent(FakeLLM([]), session_factory).record_no_data(
        "ENTRY", "HOUR_CLOSE", "MEXC down", 1234)
    row = session.get(AIDecision, did)
    assert (row.status, row.action, row.role, row.ts, row.raw_response) == ("FAILED", "FAILED", "ENTRY", 1234, "MEXC down")
    assert row.prompt_tokens == 0
    assert _llm_today(session, 1234)["failed"] == 0 and _last_decision(session, "Entry Agent")["no_data"] is True
    assert performance_summary(session, None)["llm"]["calls"] == 0
    assert _stages_from_decision(row)["data"]["state"] == "stop"


async def test_waits_before_asking_again_only_after_a_failed_request(session_factory, monkeypatch):
    waits = []

    async def sleep(s):
        waits.append(s)

    monkeypatch.setattr("bot.ai.agents.RETRY_WAIT_S", 5)
    monkeypatch.setattr("bot.ai.agents._sleep", sleep)
    ea = EntryAgent(FakeLLM([LLMError("LLM HTTP 429"), GOOD]), session_factory)
    d, _ = await ea.decide({}, {}, "ENTRY", "T", "m")
    assert d.action == "LONG" and waits == [5]
    ea.llm = FakeLLM(["bukan json", GOOD])
    await ea.decide({}, {}, "ENTRY", "T", "m")
    assert waits == [5]
    ea.llm = FakeLLM([LLMError("x"), LLMError("x")])
    await ea.decide({}, {}, "ENTRY", "T", "m")
    assert waits == [5, 5]  # tidak menunggu lagi setelah percobaan terakhir


async def test_planner_agents_log_under_their_own_account(session_factory, session):
    keep, add = json.dumps({"action": "KEEP"}), json.dumps({"action": "ADD", "reason": "kuat"})
    d, did = await PlannerAgent(FakeLLM([keep]), session_factory).decide({}, {}, [], "HOUR_CLOSE", "m", ts=9)
    row = session.get(AIDecision, did)
    assert d.action == "KEEP" and (row.agent, row.role, row.account, row.status, row.ts) == (
        "AI Perencana", "PLAN", "AIP", "NO_ACTION", 9)
    d, did = await PlannerPositionManager(FakeLLM([add]), session_factory).decide({}, {}, {}, "M15_CLOSE", "m", 3)
    row = session.get(AIDecision, did)
    assert d.action == "ADD" and (row.agent, row.role, row.account, row.status) == (
        "Position Manager", "MANAGE", "AIP", "PENDING")
    # Position Manager akun AI tidak mengenal ADD: dua jawaban ADD dihitung gagal, posisi ditahan
    d, did = await PositionManager(FakeLLM([add, add]), session_factory).decide({}, {}, {}, "HOUR_CLOSE", "m", 3)
    assert d.action == "HOLD" and session.get(AIDecision, did).status == "FAILED"


async def test_planner_failed_answer_is_none(session_factory, session):
    d, did = await PlannerAgent(FakeLLM(["x", "y"]), session_factory).decide({}, {}, [], "HOUR_CLOSE", "m")
    assert d is None and session.get(AIDecision, did).status == "FAILED"
