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
