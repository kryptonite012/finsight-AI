"""Fixed-window rate limiter backed by Redis when available, otherwise in-process memory."""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict

from app.core.config import get_settings
from app.core.errors import RateLimited

log = logging.getLogger(__name__)


class _MemoryBackend:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, tuple[int, float]] = defaultdict(lambda: (0, 0.0))

    def hit(self, key: str, window: int) -> int:
        now = time.time()
        with self._lock:
            count, reset = self._counts[key]
            if now >= reset:
                count, reset = 0, now + window
            count += 1
            self._counts[key] = (count, reset)
            if len(self._counts) > 50_000:  # bound memory
                for k in [k for k, (_, r) in self._counts.items() if r < now][:25_000]:
                    self._counts.pop(k, None)
            return count

    def reset(self) -> None:
        with self._lock:
            self._counts.clear()


class _RedisBackend:
    def __init__(self, url: str) -> None:
        import redis

        self._r = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)
        self._r.ping()

    def hit(self, key: str, window: int) -> int:
        bucket = int(time.time() // window)
        k = f"rl:{key}:{bucket}"
        pipe = self._r.pipeline()
        pipe.incr(k)
        pipe.expire(k, window + 1)
        count, _ = pipe.execute()
        return int(count)

    def reset(self) -> None:
        pass


_backend: _MemoryBackend | _RedisBackend | None = None


def backend() -> _MemoryBackend | _RedisBackend:
    global _backend
    if _backend is None:
        url = get_settings().redis_url
        if url:
            try:
                _backend = _RedisBackend(url)
                log.info("Rate limiter using Redis")
            except Exception as e:  # pragma: no cover - depends on environment
                log.warning("Redis unavailable for rate limiting (%s); using in-memory limiter", e)
                _backend = _MemoryBackend()
        else:
            _backend = _MemoryBackend()
    return _backend


def backend_name() -> str:
    return "redis" if isinstance(backend(), _RedisBackend) else "memory"


def check(key: str, limit: int, window_seconds: int = 60) -> None:
    if limit <= 0:
        return
    if backend().hit(key, window_seconds) > limit:
        raise RateLimited(f"Too many requests. Limit is {limit} per {window_seconds}s.")


def reset() -> None:
    backend().reset()
