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


def test_daily_quota_fails_fast_without_retrying(monkeypatch):
    """Groq's tokens-per-day limit answers 429 with Retry-After ~30 min: retrying now only wastes time."""
    sleeps = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    calls = []

    def transport(url, headers, body):
        calls.append(1)
        raise urllib.error.HTTPError(url, 429, "rate limited", {"Retry-After": "1745"},
                                     io.BytesIO(b'{"error":{"message":"tokens per day (TPD): Limit 200000"}}'))

    c = LLMClient("groq", "m", "k", transport=transport)
    with pytest.raises(LLMError) as e:
        c.complete_json("s", [{"role": "user", "content": "q"}], node="understand")
    assert e.value.rate_limited and "daily limit" in str(e.value) and len(calls) == 1 and sleeps == []


def test_per_minute_limit_waits_the_full_retry_after(monkeypatch):
    sleeps = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    n = {"i": 0}

    def transport(url, headers, body):
        n["i"] += 1
        if n["i"] == 1:
            raise urllib.error.HTTPError(url, 429, "rate limited", {"Retry-After": "31"}, io.BytesIO(b"tpm"))
        return {"choices": [{"message": {"content": '{"ok": true}'}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

    c = LLMClient("groq", "m", "k", transport=transport)
    assert c.complete_json("s", [{"role": "user", "content": "q"}], node="understand") == {"ok": True}
    assert sleeps and sleeps[0] >= 31
