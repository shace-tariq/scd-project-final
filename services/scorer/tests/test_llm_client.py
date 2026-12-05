"""Hosted client settings for reasoning models (gpt-oss on Groq)."""

from __future__ import annotations

import json

import httpx
import respx

from idea_common.llm import hosted_from_env


@respx.mock
def test_extra_body_and_min_tokens_from_env(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("LLM_BASE_URL", "http://tools:8000/llm/v1")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("LLM_EXTRA_BODY", '{"reasoning_effort": "low", "include_reasoning": false}')
    monkeypatch.setenv("LLM_MIN_MAX_TOKENS", "1500")
    route = respx.post("http://tools:8000/llm/v1/chat/completions").mock(
        return_value=httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {}})
    )
    m = hosted_from_env()
    assert m is not None
    m.complete("s", "u", max_tokens=300)
    sent = json.loads(route.calls[0].request.content)
    assert sent["max_tokens"] == 1500 and sent["reasoning_effort"] == "low" and sent["include_reasoning"] is False
