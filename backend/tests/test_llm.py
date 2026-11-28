"""LLM client: provider formats, JSON parsing, retries and cost accounting (no network)."""
import io
import urllib.error

import pytest

from app.ai.llm import LLMClient, LLMError, parse_json


def openai_reply(content, p=1000, c=200):
    return {"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": p, "completion_tokens": c}}


def test_openai_style_request_and_usage():
    seen, usages = {}, []

    def transport(url, headers, body):
        seen.update(url=url, headers=headers, body=body)
        return openai_reply('{"action": "build"}')

    client = LLMClient("groq", "openai/gpt-oss-120b", "k", transport=transport, on_usage=usages.append)
    out = client.complete_json("sys", [{"role": "user", "content": "hi"}], node="understand")
    assert out == {"action": "build"}
    assert seen["url"].startswith("https://api.groq.com/")
    assert seen["headers"]["Authorization"] == "Bearer k"
    assert seen["body"]["response_format"] == {"type": "json_object"}
    assert seen["body"]["messages"][0] == {"role": "system", "content": "sys"}
    assert seen["body"]["reasoning_effort"] == "low"
    u = usages[0]
    assert (u.node, u.prompt_tokens, u.completion_tokens) == ("understand", 1000, 200)
    assert u.cost_usd == pytest.approx((1000 * 0.15 + 200 * 0.60) / 1e6)


def test_anthropic_style():
    def transport(url, headers, body):
        assert url.endswith("/v1/messages") and headers["x-api-key"] == "k" and "system" in body
        return {"content": [{"type": "text", "text": '{"ok": true}'}], "usage": {"input_tokens": 10, "output_tokens": 5}}

    assert LLMClient("anthropic", "claude-haiku-5-5", "k", transport=transport).complete_json(
        "s", [{"role": "user", "content": "x"}], node="n") == {"ok": True}


@pytest.mark.parametrize("text", ['```json\n{"a": 1}\n```', 'Here you go: {"a": 1} hope it helps', '{"a": 1}'])
def test_parse_json_tolerant(text):
    assert parse_json(text) == {"a": 1}


def test_parse_json_garbage():
    with pytest.raises(LLMError):
        parse_json("no json here")


def test_retries_on_429_then_succeeds(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = {"n": 0}

    def transport(url, headers, body):
        calls["n"] += 1
        if calls["n"] < 3:
            raise urllib.error.HTTPError(url, 429, "rate limited", {}, io.BytesIO(b"slow down"))
        return openai_reply('{"ok": 1}')

    assert LLMClient("groq", "m", "k", transport=transport).complete_json("s", [], node="n") == {"ok": 1}
    assert calls["n"] == 3


def test_no_retry_on_401(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)

    def transport(url, headers, body):
        raise urllib.error.HTTPError(url, 401, "unauthorized", {}, io.BytesIO(b"bad key"))

    with pytest.raises(LLMError, match="401"):
        LLMClient("groq", "m", "k", transport=transport).complete_json("s", [], node="n")


def test_usage_callback_failure_does_not_break_call():
    def boom(_):
        raise RuntimeError("db down")

    client = LLMClient("groq", "m", "k", transport=lambda *a: openai_reply('{"x": 1}'), on_usage=boom)
    assert client.complete_json("s", [], node="n") == {"x": 1}
