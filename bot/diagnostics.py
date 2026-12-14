"""Connection tests for the Setting page: send one Telegram message, ask the LLM one tiny question.
Results never contain the bot token or the API key: errors name the HTTP status, the provider's own
message (scrubbed) or the exception type only."""
from __future__ import annotations

import re
import time

import httpx

TELEGRAM_API = "https://api.telegram.org"
TIMEOUT_S = 30
DETAIL_MAX = 200
REPLY_MAX = 120
TEST_TEXT = "[PAPER] Tes koneksi dari BTC AI Bot: Telegram OK."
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
        return {"ok": False, "detail": "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID belum diisi di .env (restart bot setelah mengisi)."}
    try:
        resp = await _post(http, f"{TELEGRAM_API}/bot{token}/sendMessage", data={"chat_id": chat_id, "text": TEST_TEXT})
    except httpx.HTTPError as e:
        return {"ok": False, "detail": f"Gagal menghubungi Telegram: {type(e).__name__}"}
    if resp.status_code != 200:
        msg = _scrub(_provider_message(resp), token)
        return {"ok": False, "detail": f"Telegram HTTP {resp.status_code}" + (f": {msg}" if msg else "")}
    return {"ok": True, "detail": "Pesan tes terkirim. Cek chat Telegram Anda."}


async def check_llm(base_url: str, api_key: str, model: str, http: httpx.AsyncClient | None = None) -> dict:
    out = {"ok": False, "model": model, "latency_ms": None, "reply": None}
    if not api_key:
        return {**out, "detail": "NANOGPT_API_KEY belum diisi di .env (restart bot setelah mengisi)."}
    if not model:
        return {**out, "detail": "Model LLM belum diisi (Setting atau LLM_MODEL di .env)."}
    payload = {"model": model, "temperature": 0,
               "messages": [{"role": "system", "content": "Ini tes koneksi. Jawab singkat."},
                            {"role": "user", "content": "Balas persis dengan satu kata: OK"}]}
    t0 = time.monotonic()
    try:
        resp = await _post(http, base_url, json=payload,
                           headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"})
    except httpx.HTTPError as e:
        return {**out, "detail": f"Gagal menghubungi LLM: {type(e).__name__}"}
    latency = int((time.monotonic() - t0) * 1000)
    if resp.status_code != 200:
        msg = _scrub(_provider_message(resp), api_key)
        return {**out, "latency_ms": latency, "detail": f"LLM HTTP {resp.status_code}" + (f": {msg}" if msg else "")}
    try:
        text = resp.json()["choices"][0]["message"]["content"]
        assert isinstance(text, str)
    except (ValueError, KeyError, IndexError, TypeError, AssertionError):
        return {**out, "latency_ms": latency, "detail": "Jawaban LLM tidak sesuai format OpenAI (choices[0].message.content)."}
    reply = _scrub(_THINK.sub("", text).strip(), api_key)[:REPLY_MAX]
    return {"ok": True, "model": model, "latency_ms": latency, "reply": reply,
            "detail": f"Model menjawab dalam {latency / 1000:.1f} dtk."}
