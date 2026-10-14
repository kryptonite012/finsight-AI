"""Resilient HTTP helper: timeouts, bounded retries with exponential backoff + jitter, Retry-After support."""

from __future__ import annotations

import logging
import random
import time
from typing import Any

import httpx

from app.core.config import get_settings

log = logging.getLogger(__name__)
RETRY_STATUS = {429, 500, 502, 503, 504}


class ProviderError(Exception):
    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


def http_get(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float | None = None,
    retries: int | None = None,
    client: httpx.Client | None = None,
    sleep: Any = time.sleep,
) -> httpx.Response:
    s = get_settings()
    timeout = timeout or s.provider_timeout_seconds
    retries = s.provider_max_retries if retries is None else retries
    own = client is None
    c = client or httpx.Client(timeout=timeout, follow_redirects=True)
    try:
        attempt = 0
        while True:
            try:
                resp = c.get(url, params=params, headers=headers, timeout=timeout)
                if resp.status_code in RETRY_STATUS and attempt < retries:
                    wait = _retry_after(resp) or (2**attempt + random.random())
                    log.warning("GET %s -> %s; retry %d in %.1fs", _safe(url), resp.status_code, attempt + 1, wait)
                    sleep(min(wait, 30))
                    attempt += 1
                    continue
                if resp.status_code >= 400:
                    raise ProviderError(f"HTTP {resp.status_code} from {_safe(url)}", status=resp.status_code,
                                        retryable=resp.status_code in RETRY_STATUS)
                return resp
            except (httpx.TimeoutException, httpx.TransportError) as e:
                if attempt >= retries:
                    raise ProviderError(f"{type(e).__name__} contacting {_safe(url)}: {e}", retryable=True) from e
                wait = 2**attempt + random.random()
                log.warning("GET %s failed (%s); retry %d in %.1fs", _safe(url), type(e).__name__, attempt + 1, wait)
                sleep(wait)
                attempt += 1
    finally:
        if own:
            c.close()


def _retry_after(resp: httpx.Response) -> float | None:
    v = resp.headers.get("retry-after")
    if not v:
        return None
    try:
        return float(v)
    except ValueError:
        return None


def _safe(url: str) -> str:
    """Strip query strings from logged URLs (they may contain API keys)."""
    return url.split("?", 1)[0]
