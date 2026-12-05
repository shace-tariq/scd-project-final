"""Small client for OpenAI-compatible chat APIs (hosted model, llama.cpp server, Ollama).

`chat_json` asks for JSON, validates it against a Pydantic model, retries once on invalid
output and raises `LLMError` after that, so the caller can fall back and log it.
`RecordedLLM` replays stored responses so agent logic is tested without any model.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    pass


class LLMUnavailable(LLMError):
    pass


@dataclass
class Usage:
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    model: str = ""
    retries: int = 0


class ChatModel(Protocol):
    name: str

    def complete(
        self, system: str, user: str, *, max_tokens: int = 600, temperature: float = 0.0
    ) -> tuple[str, Usage]: ...


_JSON_RE = re.compile(r"\{.*\}", re.DOTALL)


def extract_json(text: str) -> Any:
    """Parse the first JSON object in a reply (models sometimes wrap it in prose or code fences)."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("\n") + 1 :] if "\n" in text else text
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = _JSON_RE.search(text)
        if not m:
            raise
        return json.loads(m.group(0))


@dataclass
class OpenAICompatible:
    """Any server that speaks POST /v1/chat/completions."""

    base_url: str
    model: str
    api_key: str = ""
    price_in_per_1k: float = 0.0
    price_out_per_1k: float = 0.0
    timeout_s: float = 60.0
    name: str = ""
    extra_body: dict[str, Any] = field(default_factory=dict)  # e.g. {"reasoning_effort": "low"} for gpt-oss
    min_max_tokens: int = 0  # reasoning models spend tokens before the answer; raise small max_tokens to this

    def __post_init__(self) -> None:
        self.base_url = self.base_url.rstrip("/")
        if not self.name:
            self.name = self.model

    def complete(self, system: str, user: str, *, max_tokens: int = 600, temperature: float = 0.0) -> tuple[str, Usage]:
        headers = {"content-type": "application/json"}
        if self.api_key:
            headers["authorization"] = f"Bearer {self.api_key}"
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max(max_tokens, self.min_max_tokens),
            "temperature": temperature,
            **self.extra_body,
        }
        url = self.base_url + ("/chat/completions" if self.base_url.endswith("/v1") else "/v1/chat/completions")
        started = time.perf_counter()
        try:
            for attempt in range(3):  # parallel scorers hit the provider's rate limit: wait and retry on 429
                r = httpx.post(url, json=body, headers=headers, timeout=self.timeout_s)
                if r.status_code != 429 or attempt == 2:
                    break
                try:
                    wait = float(r.headers.get("retry-after", "0"))
                except ValueError:
                    wait = 0.0
                time.sleep(min(max(wait, 2.0 * (attempt + 1)), 10.0))
            r.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMUnavailable(f"{self.name}: {exc}") from exc
        data = r.json()
        text = data["choices"][0]["message"]["content"] or ""
        u = data.get("usage") or {}
        tin, tout = int(u.get("prompt_tokens", 0)), int(u.get("completion_tokens", 0))
        usage = Usage(
            tokens_in=tin,
            tokens_out=tout,
            cost_usd=tin / 1000 * self.price_in_per_1k + tout / 1000 * self.price_out_per_1k,
            latency_ms=int((time.perf_counter() - started) * 1000),
            model=self.name,
        )
        return text, usage


@dataclass
class RecordedLLM:
    """Replays stored replies keyed by a hash of (system, user). Unknown prompts use `default`.

    Record file format: one JSON object per line: {"key": "...", "reply": "..."}.
    """

    replies: dict[str, str] = field(default_factory=dict)
    default: str | None = None
    queue: list[str] = field(default_factory=list)
    name: str = "recorded"
    calls: int = 0

    @staticmethod
    def key(system: str, user: str) -> str:
        return hashlib.sha256((system + "\x00" + user).encode()).hexdigest()[:16]

    @classmethod
    def from_file(cls, path: str | Path) -> RecordedLLM:
        replies = {}
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                replies[obj["key"]] = obj["reply"]
        return cls(replies=replies)

    def complete(self, system: str, user: str, *, max_tokens: int = 600, temperature: float = 0.0) -> tuple[str, Usage]:
        self.calls += 1
        reply: str | None
        if self.queue:
            reply = self.queue.pop(0)
        else:
            reply = self.replies.get(self.key(system, user), self.default)
        if reply is None:
            raise LLMUnavailable("no recorded reply")
        if reply == "__TIMEOUT__":
            raise LLMUnavailable("recorded timeout")
        return reply, Usage(tokens_in=len(user) // 4, tokens_out=len(reply) // 4, model=self.name)


def chat_json(model: ChatModel, system: str, user: str, schema: type[T], *, max_tokens: int = 600) -> tuple[T, Usage]:
    """Ask for JSON matching `schema`. One retry on invalid output, then LLMError."""
    total = Usage(model=model.name)
    prompt = user
    for attempt in range(2):
        text, usage = model.complete(system, prompt, max_tokens=max_tokens)
        total.tokens_in += usage.tokens_in
        total.tokens_out += usage.tokens_out
        total.cost_usd += usage.cost_usd
        total.latency_ms += usage.latency_ms
        total.retries = attempt
        try:
            return schema.model_validate(extract_json(text)), total
        except (json.JSONDecodeError, ValidationError, TypeError) as exc:
            prompt = (
                user
                + f"\n\nYour previous reply was not valid JSON for the schema ({type(exc).__name__}). Reply with the JSON object only."
            )
    raise LLMError(f"invalid JSON from {model.name} after retry")


def hosted_from_env(prefix: str = "LLM") -> OpenAICompatible | None:
    """Hosted model from LLM_BASE_URL / LLM_API_KEY / LLM_MODEL; None when not configured."""
    base = os.environ.get(f"{prefix}_BASE_URL")
    model = os.environ.get(f"{prefix}_MODEL")
    if not base or not model:
        return None
    return OpenAICompatible(
        base_url=base,
        model=model,
        api_key=os.environ.get(f"{prefix}_API_KEY", ""),
        price_in_per_1k=float(os.environ.get(f"{prefix}_PRICE_IN_PER_1K", "0.00015")),
        price_out_per_1k=float(os.environ.get(f"{prefix}_PRICE_OUT_PER_1K", "0.0006")),
        name=f"hosted:{model}",
        extra_body=json.loads(os.environ.get(f"{prefix}_EXTRA_BODY") or "{}"),
        min_max_tokens=int(os.environ.get(f"{prefix}_MIN_MAX_TOKENS", "0")),
    )
