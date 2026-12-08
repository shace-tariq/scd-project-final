"""M5 Tool Layer logic: allow-list, per-domain rate limit, robots.txt, cache, back-off, sanitiser."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.robotparser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx
import yaml
from pydantic import BaseModel, Field

from idea_common.sanitize import sanitize

TEXT_KEYS = {
    "title",
    "story_text",
    "comment_text",
    "text",
    "description",
    "selftext",
    "body",
    "summary",
    "tagline",
    "name",
    "full_name",
}


class DomainRule(BaseModel):
    rate: float = 1.0


class ToolsConfig(BaseModel):
    user_agent: str
    cache_ttl_s: int = 21600
    max_body_bytes: int = 2_000_000
    timeout_s: float = 20
    max_retries: int = 3
    domains: dict[str, DomainRule]
    api_domains: list[str] = Field(default_factory=list)


def load_config(path: str | None = None) -> ToolsConfig:
    p = Path(path or os.environ.get("TOOLS_CONFIG") or _find("config/tools.yaml"))
    return ToolsConfig.model_validate(yaml.safe_load(p.read_text(encoding="utf-8")))


def _find(rel: str) -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / rel).exists():
            return parent / rel
    return Path("/app") / rel


class FetchRequest(BaseModel):
    url: str
    source: str = "unknown"
    headers: dict[str, str] = Field(default_factory=dict)
    run_id: str | None = None


class FetchResponse(BaseModel):
    url: str
    status: int
    content_type: str
    body: Any
    cache_hit: bool = False
    injections_blocked: int = 0
    flagged: list[str] = Field(default_factory=list)
    fetched_at: float


class FetchError(Exception):
    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


class Cache(Protocol):
    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str, ttl_s: int) -> None: ...


@dataclass
class MemoryCache:
    data: dict[str, tuple[float, str]] = field(default_factory=dict)

    def get(self, key: str) -> str | None:
        hit = self.data.get(key)
        if hit is None or hit[0] < time.time():
            return None
        return hit[1]

    def set(self, key: str, value: str, ttl_s: int) -> None:
        self.data[key] = (time.time() + ttl_s, value)


class RedisCache:
    def __init__(self, url: str) -> None:
        import redis

        self.r = redis.Redis.from_url(url, socket_timeout=2)

    def get(self, key: str) -> str | None:
        try:
            v = self.r.get(key)
        except Exception:
            return None
        return v.decode() if isinstance(v, bytes) else None

    def set(self, key: str, value: str, ttl_s: int) -> None:
        try:
            self.r.setex(key, ttl_s, value)
        except Exception:
            pass


@dataclass
class RateLimiter:
    """Token bucket per domain; `acquire` sleeps until a token is free."""

    rates: dict[str, float]
    _next: dict[str, float] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def wait_time(self, domain: str, now: float) -> float:
        with self._lock:
            interval = 1.0 / max(self.rates.get(domain, 1.0), 1e-6)
            start = max(now, self._next.get(domain, 0.0))
            self._next[domain] = start + interval
            return start - now

    def acquire(self, domain: str) -> float:
        delay = self.wait_time(domain, time.monotonic())
        if delay > 0:
            time.sleep(delay)
        return delay


def sanitize_body(body: Any, flagged: list[str]) -> Any:
    """Walk JSON and sanitise every text field a model might later read."""
    if isinstance(body, dict):
        out = {}
        for k, v in body.items():
            if isinstance(v, str) and k in TEXT_KEYS:
                res = sanitize(v)
                flagged.extend(res.flagged)
                out[k] = res.text
            else:
                out[k] = sanitize_body(v, flagged)
        return out
    if isinstance(body, list):
        return [sanitize_body(x, flagged) for x in body]
    return body


@dataclass
class ToolLayer:
    cfg: ToolsConfig
    cache: Cache = field(default_factory=MemoryCache)
    transport: httpx.BaseTransport | None = None
    stats: dict[str, int] = field(
        default_factory=lambda: {
            "fetches": 0,
            "cache_hits": 0,
            "blocked_domain": 0,
            "blocked_robots": 0,
            "injections_blocked": 0,
            "errors": 0,
        }
    )
    _robots: dict[str, urllib.robotparser.RobotFileParser | None] = field(default_factory=dict)
    limiter: RateLimiter = field(init=False)

    def __post_init__(self) -> None:
        self.limiter = RateLimiter({d: r.rate for d, r in self.cfg.domains.items()})

    def _client(self) -> httpx.Client:
        return httpx.Client(
            transport=self.transport,
            timeout=self.cfg.timeout_s,
            headers={"user-agent": self.cfg.user_agent},
            follow_redirects=False,
        )

    def _robots_allows(self, url: str, domain: str) -> bool:
        if domain in self.cfg.api_domains:
            return True
        if domain not in self._robots:
            rp: urllib.robotparser.RobotFileParser | None = urllib.robotparser.RobotFileParser()
            try:
                with self._client() as c:
                    r = c.get(f"https://{domain}/robots.txt")
                if r.status_code >= 400:
                    rp = None  # no robots.txt: allowed
                else:
                    assert rp is not None
                    rp.parse(r.text.splitlines())
            except httpx.HTTPError:
                rp = None
            self._robots[domain] = rp
        parser = self._robots[domain]
        return True if parser is None else parser.can_fetch(self.cfg.user_agent, url)

    def fetch(self, req: FetchRequest) -> FetchResponse:
        parsed = urlparse(req.url)
        domain = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or domain not in self.cfg.domains:
            self.stats["blocked_domain"] += 1
            raise FetchError(403, f"domain not on allow-list: {domain or req.url}")
        key = "fetch:" + hashlib.sha256(req.url.encode()).hexdigest()
        cached = self.cache.get(key)
        if cached is not None:
            self.stats["cache_hits"] += 1
            data = json.loads(cached)
            data["cache_hit"] = True
            return FetchResponse.model_validate(data)
        if not self._robots_allows(req.url, domain):
            self.stats["blocked_robots"] += 1
            raise FetchError(403, f"robots.txt disallows {req.url}")

        headers = {k: v for k, v in req.headers.items() if k.lower() in {"accept", "authorization"}}
        last_status, last_reason = 502, "no attempt"
        for attempt in range(self.cfg.max_retries + 1):
            self.limiter.acquire(domain)
            try:
                with self._client() as c:
                    r = c.get(req.url, headers=headers)
            except httpx.HTTPError as exc:
                last_status, last_reason = 504, f"network error: {exc}"
                time.sleep(min(8.0, 0.5 * 2**attempt))
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                last_status, last_reason = r.status_code, f"upstream {r.status_code}"
                retry_after = r.headers.get("retry-after", "")
                time.sleep(float(retry_after) if retry_after.isdigit() else min(8.0, 0.5 * 2**attempt))
                continue
            if r.status_code >= 400:
                self.stats["errors"] += 1
                raise FetchError(r.status_code, f"upstream {r.status_code}")
            if len(r.content) > self.cfg.max_body_bytes:
                raise FetchError(413, "response too large")
            ctype = r.headers.get("content-type", "")
            flagged: list[str] = []
            if "json" in ctype:
                body = sanitize_body(r.json(), flagged)
            else:
                res = sanitize(r.text)
                flagged.extend(res.flagged)
                body = res.text
            self.stats["fetches"] += 1
            self.stats["injections_blocked"] += len(flagged)
            resp = FetchResponse(
                url=req.url,
                status=r.status_code,
                content_type=ctype,
                body=body,
                injections_blocked=len(flagged),
                flagged=flagged,
                fetched_at=time.time(),
            )
            self.cache.set(key, resp.model_dump_json(), self.cfg.cache_ttl_s)
            return resp
        self.stats["errors"] += 1
        raise FetchError(last_status, last_reason)
