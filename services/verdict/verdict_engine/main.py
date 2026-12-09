"""M11 Verdict Engine HTTP service: POST /verdict, POST /whatif, GET /config, /health, /ready, /metrics."""

from __future__ import annotations

import time

from fastapi import FastAPI, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

from idea_common.schemas import Verdict

from .config import get_config
from .engine import VerdictRequest, WhatIfRequest, apply_whatif, evaluate

app = FastAPI(title="verdict-engine", version="1.0.0")

VERDICTS = Counter("verdicts_total", "Verdicts produced", ["verdict", "stability"])
LATENCY = Histogram("verdict_latency_seconds", "Time to compute a verdict")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready")
def ready() -> dict[str, str]:
    try:
        cfg = get_config()
    except Exception as exc:  # config missing or invalid -> not ready
        raise HTTPException(status_code=503, detail=f"config not loaded: {exc}") from exc
    return {"status": "ready", "config_version": cfg.config_version}


@app.get("/config")
def config() -> dict[str, object]:
    return get_config().model_dump(mode="json")


def _record(v: Verdict, started: float) -> Verdict:
    LATENCY.observe(time.perf_counter() - started)
    VERDICTS.labels(v.verdict.value, v.stability.value).inc()
    return v


@app.post("/verdict", response_model=Verdict)
def verdict(req: VerdictRequest) -> Verdict:
    started = time.perf_counter()
    try:
        return _record(evaluate(req, get_config()), started)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/whatif", response_model=Verdict)
def whatif(req: WhatIfRequest) -> Verdict:
    started = time.perf_counter()
    try:
        return _record(apply_whatif(req, get_config()), started)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
