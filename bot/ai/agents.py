import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, ValidationError

from bot.ai.llm import LLMClient, LLMError
from bot.ai.prompts import build_entry_prompt, build_manage_prompt, build_plan_manage_prompt, build_plan_prompt
from bot.ai.schemas import EntryDecision, ManageDecision, PlanDecision, PlannerManageDecision, parse_json_object
from bot.models import AIDecision

TREND_FILTER_MODEL = "trend-filter"
NO_DATA_MODEL = "no-data"  # cek AI dilewati karena data pasar gagal diambil
NOT_LLM = (TREND_FILTER_MODEL, NO_DATA_MODEL)  # baris keputusan tanpa panggilan LLM
NO_ACTIONS = ("NO_TRADE", "HOLD", "KEEP", "NONE")  # jawaban yang tidak menunggu Risk Guard
ANSWER_TRIES = 2  # panggilan LLM per keputusan sebelum dianggap gagal
RETRY_WAIT_S = 5  # jeda sebelum bertanya lagi bila panggilannya gagal (429, 5xx, putus)
FAILURE_ALERT = 3  # keputusan gagal berturut-turut sebelum Telegram diberi tahu


async def _sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


@dataclass
class _Outcome:
    decision: BaseModel | None
    raw: str
    prompt_tokens: int | None
    completion_tokens: int | None
    latency_ms: int | None


def _add(a: int | None, b: int | None) -> int | None:
    return b if a is None else a if b is None else a + b


class _Agent:
    agent_name = ""

    def __init__(self, llm: LLMClient, session_factory, account: str = "AI"):
        self.llm = llm
        self.account = account  # akun paper yang keputusannya dicatat
        self.session_factory = session_factory
        self.consecutive_failures = 0

    async def _call(self, model: str, system: str, user: str, schema: type[BaseModel]) -> _Outcome:
        """Ask the LLM, validate against schema; one retry, after a pause when the request itself failed. Updates consecutive_failures."""
        raw, ptok, ctok, lat = "", None, None, 0
        for left in range(ANSWER_TRIES - 1, -1, -1):
            try:
                res = await self.llm.chat(model, system, user)
            except LLMError as e:
                raw = f"[LLMError] {e}"
                if left:
                    await _sleep(RETRY_WAIT_S)
                continue
            raw = res.text
            ptok, ctok = _add(ptok, res.prompt_tokens), _add(ctok, res.completion_tokens)
            lat += res.latency_ms
            try:
                decision = schema.model_validate(parse_json_object(res.text))
            except (ValueError, ValidationError):
                continue
            self.consecutive_failures = 0
            return _Outcome(decision, raw, ptok, ctok, lat)
        self.consecutive_failures += 1
        return _Outcome(None, raw, ptok, ctok, lat)

    def _log(self, role: str, trigger: str, model: str, system: str, user: str, out: _Outcome,
             trade_id: int | None = None, ts: int | Callable[[], int] | None = None) -> int:
        d = out.decision
        if d is None:
            action, status, parsed = "FAILED", "FAILED", None
        else:
            action = d.action
            # actionable decisions wait for Risk Guard: the runner's mark() sets ACCEPTED / REJECTED
            status = "NO_ACTION" if action in NO_ACTIONS else "PENDING"
            parsed = json.dumps(d.model_dump(), ensure_ascii=False)
        ts_val = ts() if callable(ts) else (int(time.time()) if ts is None else ts)
        with self.session_factory() as s:
            row = AIDecision(
                ts=ts_val, role=role, agent=self.agent_name, trigger=trigger, model=model,
                prompt=f"{system}\n\n{user}", raw_response=out.raw, parsed=parsed, action=action,
                status=status, prompt_tokens=out.prompt_tokens, completion_tokens=out.completion_tokens,
                latency_ms=out.latency_ms, trade_id=trade_id, account=self.account)
            s.add(row)
            s.commit()
            return row.id

    def mark(self, decision_id: int, status: str, guard_reason: str | None = None,
             guard_detail: dict | None = None) -> None:
        with self.session_factory() as s:
            row = s.get(AIDecision, decision_id)
            row.status = status
            row.guard_reason = guard_reason[:255] if guard_reason else None
            row.guard_detail = json.dumps(guard_detail) if guard_detail else None
            s.commit()

    def record_no_data(self, role: str, trigger: str, reason: str, ts: int, trade_id: int | None = None) -> int:
        """Market data could not be fetched, so the agent was never asked: logged as FAILED (0 tokens)."""
        out = _Outcome(decision=None, raw=reason, prompt_tokens=0, completion_tokens=0, latency_ms=None)
        return self._log(role, trigger, NO_DATA_MODEL, "", reason, out, trade_id, ts=ts)


class EntryAgent(_Agent):
    agent_name = "Entry Agent"

    async def decide(self, context: dict, status: dict, mode: str, trigger: str, model: str,
                     sl_event: dict | None = None, ts: int | Callable[[], int] | None = None) -> tuple[EntryDecision | None, int]:
        system, user = build_entry_prompt(context, status, mode, sl_event)
        out = await self._call(model, system, user, EntryDecision)
        return out.decision, self._log(mode, trigger, model, system, user, out, ts=ts)

    def record_skip(self, mode: str, trigger: str, reason: str, ts: int) -> int:
        """NO_TRADE from the code trend filter: logged like a decision, without an LLM call (0 tokens)."""
        d = EntryDecision(action="NO_TRADE", reason=reason)
        out = _Outcome(decision=d, raw="", prompt_tokens=0, completion_tokens=0, latency_ms=None)
        return self._log(mode, trigger, TREND_FILTER_MODEL, "", reason, out, ts=ts)


class PositionManager(_Agent):
    agent_name = "Position Manager"
    schema: type[ManageDecision] = ManageDecision
    build_prompt = staticmethod(build_manage_prompt)

    async def decide(self, context: dict, status: dict, position: dict, trigger: str, model: str,
                     trade_id: int, ts: int | Callable[[], int] | None = None) -> tuple[ManageDecision, int]:
        system, user = self.build_prompt(context, status, position, trigger)
        out = await self._call(model, system, user, self.schema)
        decision_id = self._log("MANAGE", trigger, model, system, user, out, trade_id, ts=ts)
        if out.decision is None:
            return ManageDecision(action="HOLD", reason="AI gagal menjawab"), decision_id
        return out.decision, decision_id


class PlannerAgent(_Agent):
    agent_name = "AI Perencana"

    def __init__(self, llm: LLMClient, session_factory, account: str = "AIP"):
        super().__init__(llm, session_factory, account)

    async def decide(self, context: dict, status: dict, scenarios: list[dict], trigger: str, model: str,
                     ts: int | Callable[[], int] | None = None) -> tuple[PlanDecision | None, int]:
        system, user = build_plan_prompt(context, status, scenarios, trigger)
        out = await self._call(model, system, user, PlanDecision)
        return out.decision, self._log("PLAN", trigger, model, system, user, out, ts=ts)


class PlannerPositionManager(PositionManager):
    """Position Manager of the AI Perencana account: asked every 15 minutes, may also ADD."""
    schema = PlannerManageDecision
    build_prompt = staticmethod(build_plan_manage_prompt)

    def __init__(self, llm: LLMClient, session_factory, account: str = "AIP"):
        super().__init__(llm, session_factory, account)
