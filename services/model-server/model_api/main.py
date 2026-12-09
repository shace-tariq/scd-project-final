"""M10 model server API: POST /score, /health, /ready, plus an OpenAI-compatible passthrough.

Runs next to llama.cpp (same pod, LLAMA_URL=http://localhost:8080) that serves the fine-tuned GGUF.
/score builds the exact prompt the model was trained on, validates the reply against the schema and
retries once; if it is still invalid it answers 502 so the scorer (M10) falls back to the hosted model
and logs the fallback.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

import httpx
from fastapi import HTTPException
from prometheus_client import Counter, Histogram
from pydantic import ValidationError

from idea_common.service import create_app
from scorer_service.scoring import ModelReply, ScoreRequest, build_user_prompt, system_prompt

LLAMA = os.environ.get("LLAMA_URL", "http://localhost:8080").rstrip("/")
MODEL = os.environ.get("MODEL_NAME", "scorer-lora")
INVALID = Counter("model_invalid_outputs_total", "Replies that failed the schema", ["attempt"])
LAT = Histogram("model_score_seconds", "Time per /score")


def _ready() -> bool | str:
    try:
        r = httpx.get(LLAMA + "/health", timeout=3)
    except httpx.HTTPError as exc:
        return f"llama.cpp unreachable: {exc}"
    return True if r.status_code == 200 else f"llama.cpp {r.status_code}"


app = create_app("model-server", _ready)


def _chat(body: dict[str, Any]) -> dict[str, Any]:
    try:
        r = httpx.post(
            LLAMA + "/v1/chat/completions", json=body, timeout=float(os.environ.get("LLAMA_TIMEOUT_S", "90"))
        )
        r.raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(503, f"model unavailable: {exc}") from exc
    return r.json()  # type: ignore[no-any-return]


@app.post("/v1/chat/completions")
def chat(body: dict[str, Any]) -> dict[str, Any]:
    return _chat({**body, "model": MODEL})


def parse_reply(text: str, allowed: set[str]) -> ModelReply:
    t = text.strip()
    s, e = t.find("{"), t.rfind("}")
    if s < 0 or e < 0:
        raise ValueError("no JSON object")
    reply = ModelReply.model_validate(json.loads(t[s : e + 1]))
    bad = [i for i in reply.evidence_ids if i not in allowed]
    if bad:
        raise ValueError(f"unknown evidence ids {bad}")
    if not reply.abstain and not reply.evidence_ids:
        raise ValueError("score without evidence ids")
    return reply


@app.post("/score")
def score(req: ScoreRequest) -> dict[str, Any]:
    started = time.perf_counter()
    allowed = {e.evidence_id for e in req.evidence}
    body = {
        "model": MODEL,
        "temperature": 0,
        "max_tokens": 300,
        "messages": [
            {"role": "system", "content": system_prompt(req.dimension)},
            {"role": "user", "content": build_user_prompt(req)},
        ],
    }
    last = ""
    for attempt in (1, 2):
        d = _chat(body)
        text = d["choices"][0]["message"]["content"] or ""
        try:
            reply = parse_reply(text, allowed)
        except (ValueError, ValidationError, json.JSONDecodeError) as exc:
            INVALID.labels(str(attempt)).inc()
            last = str(exc)[:200]
            continue
        LAT.observe(time.perf_counter() - started)
        return {"reply": reply.model_dump(), "model": MODEL, "attempts": attempt, "usage": d.get("usage", {})}
    raise HTTPException(502, f"invalid model output after retry: {last}")
