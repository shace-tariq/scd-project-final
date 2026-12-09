"""Helpers every FastAPI service uses: JSON logging, /health, /ready, /metrics and a retrying HTTP client."""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

REQUESTS = Counter("http_requests_total", "HTTP requests", ["service", "path", "status"])
LATENCY = Histogram("http_request_seconds", "HTTP latency", ["service", "path"])


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def create_app(name: str, ready_check: Callable[[], bool | str] | None = None) -> FastAPI:
    """FastAPI app with the probes and metrics every module must expose (Guide Section 3)."""
    logging.basicConfig(
        level=env("LOG_LEVEL", "INFO"), format='{"svc":"%(name)s","lvl":"%(levelname)s","msg":"%(message)s"}'
    )
    app = FastAPI(title=name)

    @app.middleware("http")
    async def _metrics(request: Any, call_next: Any) -> Any:
        started = time.perf_counter()
        response = await call_next(request)
        route = request.scope.get("route")
        path = getattr(route, "path", "unmatched")
        REQUESTS.labels(name, path, str(response.status_code)).inc()
        LATENCY.labels(name, path).observe(time.perf_counter() - started)
        return response

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": name}

    @app.get("/ready")
    def ready() -> dict[str, str]:
        if ready_check is not None:
            try:
                result = ready_check()
            except Exception as exc:
                raise HTTPException(503, f"not ready: {exc}") from exc
            if result is not True:
                raise HTTPException(503, f"not ready: {result}")
        return {"status": "ready", "service": name}

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


class ServiceClient:
    """Calls another service with a timeout and bounded retries on connection errors and 5xx."""

    def __init__(self, base_url: str, timeout_s: float = 30.0, retries: int = 2, backoff_s: float = 0.5) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.retries = retries
        self.backoff_s = backoff_s

    def request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                r = httpx.request(method, self.base_url + path, timeout=kw.pop("timeout", self.timeout_s), **kw)
                if r.status_code >= 500 and attempt < self.retries:
                    last = httpx.HTTPStatusError(f"{r.status_code}", request=r.request, response=r)
                else:
                    if r.status_code >= 400:  # keep the callee's error detail in the message the run shows
                        raise httpx.HTTPStatusError(
                            f"{r.status_code} from {self.base_url}{path}: {r.text[:300]}", request=r.request, response=r
                        )
                    return r
            except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
                last = exc
            time.sleep(self.backoff_s * (2**attempt))
        assert last is not None
        raise last

    def get(self, path: str, **kw: Any) -> Any:
        return self.request("GET", path, **kw).json()

    def post(self, path: str, json: Any = None, **kw: Any) -> Any:
        return self.request("POST", path, json=json, **kw).json()
