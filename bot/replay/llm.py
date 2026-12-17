"""Penghitung panggilan LLM untuk replay, dengan batas opsional."""

from bot.ai.llm import LLMResult


class CallLimitReached(Exception):
    """Batas `--max-calls` tercapai. Sengaja bukan LLMError agar tidak ditangkap _Agent._call."""


class CountingLLM:
    def __init__(self, inner, max_calls: int | None):
        self.inner = inner
        self.max_calls = max_calls
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    async def chat(self, model: str, system: str, user: str) -> LLMResult:
        if self.max_calls is not None and self.calls >= self.max_calls:
            raise CallLimitReached(f"batas {self.max_calls} panggilan LLM tercapai")
        result = await self.inner.chat(model, system, user)
        self.calls += 1
        self.prompt_tokens += result.prompt_tokens or 0
        self.completion_tokens += result.completion_tokens or 0
        return result


def estimate(hours: int) -> dict:
    calls = round(hours * 1.15)
    return {"calls": calls, "tokens": calls * 8000}
