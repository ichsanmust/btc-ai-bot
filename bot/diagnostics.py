"""Connection tests for the Setting page: send one Telegram message, ask the LLM one tiny question.
Results never contain the bot token or the API key: errors name the HTTP status, the provider's own
message (scrubbed) or the exception type only."""
from __future__ import annotations

import re

import httpx

from bot.ai.llm import LLMError
from bot.notifier import payload

TELEGRAM_API = "https://api.telegram.org"
TIMEOUT_S = 30
DETAIL_MAX = 200
REPLY_MAX = 120
TEST_TEXT = "Telegram tersambung\nNotifikasi aplikasi ini akan masuk ke chat ini."
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def _scrub(text: str, *secrets: str) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return text[:DETAIL_MAX]


async def _post(http: httpx.AsyncClient | None, url: str, **kw) -> httpx.Response:
    if http is not None:
        return await http.post(url, timeout=TIMEOUT_S, **kw)
    async with httpx.AsyncClient(timeout=TIMEOUT_S) as c:
        return await c.post(url, **kw)


def _provider_message(resp: httpx.Response) -> str:
    try:
        data = resp.json()
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    err = data.get("error")
    if isinstance(err, dict):
        return str(err.get("message") or "")
    return str(data.get("description") or err or data.get("message") or "")


async def check_telegram(token: str, chat_id: str, http: httpx.AsyncClient | None = None) -> dict:
    if not token or not chat_id:
        return {"ok": False, "detail": "Token bot atau chat ID Telegram belum diisi di Setting."}
    try:
        resp = await _post(http, f"{TELEGRAM_API}/bot{token}/sendMessage", data={"chat_id": chat_id, **payload(TEST_TEXT)})
    except httpx.HTTPError as e:
        return {"ok": False, "detail": f"Gagal menghubungi Telegram: {type(e).__name__}"}
    if resp.status_code != 200:
        msg = _scrub(_provider_message(resp), token)
        return {"ok": False, "detail": f"Telegram HTTP {resp.status_code}" + (f": {msg}" if msg else "")}
    return {"ok": True, "detail": "Pesan tes terkirim. Cek chat Telegram Anda."}


async def check_llm(client, model: str) -> dict:
    """Satu pertanyaan kecil lewat klien koneksi yang sama dengan yang dipakai bot."""
    out = {"ok": False, "model": model, "latency_ms": None, "reply": None, "completion_tokens": None}
    try:
        r = await client.chat(model, "Ini tes koneksi. Jawab singkat.", "Balas persis dengan satu kata: OK")
    except LLMError as e:
        return {**out, "detail": f"{e}" + (f": {e.detail}" if e.detail else "")}
    reply = _THINK.sub("", r.text).strip()[:REPLY_MAX]
    return {"ok": True, "model": model, "latency_ms": r.latency_ms, "reply": reply,
            "completion_tokens": r.completion_tokens,
            "detail": f"Model menjawab dalam {r.latency_ms / 1000:.1f} dtk."}
