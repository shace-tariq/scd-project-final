"""M5 Tool Layer HTTP service: POST /fetch, GET /stats. The only pod allowed to reach the internet."""

from __future__ import annotations

import os

from fastapi import HTTPException
from prometheus_client import Counter

from idea_common.service import create_app

from .core import FetchError, FetchRequest, FetchResponse, MemoryCache, RedisCache, ToolLayer, load_config

BLOCKED = Counter("tool_blocked_total", "Requests refused by the tool layer", ["reason"])
INJECTIONS = Counter("injections_blocked_total", "Text fragments addressed to models that were removed", ["source"])
FETCHES = Counter("tool_fetches_total", "Fetches", ["source", "cache_hit"])

_redis = os.environ.get("REDIS_URL")
layer = ToolLayer(load_config(), cache=RedisCache(_redis) if _redis else MemoryCache())
app = create_app("tools")


@app.post("/fetch", response_model=FetchResponse)
def fetch(req: FetchRequest) -> FetchResponse:
    try:
        resp = layer.fetch(req)
    except FetchError as exc:
        BLOCKED.labels(
            "domain" if "allow-list" in exc.reason else "robots" if "robots" in exc.reason else "upstream"
        ).inc()
        raise HTTPException(exc.status, exc.reason) from exc
    FETCHES.labels(req.source, str(resp.cache_hit).lower()).inc()
    if resp.injections_blocked:
        INJECTIONS.labels(req.source).inc(resp.injections_blocked)
    return resp


@app.get("/stats")
def stats() -> dict[str, int]:
    return layer.stats


@app.get("/allow-list")
def allow_list() -> dict[str, object]:
    return {"domains": {d: r.rate for d, r in layer.cfg.domains.items()}}


# ---------------------------------------------------------------- LLM egress
# Hosted-model calls also leave the cluster through M5, so the NetworkPolicy can keep every other pod
# offline and the provider API key lives only in this pod's Secret. Other services set
# LLM_BASE_URL=http://tools:8000/llm/v1 and send no key.

LLM_CALLS = Counter("llm_proxy_calls_total", "Hosted LLM calls proxied", ["status"])
MAX_TOKENS_CAP = int(os.environ.get("LLM_MAX_TOKENS_CAP", "1200"))


@app.post("/llm/v1/chat/completions")
def llm_proxy(body: dict[str, object]) -> dict[str, object]:
    import httpx

    base = os.environ.get("UPSTREAM_LLM_BASE_URL", "").rstrip("/")
    key = os.environ.get("UPSTREAM_LLM_API_KEY", "")
    if not base or not key:
        LLM_CALLS.labels("not_configured").inc()
        raise HTTPException(503, "hosted LLM not configured")
    allowed = [m for m in os.environ.get("UPSTREAM_LLM_MODELS", "").split(",") if m]
    if allowed and body.get("model") not in allowed:
        LLM_CALLS.labels("model_refused").inc()
        raise HTTPException(403, "model not on the allow-list")
    try:
        body["max_tokens"] = min(int(str(body.get("max_tokens") or MAX_TOKENS_CAP)), MAX_TOKENS_CAP)
    except ValueError:
        raise HTTPException(422, "max_tokens must be a number") from None
    url = base + ("/chat/completions" if base.endswith("/v1") else "/v1/chat/completions")
    try:
        r = httpx.post(url, json=body, headers={"authorization": f"Bearer {key}"}, timeout=60)
    except httpx.HTTPError as exc:
        LLM_CALLS.labels("error").inc()
        raise HTTPException(502, f"upstream LLM unreachable: {type(exc).__name__}") from exc
    LLM_CALLS.labels(str(r.status_code)).inc()
    if r.status_code >= 400:
        raise HTTPException(r.status_code if r.status_code < 500 else 502, "upstream LLM error")
    data: dict[str, object] = r.json()
    return data
