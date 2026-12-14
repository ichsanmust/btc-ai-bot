import time
from dataclasses import dataclass

import httpx


class LLMError(Exception):
    pass


@dataclass
class LLMResult:
    text: str
    prompt_tokens: int | None
    completion_tokens: int | None
    latency_ms: int


class LLMClient:
    """OpenAI-compatible chat client. The API key only goes into the Authorization header."""

    def __init__(self, base_url: str, api_key: str, http: httpx.AsyncClient | None = None, timeout: float = 60):
        self.base_url = base_url
        self._api_key = api_key
        self._http = http
        self.timeout = timeout

    def __repr__(self) -> str:
        return f"LLMClient(base_url={self.base_url!r})"

    async def chat(self, model: str, system: str, user: str) -> LLMResult:
        payload = {
            "model": model,
            "temperature": 0.2,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        t0 = time.monotonic()
        try:
            if self._http is not None:
                resp = await self._http.post(self.base_url, json=payload, headers=headers, timeout=self.timeout)
            else:
                async with httpx.AsyncClient(timeout=self.timeout) as http:
                    resp = await http.post(self.base_url, json=payload, headers=headers)
        except httpx.HTTPError as e:
            raise LLMError(f"LLM request failed: {type(e).__name__}") from None
        if resp.status_code != 200:
            raise LLMError(f"LLM HTTP {resp.status_code}")
        try:
            data = resp.json()
            text = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError):
            raise LLMError("LLM response has unexpected shape") from None
        if not isinstance(text, str):
            raise LLMError("LLM response has no text")
        return LLMResult(text, usage.get("prompt_tokens"), usage.get("completion_tokens"),
                         int((time.monotonic() - t0) * 1000))
