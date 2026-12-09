"""Fixed-window rate limit per user and route group. Redis when REDIS_URL is set, memory otherwise."""

from __future__ import annotations

import os
import threading
import time
from typing import Any


class RateLimiter:
    def __init__(self, per_minute: int, redis_client: Any = None) -> None:
        self.per_minute = per_minute
        self.redis = redis_client
        self._mem: dict[str, tuple[int, int]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        window = int(time.time() // 60)
        k = f"rl:{key}:{window}"
        if self.redis is not None:
            try:
                n = int(self.redis.incr(k))
                if n == 1:
                    self.redis.expire(k, 70)
                return n <= self.per_minute
            except Exception:  # Redis down -> fall back to memory, never block users on it
                pass
        with self._lock:
            w, n = self._mem.get(key, (window, 0))
            if w != window:
                w, n = window, 0
            n += 1
            self._mem[key] = (w, n)
            return n <= self.per_minute


def redis_from_env() -> Any:
    url = os.environ.get("REDIS_URL")
    if not url:
        return None
    import redis

    return redis.Redis.from_url(url, socket_timeout=1, decode_responses=True)
