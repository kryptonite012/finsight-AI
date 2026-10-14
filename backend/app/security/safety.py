"""Untrusted-input helpers: SSRF guard, filename sanitisation, CSV formula-injection protection."""

from __future__ import annotations

import ipaddress
import re
import socket
from pathlib import Path
from urllib.parse import urlparse

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value: object) -> object:
    """Neutralise spreadsheet formula injection in exported CSV cells.

    Numbers are left untouched; strings starting with a formula trigger are prefixed with a quote.
    """
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        # allow plain negative numbers like "-1.5"
        if re.fullmatch(r"-?\d+(\.\d+)?([eE]-?\d+)?", value):
            return value
        return "'" + value
    return value


def safe_filename(name: str, max_len: int = 120) -> str:
    base = Path(name).name  # strips any directory components (path traversal)
    base = re.sub(r"[^A-Za-z0-9._-]", "_", base).strip("._")
    return (base or "file")[:max_len]


def resolve_inside(root: Path, candidate: Path) -> Path:
    """Return the resolved path only if it lies within ``root``."""
    root_r = root.resolve()
    cand_r = candidate.resolve()
    if root_r != cand_r and root_r not in cand_r.parents:
        raise ValueError("path escapes storage root")
    return cand_r


class UnsafeURLError(ValueError):
    pass


def assert_public_http_url(url: str, *, resolve_dns: bool = True) -> str:
    """Reject URLs that could be used for SSRF (non-http schemes, private/loopback/link-local targets)."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise UnsafeURLError("only http(s) URLs are allowed")
    host = parsed.hostname
    if not host:
        raise UnsafeURLError("URL has no host")
    if host.lower() in ("localhost", "metadata.google.internal") or host.endswith(".local"):
        raise UnsafeURLError("local hosts are not allowed")
    addrs: list[str] = []
    try:
        ipaddress.ip_address(host)
        addrs = [host]
    except ValueError:
        if resolve_dns:
            try:
                addrs = [ai[4][0] for ai in socket.getaddrinfo(host, None)]
            except socket.gaierror as e:
                raise UnsafeURLError(f"cannot resolve host: {e}") from e
    for a in addrs:
        ip = ipaddress.ip_address(a)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise UnsafeURLError("URL resolves to a non-public address")
    return url
