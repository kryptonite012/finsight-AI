"""FastAPI application factory."""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.api.v1 import auth, credibility, datasets, market, news, portfolios, research, system, watchlist
from app.core import ratelimit
from app.core.config import BACKEND_ROOT, get_settings
from app.core.errors import NotFound, RateLimited, install_error_handlers
from app.core.logging import configure_logging, request_id_var

log = logging.getLogger("finsight.api")
_worker: subprocess.Popen | None = None

API_CSP = "default-src 'none'; frame-ancestors 'none'"
_spa_csp: str | None = None


def spa_csp(index_html: str) -> str:
    """CSP for the built website: same-origin code plus hashes of the inline theme script."""
    hashes = [
        "'sha256-" + base64.b64encode(hashlib.sha256(m.encode()).digest()).decode() + "'"
        for m in re.findall(r"<script>(.*?)</script>", index_html, flags=re.S)
    ]
    return "; ".join([
        "default-src 'self'",
        "script-src 'self' " + " ".join(hashes),
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com data:",
        "img-src 'self' data: blob:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ])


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
            if path.startswith(s.api_prefix):
                response.headers["Content-Security-Policy"] = API_CSP
            elif _spa_csp and not path.startswith(("/docs", "/redoc")):
                response.headers["Content-Security-Policy"] = _spa_csp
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
            if not s.serverless:  # serverless: done after migrations on the first request (app.serverless)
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
    if s.serverless:
        from app.serverless import ServerlessMiddleware

        app.add_middleware(ServerlessMiddleware, api_prefix=s.api_prefix)  # added last = outermost
    for r in (auth, market, watchlist, news, credibility, datasets, portfolios, research, system):
        app.include_router(r.router, prefix=s.api_prefix)
    mount_android_asset_links(app)
    mount_app_downloads(app)
    mount_frontend(app, s.frontend_dist, s.api_prefix)
    return app


APP_INSTALLERS = ("FinSight-AI-Setup.exe", "FinSight-AI.dmg", "FinSight-AI.apk")


def mount_app_downloads(app: FastAPI) -> None:
    """Stable download links for the app installers, redirecting to wherever releases are hosted."""

    @app.get("/downloads/{name}", include_in_schema=False)
    async def app_download(name: str) -> Response:
        if name not in APP_INSTALLERS:
            raise NotFound("Unknown download")
        base = get_settings().app_downloads_url
        return RedirectResponse(base.rstrip("/") + "/" + name, status_code=302, headers={"Cache-Control": "no-cache"})


def mount_android_asset_links(app: FastAPI) -> None:
    """Digital Asset Links for the Android app (a Trusted Web Activity), so it can run without an address bar."""

    @app.get("/.well-known/assetlinks.json", include_in_schema=False)
    async def asset_links() -> Response:
        s = get_settings()
        fingerprints = [f.strip().upper() for f in s.android_cert_sha256.split(",") if f.strip()]
        if not fingerprints:
            raise NotFound("Android app links are not configured")
        return JSONResponse(
            [{"relation": ["delegate_permission/common.handle_all_urls"],
              "target": {"namespace": "android_app", "package_name": s.android_package,
                         "sha256_cert_fingerprints": fingerprints}}],
            headers={"Cache-Control": "public, max-age=3600"},
        )


def mount_frontend(app: FastAPI, dist: Path, api_prefix: str) -> None:
    """Serve the built single-page app from the API process (one-service deployments)."""
    global _spa_csp
    index = dist / "index.html"
    if not index.is_file():
        _spa_csp = None
        return
    _spa_csp = spa_csp(index.read_text(encoding="utf-8"))
    root = dist.resolve()

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def spa(full_path: str = "") -> Response:
        if full_path.startswith(api_prefix.strip("/") + "/") or full_path == api_prefix.strip("/"):
            raise NotFound("Endpoint not found")
        if full_path:
            candidate = (root / full_path).resolve()
            if candidate.is_relative_to(root) and candidate.is_file():
                immutable = full_path.startswith("assets/")
                # the service worker and manifest must be re-checked on every visit so app updates arrive at once
                fresh = full_path in ("sw.js", "manifest.webmanifest")
                cache = "public, max-age=31536000, immutable" if immutable else "no-cache" if fresh else "public, max-age=3600"
                media = "application/manifest+json" if full_path.endswith(".webmanifest") else None
                return FileResponse(candidate, media_type=media, headers={"Cache-Control": cache})
            if full_path.startswith("assets/"):
                raise NotFound("File not found")
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


app = create_app()
