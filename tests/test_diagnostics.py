import json

import httpx
import pytest

from bot import diagnostics as d

TOKEN = "999:TG-SECRET-TOKEN"
KEY = "sk-nano-SECRET-123"


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_telegram_not_configured_makes_no_request():
    def handler(req):  # pragma: no cover - must not be called
        raise AssertionError("no request expected")
    r = await d.check_telegram("", "", http=client(handler))
    assert r["ok"] is False and "belum diisi" in r["detail"]


async def test_telegram_success_sends_test_message():
    seen = {}

    def handler(req):
        seen["url"] = str(req.url)
        seen["body"] = req.content.decode()
        return httpx.Response(200, json={"ok": True, "result": {}})
    r = await d.check_telegram(TOKEN, "-100123", http=client(handler))
    assert r["ok"] is True
    assert "sendMessage" in seen["url"] and "chat_id=-100123" in seen["body"]
    assert TOKEN not in json.dumps(r)


async def test_telegram_failure_reports_description_without_token():
    def handler(req):
        return httpx.Response(400, json={"ok": False, "description": f"Bad Request: chat not found {TOKEN}"})
    r = await d.check_telegram(TOKEN, "-1", http=client(handler))
    assert r["ok"] is False
    assert "HTTP 400" in r["detail"] and "chat not found" in r["detail"]
    assert TOKEN not in json.dumps(r)


async def test_telegram_network_error_names_type_only():
    def handler(req):
        raise httpx.ConnectError(f"boom {TOKEN}")
    r = await d.check_telegram(TOKEN, "-1", http=client(handler))
    assert r["ok"] is False and "ConnectError" in r["detail"]
    assert TOKEN not in json.dumps(r)


async def test_llm_not_configured_makes_no_request():
    def handler(req):  # pragma: no cover
        raise AssertionError("no request expected")
    r = await d.check_llm("https://x/v1/chat/completions", "", "m", http=client(handler))
    assert r["ok"] is False and "NANOGPT_API_KEY" in r["detail"]
    r = await d.check_llm("https://x/v1/chat/completions", KEY, "", http=client(handler))
    assert r["ok"] is False and "model" in r["detail"].lower()


async def test_llm_success_returns_model_latency_and_short_reply():
    seen = {}

    def handler(req):
        seen["auth"] = req.headers["authorization"]
        seen["payload"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "<think>hmm</think> OK" + "x" * 500}}],
                                         "usage": {"prompt_tokens": 12, "completion_tokens": 3}})
    r = await d.check_llm("https://x/v1/chat/completions", KEY, "deepseek-test", http=client(handler))
    assert r["ok"] is True
    assert r["model"] == "deepseek-test"
    assert isinstance(r["latency_ms"], int)
    assert r["reply"].startswith("OK") and len(r["reply"]) <= d.REPLY_MAX
    assert seen["auth"] == f"Bearer {KEY}" and seen["payload"]["model"] == "deepseek-test"
    assert KEY not in json.dumps(r)


async def test_llm_http_error_shows_provider_message_without_key():
    def handler(req):
        return httpx.Response(404, json={"error": {"message": f"model 'nope' not found ({KEY})"}})
    r = await d.check_llm("https://x/v1/chat/completions", KEY, "nope", http=client(handler))
    assert r["ok"] is False and "HTTP 404" in r["detail"] and "not found" in r["detail"]
    assert KEY not in json.dumps(r)


async def test_llm_unexpected_shape_is_reported():
    def handler(req):
        return httpx.Response(200, json={"weird": True})
    r = await d.check_llm("https://x/v1/chat/completions", KEY, "m", http=client(handler))
    assert r["ok"] is False and "format" in r["detail"]


async def test_llm_timeout_names_type_only():
    def handler(req):
        raise httpx.ReadTimeout(f"slow {KEY}")
    r = await d.check_llm("https://x/v1/chat/completions", KEY, "m", http=client(handler))
    assert r["ok"] is False and "ReadTimeout" in r["detail"]
    assert KEY not in json.dumps(r)
