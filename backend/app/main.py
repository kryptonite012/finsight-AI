"""FastAPI application factory."""

from __future__ import annotations

import logging
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.api.v1 import auth, credibility, datasets, market, news, portfolios, research, system, watchlist
from app.core import ratelimit
from app.core.config import BACKEND_ROOT, get_settings
from app.core.errors import RateLimited, install_error_handlers
from app.core.logging import configure_logging, request_id_var

log = logging.getLogger("finsight.api")
_worker: subprocess.Popen | None = None


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        rid = request.headers.get("x-request-id")
        rid = rid if rid and len(rid) <= 64 and rid.replace("-", "").isalnum() else uuid.uuid4().hex
        token = request_id_var.set(rid)
        request.state.request_id = rid
        try:
            s = get_settings()
            path = request.url.path
            if path.startswith(s.api_prefix) and not path.endswith(("/health", "/ready", "/events/stream")):
                ip = request.client.host if request.client else "?"
                try:
                    ratelimit.check(f"api:{ip}", s.rate_limit_api_per_minute, 60)
                except RateLimited as e:
                    from app.core.errors import _envelope

                    resp = _envelope(429, e.code, e.message)
                    resp.headers["Retry-After"] = "60"
                    resp.headers["X-Request-ID"] = rid
                    return resp
            response = await call_next(request)
            response.headers["X-Request-ID"] = rid
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
            if not path.startswith(("/docs", "/redoc")):
                response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
            if s.cookie_secure:
                response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
            return response
        finally:
            request_id_var.reset(token)


def run_migrations() -> None:
    from alembic.config import Config

    from alembic import command

    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", get_settings().database_url)
    command.upgrade(cfg, "head")


def start_embedded_worker() -> None:
    global _worker
    _worker = subprocess.Popen([sys.executable, "-m", "app.workers.runner"], cwd=str(BACKEND_ROOT))  # noqa: S603
    log.info("Embedded worker process started (pid %s). Use a dedicated worker in production.", _worker.pid)


def stop_embedded_worker() -> None:
    global _worker
    if _worker and _worker.poll() is None:
        _worker.terminate()
        try:
            _worker.wait(timeout=20)
        except subprocess.TimeoutExpired:
            _worker.kill()
    _worker = None


def create_app(*, start_worker: bool | None = None, migrate: bool | None = None) -> FastAPI:
    s = get_settings()
    configure_logging(s.log_level, s.log_json)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        s.ensure_dirs()
        if migrate if migrate is not None else s.app_env == "development":
            run_migrations()
        from app.db.session import session_scope
        from app.services.ingestion.service import sync_sources

        try:
            with session_scope() as db:
                sync_sources(db)
        except Exception as e:  # tables may not exist yet if migrations were skipped
            log.warning("Could not sync data sources at startup: %s", e)
        if start_worker if start_worker is not None else s.embedded_worker:
            start_embedded_worker()
        yield
        stop_embedded_worker()

    app = FastAPI(
        title="FinSight AI API",
        version=s.app_version,
        description="Research platform: data pipeline, financial-news credibility filtering and RL portfolio simulation. "
                    "All portfolios and orders are SIMULATED; no brokerage connectivity exists.",
        lifespan=lifespan,
        docs_url="/docs",
        openapi_url=f"{s.api_prefix}/openapi.json",
    )
    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-CSRF-Token", "X-Request-ID", "Last-Event-ID"],
        expose_headers=["X-Request-ID", "Content-Disposition"],
    )
    for r in (auth, market, watchlist, news, credibility, datasets, portfolios, research, system):
        app.include_router(r.router, prefix=s.api_prefix)
    return app


app = create_app()
