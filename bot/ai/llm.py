"""Klien LLM: format OpenAI (NanoGPT, DeepInfra, dan sejenisnya) dan format Anthropic (Claude API).
Keduanya punya `chat(model, system, user) -> LLMResult` dan melempar LLMError tanpa pernah menyebut API key."""
import time
from dataclasses import dataclass

import anthropic
import httpx

DETAIL_MAX = 200
TIMEOUT_S = 60  # thinking dimatikan
THINKING_TIMEOUT_S = 120  # thinking aktif atau bawaan model: banyak model berpikir dulu tanpa diminta
ANTHROPIC_MAX_TOKENS = 16000  # termasuk token berpikir


class LLMError(Exception):
    """`detail`: pesan dari penyedia (tanpa API key), hanya untuk tes koneksi di halaman Setting."""

    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.detail = detail


@dataclass
class LLMResult:
    text: str
    prompt_tokens: int | None
    completion_tokens: int | None
    latency_ms: int


def _error_text(data, api_key: str) -> str:
    """Pesan error penyedia dari badan respons JSON, API key disamarkan."""
    if not isinstance(data, dict):
        return ""
    err = data.get("error")
    msg = err.get("message") if isinstance(err, dict) else err or data.get("detail") or data.get("message")
    text = str(msg or "")
    return (text.replace(api_key, "***") if api_key else text)[:DETAIL_MAX]


def _timeout(thinking: str) -> float:
    return TIMEOUT_S if thinking == "off" else THINKING_TIMEOUT_S


class _Client:
    """`chat` hanya melempar LLMError: agen mengulang, mencatat FAILED, dan memberi alert dari situ."""

    async def chat(self, model: str, system: str, user: str) -> LLMResult:
        try:
            return await self._chat(model, system, user)
        except LLMError:
            raise
        except Exception as e:  # alamat aneh, jawaban bukan JSON, dsb.
            raise LLMError(f"LLM request failed: {type(e).__name__}") from None


class LLMClient(_Client):
    """OpenAI-compatible chat client. The API key only goes into the Authorization header."""

    def __init__(self, base_url: str, api_key: str, http: httpx.AsyncClient | None = None, thinking: str = "auto"):
        self.base_url = base_url
        self._api_key = api_key
        self._http = http
        self.thinking = thinking
        self.timeout = _timeout(thinking)

    def __repr__(self) -> str:
        return f"LLMClient(base_url={self.base_url!r})"

    async def _chat(self, model: str, system: str, user: str) -> LLMResult:
        payload = {
            "model": model,
            "temperature": 0.2,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if self.thinking != "auto":
            payload["chat_template_kwargs"] = {"enable_thinking": self.thinking == "on"}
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
            try:
                detail = _error_text(resp.json(), self._api_key)
            except ValueError:
                detail = ""
            raise LLMError(f"LLM HTTP {resp.status_code}", detail)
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


class AnthropicClient(_Client):
    """Claude API lewat SDK resmi. `temperature` tidak dikirim: model Claude terbaru menolaknya."""

    def __init__(self, base_url: str, api_key: str, http=None, thinking: str = "auto"):
        self.base_url = base_url
        self._api_key = api_key
        self._http = http
        self.thinking = thinking
        self.timeout = _timeout(thinking)

    def __repr__(self) -> str:
        return f"AnthropicClient(base_url={self.base_url!r})"

    async def _chat(self, model: str, system: str, user: str) -> LLMResult:
        extra = {} if self.thinking == "auto" else {
            "thinking": {"type": "adaptive" if self.thinking == "on" else "disabled"}}
        t0 = time.monotonic()
        try:
            # tanpa retry SDK: agen dan replay sudah punya aturan ulang sendiri
            async with anthropic.AsyncAnthropic(api_key=self._api_key, base_url=self.base_url, max_retries=0,
                                                timeout=self.timeout, http_client=self._http) as client:
                msg = await client.messages.create(
                    model=model, max_tokens=ANTHROPIC_MAX_TOKENS, system=system,
                    messages=[{"role": "user", "content": user}], **extra)
        except anthropic.APIStatusError as e:
            raise LLMError(f"LLM HTTP {e.status_code}", _error_text(e.body, self._api_key)) from None
        except anthropic.APITimeoutError:
            raise LLMError("LLM request failed: Timeout") from None
        except anthropic.AnthropicError as e:
            raise LLMError(f"LLM request failed: {type(e).__name__}") from None
        if msg.stop_reason != "end_turn":
            raise LLMError(f"LLM stopped early: {msg.stop_reason}")
        text = "".join(b.text for b in msg.content if b.type == "text")
        if not text:
            raise LLMError("LLM response has no text")
        u = msg.usage
        prompt = u.input_tokens + (u.cache_read_input_tokens or 0) + (u.cache_creation_input_tokens or 0)
        return LLMResult(text, prompt, u.output_tokens, int((time.monotonic() - t0) * 1000))
