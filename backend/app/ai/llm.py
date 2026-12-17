"""Thin LLM provider layer: one interface, three providers, no vendor SDKs.

    client = LLMClient.from_env(on_usage=...)
    data = client.complete_json(system, messages, node="understand")

* Groq and OpenAI speak the OpenAI chat-completions format; Anthropic has its own.
* JSON-only responses (provider JSON mode where available, plus a tolerant parser).
* Retries with exponential backoff on 429 / 5xx / network errors; honours Retry-After.
* Every call reports tokens, estimated cost and latency through `on_usage`
  (stored in app.llm_usage -> "LLM cost per successful extract").
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

log = logging.getLogger("dataport.llm")

PROVIDERS = {
    "groq": {"url": "https://api.groq.com/openai/v1/chat/completions", "key_env": "GROQ_API_KEY",
             "default_model": "openai/gpt-oss-120b", "style": "openai"},
    "openai": {"url": "https://api.openai.com/v1/chat/completions", "key_env": "OPENAI_API_KEY",
               "default_model": None, "style": "openai"},
    "anthropic": {"url": "https://api.anthropic.com/v1/messages", "key_env": "ANTHROPIC_API_KEY",
                  "default_model": "claude-haiku-5-5", "style": "anthropic"},
}

# USD per 1M tokens (input, output). Estimates for the cost metric; override with LLM_PRICE_IN/OUT.
PRICES = {
    "openai/gpt-oss-120b": (0.15, 0.60),
    "openai/gpt-oss-20b": (0.075, 0.30),
}

_RETRY_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}
MAX_RATE_LIMIT_WAIT_S = 65      # per-minute limits: wait them out; anything longer is a daily quota


class LLMError(Exception):
    def __init__(self, message: str, rate_limited: bool = False):
        super().__init__(message)
        self.rate_limited = rate_limited     # provider quota (e.g. Groq tokens per day): retrying now won't help


@dataclass(frozen=True)
class Usage:
    node: str
    provider: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    latency_ms: int


def parse_json(text: str) -> dict:
    """Tolerant JSON extraction: strips code fences / prose around the outermost object."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        start, end = t.find("{"), t.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(t[start:end + 1])
            except json.JSONDecodeError:
                pass
    raise LLMError(f"model did not return valid JSON: {text[:200]!r}")


class LLMClient:
    def __init__(self, provider: str, model: str, api_key: str, *, timeout: float = 45.0,
                 max_retries: int = 3, on_usage: Callable[[Usage], None] | None = None,
                 price: tuple[float, float] | None = None, transport: Callable[..., dict] | None = None):
        if provider not in PROVIDERS:
            raise ValueError(f"unknown LLM provider '{provider}' (use one of {', '.join(PROVIDERS)})")
        self.provider, self.model, self.api_key = provider, model, api_key
        self.timeout, self.max_retries = timeout, max_retries
        self.on_usage = on_usage
        self.price = price or PRICES.get(model, (0.0, 0.0))
        self._transport = transport or self._http_post

    @classmethod
    def from_env(cls, on_usage: Callable[[Usage], None] | None = None) -> "LLMClient":
        provider = os.getenv("LLM_PROVIDER", "groq").lower()
        cfg = PROVIDERS.get(provider)
        if cfg is None:
            raise RuntimeError(f"LLM_PROVIDER must be one of {', '.join(PROVIDERS)}")
        key = os.getenv("LLM_API_KEY") or os.getenv(cfg["key_env"])
        if not key:
            raise RuntimeError(f"Set {cfg['key_env']} (or LLM_API_KEY) in .env to use the assistant")
        model = os.getenv("LLM_MODEL") or cfg["default_model"]
        if not model:
            raise RuntimeError(f"Set LLM_MODEL in .env for provider '{provider}'")
        price = None
        if os.getenv("LLM_PRICE_IN") and os.getenv("LLM_PRICE_OUT"):
            price = (float(os.environ["LLM_PRICE_IN"]), float(os.environ["LLM_PRICE_OUT"]))
        return cls(provider, model, key, timeout=float(os.getenv("LLM_TIMEOUT", "45")), on_usage=on_usage, price=price)

    # ------------------------------------------------------------ transport
    def _http_post(self, url: str, headers: dict, body: dict) -> dict:
        # Explicit User-Agent: Cloudflare in front of some providers (Groq) rejects
        # Python's default "Python-urllib/x.y" with error 1010.
        headers = {"User-Agent": "DataPort/0.4 (python)", "Accept": "application/json", **headers}
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode())

    def _post_with_retries(self, url: str, headers: dict, body: dict) -> dict:
        delay = 1.0
        for attempt in range(self.max_retries + 1):
            try:
                return self._transport(url, headers, body)
            except urllib.error.HTTPError as e:
                detail = e.read().decode(errors="replace")[:300] if hasattr(e, "read") else ""
                if e.code not in _RETRY_STATUS or attempt == self.max_retries:
                    raise LLMError(f"{self.provider} HTTP {e.code}: {detail}") from None
                retry_after = e.headers.get("Retry-After") if e.headers else None
                wait = float(retry_after) if retry_after and retry_after.replace(".", "").isdigit() else delay
                if e.code == 429 and wait > MAX_RATE_LIMIT_WAIT_S:
                    # a per-day quota: waiting won't help this request; say so clearly
                    raise LLMError(f"{self.provider} daily limit reached; try again in {wait / 60:.0f} min "
                                   f"(HTTP 429: {detail[:160]})", rate_limited=True) from None
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt == self.max_retries:
                    raise LLMError(f"{self.provider} unreachable: {e}") from None
                wait = delay
            log.warning("LLM call failed (attempt %d), retrying in %.1fs", attempt + 1, wait)
            time.sleep(min(wait, MAX_RATE_LIMIT_WAIT_S) + 0.5)     # honour Retry-After (per-minute limits)
            delay *= 2
        raise LLMError("unreachable")

    # ------------------------------------------------------------ public
    def complete_json(self, system: str, messages: list[dict[str, str]], *, node: str,
                      max_tokens: int = 2000) -> dict[str, Any]:
        cfg = PROVIDERS[self.provider]
        started = time.perf_counter()
        if cfg["style"] == "openai":
            body: dict[str, Any] = {
                "model": self.model,
                "messages": [{"role": "system", "content": system}, *messages],
                "response_format": {"type": "json_object"},
                "max_completion_tokens": max_tokens,
            }
            if self.provider == "groq":
                body["temperature"] = 0
                if self.model.startswith("openai/gpt-oss"):
                    body["reasoning_effort"] = "low"     # fast + cheap; the task is structured extraction
            headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
            data = self._post_with_retries(cfg["url"], headers, body)
            text = data["choices"][0]["message"].get("content") or ""
            usage = data.get("usage", {})
            p_tok, c_tok = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
        else:
            body = {"model": self.model, "max_tokens": max_tokens, "temperature": 0,
                    "system": system + "\n\nRespond with a single JSON object and nothing else.",
                    "messages": messages}
            headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                       "content-type": "application/json"}
            data = self._post_with_retries(cfg["url"], headers, body)
            text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
            usage = data.get("usage", {})
            p_tok, c_tok = usage.get("input_tokens", 0), usage.get("output_tokens", 0)

        latency = int((time.perf_counter() - started) * 1000)
        cost = (p_tok * self.price[0] + c_tok * self.price[1]) / 1_000_000
        if self.on_usage:
            try:
                self.on_usage(Usage(node, self.provider, self.model, p_tok, c_tok, cost, latency))
            except Exception:  # usage accounting must never break the request
                log.exception("failed to record LLM usage")
        return parse_json(text)
