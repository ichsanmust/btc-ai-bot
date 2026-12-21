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


# ---- cache + retry (pause/lanjut) ------------------------------------------------------------
from bot.ai.llm import LLMError  # noqa: E402
from bot.replay.llm import CachingLLM, LLMUnavailable, ReplayStop, RetryingLLM  # noqa: E402


class EchoLLM:
    def __init__(self):
        self.calls = 0

    async def chat(self, model, system, user):
        self.calls += 1
        return LLMResult(f"{user}#{self.calls}", 10, 5, 7)


async def test_cache_replays_responses_in_order_without_calling_inner(tmp_path):
    path = tmp_path / "llm_cache.jsonl"
    first = CachingLLM(EchoLLM(), path)
    a = [await first.chat("m", "s", u) for u in ("x", "y", "x")]
    inner = EchoLLM()
    second = CachingLLM(inner, path)
    b = [await second.chat("m", "s", u) for u in ("x", "y", "x")]
    assert [r.text for r in a] == [r.text for r in b] == ["x#1", "y#2", "x#3"]
    assert inner.calls == 0 and second.hits == 3
    assert b[0].prompt_tokens == 10 and b[0].completion_tokens == 5


async def test_cache_miss_after_cached_occurrences_calls_inner(tmp_path):
    path = tmp_path / "llm_cache.jsonl"
    await CachingLLM(EchoLLM(), path).chat("m", "s", "x")
    inner = EchoLLM()
    c = CachingLLM(inner, path)
    assert (await c.chat("m", "s", "x")).text == "x#1"
    assert (await c.chat("m", "s", "x")).text == "x#1"  # kemunculan ke-2: panggilan baru
    assert inner.calls == 1
    assert (await c.chat("m2", "s", "x")).text == "x#2"  # model lain = kunci lain


async def test_cache_ignores_truncated_last_line(tmp_path):
    path = tmp_path / "llm_cache.jsonl"
    await CachingLLM(EchoLLM(), path).chat("m", "s", "x")
    with path.open("a") as f:
        f.write('{"k": "potong')
    inner = EchoLLM()
    c = CachingLLM(inner, path)
    assert (await c.chat("m", "s", "x")).text == "x#1"
    assert (await c.chat("m", "s", "y")).text == "y#1"
    assert inner.calls == 1
    assert CachingLLM(EchoLLM(), path).hits == 0 and len(CachingLLM(EchoLLM(), path)._cache) == 2


class FlakyLLM:
    def __init__(self, fails):
        self.fails, self.calls = fails, 0

    async def chat(self, model, system, user):
        self.calls += 1
        if self.calls <= self.fails:
            raise LLMError("LLM HTTP 429")
        return LLMResult("ok", 1, 1, 1)


async def test_retry_waits_and_succeeds():
    waits = []

    async def sleep(s):
        waits.append(s)
    llm = RetryingLLM(FlakyLLM(2), delays=(1, 2, 3), sleep=sleep)
    assert (await llm.chat("m", "s", "u")).text == "ok"
    assert waits == [1, 2]


async def test_retry_exhausted_raises_replay_stop_not_llm_error():
    async def sleep(_s):
        pass
    inner = FlakyLLM(99)
    llm = RetryingLLM(inner, delays=(1, 1), sleep=sleep)
    with pytest.raises(LLMUnavailable) as e:
        await llm.chat("m", "s", "u")
    assert isinstance(e.value, ReplayStop) and not isinstance(e.value, LLMError)
    assert e.value.reason == "llm_unavailable" and inner.calls == 3
    assert CallLimitReached("x").reason == "max_calls" and isinstance(CallLimitReached("x"), ReplayStop)
