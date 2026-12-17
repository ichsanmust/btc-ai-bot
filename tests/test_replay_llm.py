import pytest

from bot.ai.llm import LLMResult
from bot.replay.llm import CallLimitReached, CountingLLM, estimate


class FakeLLM:
    def __init__(self):
        self.calls = 0

    async def chat(self, model, system, user):
        self.calls += 1
        return LLMResult("ok", 10, 5, 7)


async def test_counts_calls_and_tokens():
    llm = CountingLLM(FakeLLM(), None)
    await llm.chat("m", "s", "u")
    await llm.chat("m", "s", "u")
    assert llm.calls == 2
    assert llm.prompt_tokens == 20
    assert llm.completion_tokens == 10


async def test_raises_before_exceeding_max_calls():
    inner = FakeLLM()
    llm = CountingLLM(inner, 1)
    await llm.chat("m", "s", "u")
    with pytest.raises(CallLimitReached):
        await llm.chat("m", "s", "u")
    assert inner.calls == 1
    assert llm.calls == 1


def test_estimate():
    assert estimate(336) == {"calls": 386, "tokens": 3_088_000}
