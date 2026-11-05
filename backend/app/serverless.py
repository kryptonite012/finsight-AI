"""Running the API as a serverless function (Vercel: ``api/index.py`` and ``vercel.json``).

A serverless host has no long-lived process: no separate worker, no scheduler thread, a read-only disk outside the
temp directory, and instances that start on demand and may run side by side. This module adapts the app:

* ``configure_environment`` fills in safe defaults before the settings load: production mode, writable paths under
  the temp directory, no worker subprocess, and the database URL that a Vercel storage integration provides.
* ``ServerlessMiddleware`` prepares the database on an instance's first API request (migrations and the public
  demo, serialised across instances with a PostgreSQL advisory lock), takes the client IP from Vercel's headers so
  rate limits apply per visitor, and runs queued jobs after the response has been sent, inside the same
  invocation. Event-stream polls also run the scheduler's periodic maintenance, at most once a minute.

Only stdlib and Starlette are imported at module level, so ``configure_environment`` runs before any settings load.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import ipaddress
import logging
import os
import secrets
import socket
import tempfile
import threading
import time
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Receive, Scope, Send

log = logging.getLogger("finsight.serverless")

MAINTENANCE_INTERVAL_SECONDS = 60.0
_INIT_LOCK_KEY = 0x46534149  # "FSAI": PostgreSQL advisory-lock id for first-start preparation
_notes: list[str] = []
BACKEND_ROOT = Path(__file__).resolve().parents[1]
# When a Vercel project's Root Directory is backend/, only that folder is deployed. vercel_build.sh then copies
# the built website and the repository files the API reads at runtime into these folders.
BUNDLED_WEBSITE = "web"
BUNDLED_REPO_FILES = "_repo"


def configure_environment(env: MutableMapping[str, str] | None = None, backend_root: Path | None = None) -> None:
    """Default settings for a serverless host. Values already set (e.g. in the Vercel dashboard) always win."""
    env = os.environ if env is None else env
    root = BACKEND_ROOT if backend_root is None else backend_root
    base = Path(tempfile.gettempdir()) / "finsight"  # the only writable location on Vercel
    website = root / BUNDLED_WEBSITE
    repo_files = root / BUNDLED_REPO_FILES
    defaults = {
        "APP_ENV": "production",
        "COOKIE_SECURE": "true",
        "LOG_JSON": "true",
        "SERVERLESS": "true",
        "EMBEDDED_WORKER": "false",
        "WORKER_CONCURRENCY": "1",
        "SEED_DEMO_ON_START": "true",
        "STORAGE_DIR": str(base / "data"),
        "ARTIFACT_DIR": str(base / "artifacts"),
        "MODEL_CACHE_DIR": str(base / "model_cache"),
        # With the repository root deployed, Vercel's CDN serves the website (vercel.json) and the function only
        # answers API routes. With backend/ deployed, the function serves the website bundled by vercel_build.sh.
        "FRONTEND_DIST": str(website if (website / "index.html").is_file() else base / "no-website"),
    }
    if not (root.parent / "configs").is_dir() and (repo_files / "configs").is_dir():
        defaults["CONFIGS_DIR"] = str(repo_files / "configs")
    for key, value in defaults.items():
        if not env.get(key):
            env[key] = value

    if not env.get("DATABASE_URL"):
        if env.get("POSTGRES_URL"):  # name used by some Vercel storage integrations
            env["DATABASE_URL"] = env["POSTGRES_URL"]
        else:
            env["DATABASE_URL"] = f"sqlite:///{(base / 'data' / 'finsight.db').as_posix()}"
            _notes.append("DATABASE_URL is not set: using a temporary SQLite database per instance. Accounts and "
                          "portfolios disappear when the instance stops. Connect a PostgreSQL database (Vercel → "
                          "Storage → Neon) to keep them.")

    if not env.get("JWT_SECRET"):
        url = env["DATABASE_URL"]
        if url.startswith("sqlite"):
            # Each instance has its own throwaway database, so a per-instance secret loses nothing.
            env["JWT_SECRET"] = secrets.token_urlsafe(48)
        else:
            # Every instance must sign tokens with the same key. The database URL carries the database password,
            # a secret Vercel already holds, so derive a stable key from it rather than refuse to start.
            env["JWT_SECRET"] = hmac.new(url.encode(), b"finsight-ai/jwt-secret/v1", hashlib.sha256).hexdigest()
            _notes.append("JWT_SECRET is not set: derived it from DATABASE_URL. Set JWT_SECRET to a random value "
                          "of 32+ characters to manage it separately.")


def forwarded_client_ip(headers: list[tuple[bytes, bytes]]) -> str | None:
    """Visitor IP from the headers Vercel's edge sets (and overwrites, so clients cannot spoof them)."""
    found = dict(headers)
    for name in (b"x-vercel-forwarded-for", b"x-real-ip", b"x-forwarded-for"):
        raw = found.get(name)
        if not raw:
            continue
        candidate = raw.decode("latin-1").split(",")[0].strip()
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            continue
    return None


# ------------------------------------------------------------------------------------------ first start
_ready = False
_ready_lock = threading.Lock()


@contextmanager
def _init_lock() -> Iterator[None]:
    """Let one instance at a time prepare the database (others wait, then find it ready)."""
    from sqlalchemy import text

    from app.db.session import get_engine

    engine = get_engine()
    if engine.dialect.name != "postgresql":
        yield
        return
    # Transaction-scoped lock: it is released on commit/rollback, which also holds behind transaction poolers.
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _INIT_LOCK_KEY})
        yield


def seed_public_demo() -> None:
    """Run ``scripts/seed_demo_data.py --public`` (idempotent: later starts only check that the data exists)."""
    from app.core.config import REPO_ROOT

    path = REPO_ROOT / "scripts" / "seed_demo_data.py"
    if not path.is_file():  # backend/ deployed on its own: the copy made by vercel_build.sh
        path = BACKEND_ROOT / BUNDLED_REPO_FILES / "scripts" / "seed_demo_data.py"
    spec = importlib.util.spec_from_file_location("finsight_seed_demo_data", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Demo seed script not found at {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.main(["--public"])


def ensure_ready() -> None:
    """Prepare this instance on its first API request: migrations, data sources and (optionally) the public demo."""
    global _ready
    if _ready:
        return
    with _ready_lock:
        if _ready:
            return
        from app.core.config import get_settings
        from app.db.session import session_scope
        from app.main import run_migrations
        from app.services.ingestion.service import sync_sources

        for note in _notes:
            log.warning(note)
        t0 = time.monotonic()
        s = get_settings()
        with _init_lock():
            run_migrations()
            with session_scope() as db:
                sync_sources(db)
            if s.seed_demo_on_start:
                try:
                    seed_public_demo()
                except Exception:  # same policy as scripts/start_backend.sh: the app still runs without the demo
                    log.exception("Preparing the public demo failed; the app runs without demo data")
        _ready = True
        log.info("Serverless instance ready in %.1fs", time.monotonic() - t0)


# ------------------------------------------------------------------------------------------ jobs and maintenance
_drain_slot = threading.Lock()
_maintenance_lock = threading.Lock()
_last_maintenance = float("-inf")


def drain_jobs(deadline: float) -> int:
    """Run queued jobs one after another until none are left or the time budget is spent."""
    if not _drain_slot.acquire(blocking=False):
        return 0  # this instance is already running jobs; that loop picks up new ones too
    try:
        from app.workers.queue import claim_next
        from app.workers.runner import run_job

        worker_id = f"serverless:{socket.gethostname()}:{os.getpid()}"
        done = 0
        while time.monotonic() < deadline:
            job_id = claim_next(worker_id)
            if job_id is None:
                break
            run_job(job_id)
            done += 1
        return done
    finally:
        _drain_slot.release()


def run_maintenance() -> None:
    """The worker scheduler's periodic duties: orphaned jobs, alert rules and live-market upkeep."""
    global _last_maintenance
    if not _maintenance_lock.acquire(blocking=False):
        return
    try:
        now = time.monotonic()
        if now - _last_maintenance < MAINTENANCE_INTERVAL_SECONDS:
            return
        _last_maintenance = now
        from app.core.config import get_settings
        from app.db.session import session_scope
        from app.services.alerts import evaluate_all
        from app.workers.live_market import live_market_tick
        from app.workers.queue import recover_stale_jobs

        steps = [("recover stale jobs", recover_stale_jobs)]

        def alerts() -> None:
            with session_scope() as db:
                evaluate_all(db)

        steps.append(("evaluate alerts", alerts))
        if get_settings().live_market_scheduler:
            steps.append(("live market tick", live_market_tick))
        for name, step in steps:
            try:
                step()
            except Exception:
                log.exception("maintenance step failed: %s", name)
    finally:
        _maintenance_lock.release()


def after_response(maintenance: bool) -> None:
    from app.core.config import get_settings

    deadline = time.monotonic() + get_settings().serverless_job_budget_seconds
    if maintenance:
        run_maintenance()
    try:
        drain_jobs(deadline)
    except Exception:
        log.exception("running queued jobs failed")


# ------------------------------------------------------------------------------------------ middleware
class ServerlessMiddleware:
    """Outermost ASGI middleware on serverless hosts (added by ``create_app`` when ``SERVERLESS=true``)."""

    def __init__(self, app: ASGIApp, api_prefix: str = "/api/v1") -> None:
        self.app = app
        self.api_prefix = api_prefix.rstrip("/")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        ip = forwarded_client_ip(scope.get("headers", []))
        if ip:
            scope["client"] = (ip, 0)
        path: str = scope["path"]
        is_api = path == self.api_prefix or path.startswith(self.api_prefix + "/")
        if is_api and not _ready:
            try:
                await run_in_threadpool(ensure_ready)
            except Exception:
                log.exception("Serverless start-up failed")
                from app.core.errors import _envelope

                response = _envelope(503, "service_unavailable", "The server could not prepare its database. "
                                     "Check DATABASE_URL and the function logs, then try again.")
                await response(scope, receive, send)
                return

        from app.workers.queue import enqueue_marker

        marker = {"queued": False}
        token = enqueue_marker.set(marker)
        try:
            await self.app(scope, receive, send)
        finally:
            enqueue_marker.reset(token)
        # The response has been sent. Work done here keeps the invocation alive (up to the function's time
        # limit) without delaying the visitor: the jobs this request queued, plus upkeep on event-stream polls.
        poll = path == self.api_prefix + "/events/stream"
        if is_api and (marker["queued"] or poll):
            await run_in_threadpool(after_response, poll)
