import httpx
import pytest

from bot.ai.llm import LLMClient, LLMError
from bot.ai.schemas import parse_json_object

KEY = "sk-secret-123"


def _client(handler):
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return LLMClient("https://llm.test/v1/chat/completions", KEY, http=http)


async def test_chat_sends_openai_request_and_parses_result():
    seen = {}

    def handler(req: httpx.Request):
        seen["auth"] = req.headers["authorization"]
        seen["body"] = req.read().decode()
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}],
                                         "usage": {"prompt_tokens": 5, "completion_tokens": 2}})

    res = await _client(handler).chat("m1", "sys", "usr")
    assert res.text == "hi" and res.prompt_tokens == 5 and res.completion_tokens == 2
    assert seen["auth"] == f"Bearer {KEY}"
    assert '"temperature":0.2' in seen["body"].replace(" ", "")
    assert KEY not in seen["body"]


async def test_chat_error_does_not_leak_key():
    def handler(req):
        return httpx.Response(500, text="boom")

    with pytest.raises(LLMError) as ei:
        await _client(handler).chat("m", "s", "u")
    assert KEY not in str(ei.value)


async def test_chat_bad_shape_raises():
    with pytest.raises(LLMError):
        await _client(lambda r: httpx.Response(200, json={"nope": 1})).chat("m", "s", "u")


def test_parse_json_with_prose_and_fence():
    text = 'Berikut jawaban:\n```json\n{"action": "NO_TRADE", "reason": "a {b} c"}\n```\nselesai'
    assert parse_json_object(text) == {"action": "NO_TRADE", "reason": "a {b} c"}


def test_parse_json_raises_without_object():
    with pytest.raises(ValueError):
        parse_json_object("tidak ada json")
