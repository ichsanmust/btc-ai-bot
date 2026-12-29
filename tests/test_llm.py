import json

import httpx
import httpx2
import pytest

from bot.ai.llm import THINKING_TIMEOUT_S, TIMEOUT_S, AnthropicClient, LLMClient, LLMError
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


def test_parse_json_ignores_think_block_and_prefers_last_object():
    text = ('<THINK>maybe {"action": "LONG", "entry": 1, "stop_loss": 0.5, "take_profit": 2}?\n'
            'no.</think>\nFinal: {"action": "NO_TRADE", "reason": "x"}')
    assert parse_json_object(text) == {"action": "NO_TRADE", "reason": "x"}


def test_parse_json_prefers_last_top_level_object_not_nested():
    rev = {"action": "SHORT", "entry": 1, "stop_loss": 2, "take_profit": 0.5, "reason": "r"}
    final = {"action": "CLOSE_NOW", "reverse": rev, "reason": "x"}
    text = 'draft {"action": "HOLD", "reason": "d"} then ' + json.dumps(final) + " done"
    assert parse_json_object(text) == final


def test_parse_json_think_block_only_has_no_json():
    with pytest.raises(ValueError):
        parse_json_object('<think>{"action": "LONG"}</think> tidak ada')


@pytest.mark.parametrize("thinking,extra", [("auto", {}), ("off", {"chat_template_kwargs": {"enable_thinking": False}}),
                                            ("on", {"chat_template_kwargs": {"enable_thinking": True}})])
async def test_openai_thinking_switch(thinking, extra):
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await LLMClient("https://llm.test/x", KEY, http=http, thinking=thinking).chat("m", "s", "u")
    assert seen == {"model": "m", "temperature": 0.2, "messages": [{"role": "system", "content": "s"},
                                                                   {"role": "user", "content": "u"}], **extra}


@pytest.mark.parametrize("thinking,seconds", [("auto", THINKING_TIMEOUT_S), ("on", THINKING_TIMEOUT_S), ("off", TIMEOUT_S)])
async def test_request_waits_longer_unless_thinking_is_off(thinking, seconds):
    """"auto" = bawaan model, dan model seperti Haiku 5.5 berpikir secara bawaan."""
    seen = {}

    def handler(req):
        seen["read"] = req.extensions["timeout"]["read"]
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await LLMClient("https://llm.test/x", KEY, http=http, thinking=thinking).chat("m", "s", "u")
    assert seen["read"] == seconds
    assert AnthropicClient("https://api.anthropic.com", KEY, thinking=thinking).timeout == seconds


# ---- Anthropic ------------------------------------------------------------------------------
def _msg(content, stop="end_turn"):
    return httpx2.Response(200, json={
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-x", "content": content,
        "stop_reason": stop, "stop_sequence": None,
        "usage": {"input_tokens": 5, "output_tokens": 7, "cache_read_input_tokens": 2, "cache_creation_input_tokens": 0}})


def _claude(handler, thinking="auto"):
    http = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return AnthropicClient("https://api.anthropic.com", KEY, http=http, thinking=thinking)


@pytest.mark.parametrize("thinking,extra", [("auto", {}), ("off", {"thinking": {"type": "disabled"}}),
                                            ("on", {"thinking": {"type": "adaptive"}})])
async def test_anthropic_request_and_result(thinking, extra):
    seen = {}

    def handler(req):
        seen.update(url=str(req.url), key=req.headers["authorization"], body=json.loads(req.content))
        return _msg([{"type": "thinking", "thinking": "", "signature": "s"}, {"type": "text", "text": "hi"}])
    res = await _claude(handler, thinking).chat("claude-x", "sys", "usr")
    assert (res.text, res.prompt_tokens, res.completion_tokens) == ("hi", 7, 7)
    assert seen["url"] == "https://api.anthropic.com/v1/messages" and seen["key"] == f"Bearer {KEY}"
    body = seen["body"]
    assert body.pop("max_tokens") >= 4000
    assert body == {"model": "claude-x", "system": "sys", "messages": [{"role": "user", "content": "usr"}], **extra}


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
async def test_anthropic_incomplete_answer_is_an_error(stop):
    with pytest.raises(LLMError, match=stop):
        await _claude(lambda r: _msg([{"type": "text", "text": '{"action": "LONG"}'}], stop)).chat("m", "s", "u")


async def test_anthropic_errors_do_not_leak_key_and_are_not_retried():
    calls = []

    def bad(req):
        calls.append(1)
        return httpx2.Response(500, json={"type": "error", "error": {"type": "api_error", "message": f"boom {KEY}"}})
    with pytest.raises(LLMError) as ei:
        await _claude(bad).chat("m", "s", "u")
    assert str(ei.value) == "LLM HTTP 500" and ei.value.detail == "boom ***" and len(calls) == 1

    def down(req):
        raise httpx2.ConnectError(f"no {KEY}")
    with pytest.raises(LLMError) as ei:
        await _claude(down).chat("m", "s", "u")
    assert KEY not in str(ei.value) + ei.value.detail


@pytest.mark.parametrize("resp", [
    dict(text="<html>login</html>", headers={"content-type": "text/html"}),
    dict(text="{rusak", headers={"content-type": "application/json"}),
    dict(json={"content": [{"type": "text", "text": "x"}], "stop_reason": "end_turn"}),
    dict(json={"content": None, "stop_reason": "end_turn", "usage": {"input_tokens": 1, "output_tokens": 1}})])
async def test_malformed_anthropic_answers_become_llm_error(resp):
    with pytest.raises(LLMError):
        await _claude(lambda r: httpx2.Response(200, **resp)).chat("m", "s", "u")


@pytest.mark.parametrize("cls", [LLMClient, AnthropicClient])
async def test_unusable_url_becomes_llm_error(cls):
    with pytest.raises(LLMError):
        await cls("https://\u2603.com", KEY).chat("m", "s", "u")
