"""Validated application settings loaded from environment variables.

All secrets come from the environment (or a local ``.env`` file that is never committed).
In ``production`` the application refuses to start with insecure defaults.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parent

_INSECURE_DEFAULT_SECRET = "dev-insecure-change-me-0123456789abcdef"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(REPO_ROOT / ".env"), str(BACKEND_ROOT / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- application -----------------------------------------------------------------
    app_name: str = "FinSight AI"
    app_env: Literal["development", "test", "production"] = "development"
    app_version: str = "0.1.0"
    pipeline_version: str = "pipeline-2026.10.0"
    log_level: str = "INFO"
    log_json: bool = False
    demo_mode: bool = True

    # --- http --------------------------------------------------------------------------
    frontend_origin: str = "http://localhost:5173"
    cors_allowlist: str = "http://localhost:5173,http://127.0.0.1:5173"
    api_prefix: str = "/api/v1"
    request_timeout_seconds: float = 30.0

    # --- database / cache ------------------------------------------------------------
    database_url: str = f"sqlite:///{(BACKEND_ROOT / 'data' / 'finsight.db').as_posix()}"
    database_echo: bool = False
    redis_url: str | None = None

    # --- auth --------------------------------------------------------------------------
    jwt_secret: str = _INSECURE_DEFAULT_SECRET
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 15
    refresh_token_days: int = 7
    cookie_secure: bool = False
    password_min_length: int = 10

    # --- rate limits (requests per window) ------------------------------------------
    rate_limit_login_per_minute: int = 10
    rate_limit_api_per_minute: int = 600

    # --- storage -----------------------------------------------------------------------
    storage_dir: Path = BACKEND_ROOT / "data"
    artifact_dir: Path = REPO_ROOT / "ml" / "artifacts"
    model_cache_dir: Path = REPO_ROOT / "ml" / "model_cache"
    configs_dir: Path = REPO_ROOT / "configs"
    # Built SPA (``npm run build``). When present, the API process also serves the website.
    frontend_dist: Path = REPO_ROOT / "frontend" / "dist"
    max_upload_mb: int = 20

    # --- workers ------------------------------------------------------------------------
    embedded_worker: bool = True
    # Single-container hosting (e.g. a free Render web service) cannot run a second process type.
    # Setting this explicitly acknowledges that the worker shares the web container.
    allow_embedded_worker_in_production: bool = False
    worker_concurrency: int = 2
    worker_poll_seconds: float = 1.0
    job_heartbeat_timeout_seconds: int = 300
    scheduler_enabled: bool = False
    max_training_timesteps: int = 200_000
    # Prepare the shared public demo (scripts/seed_demo_data.py --public) when the server starts.
    seed_demo_on_start: bool = False

    # --- serverless hosting (Vercel: api/index.py, app/serverless.py) --------------------------
    # No long-lived process: queued jobs run after the response of the request that queued them, and the
    # event stream answers each poll and closes instead of holding a connection open.
    serverless: bool = False
    # Time a request may spend running queued jobs after its response (stays below the function time limit).
    serverless_job_budget_seconds: int = 240
    # How long the browser waits between event-stream polls on serverless hosts.
    serverless_events_retry_ms: int = 5000

    # --- providers (all optional) --------------------------------------------------
    alpha_vantage_api_key: str | None = None
    reddit_client_id: str | None = None
    reddit_client_secret: str | None = None
    reddit_user_agent: str = "finsight-ai-research/0.1"
    sec_edgar_user_agent: str | None = None
    newsapi_key: str | None = None
    provider_timeout_seconds: float = 15.0

    # --- live market (NSE/BSE universe, quotes, bhavcopies, company news) -----------------
    # Fetch intraday quotes / daily history / company news on demand from public endpoints.
    live_quotes_enabled: bool = True
    # Worker loop that keeps the universe, official end-of-day prices, index quotes, watched/held symbols,
    # resting LIMIT/SL orders and market news up to date (independent of SCHEDULER_ENABLED).
    live_market_scheduler: bool = True
    # Symbols refreshed per worker cycle while the market is open (indices + held/watched/open-order symbols).
    live_refresh_max_symbols: int = 300
    provider_max_retries: int = 3

    # --- models -------------------------------------------------------------------------
    sentiment_backend: Literal["auto", "finbert", "lexicon"] = "auto"
    finbert_model_name: str = "ProsusAI/finbert"
    nli_model_name: str | None = None
    allow_model_downloads: bool = False
    inference_device: Literal["cpu", "cuda", "auto"] = "auto"

    # --- support desk -------------------------------------------------------------
    support_email: str = "support@finsight.example"

    first_user_is_admin: bool = True
    # Comma-separated. When set, ONLY these emails become admins on registration (recommended for public
    # deployments, so a stranger cannot claim the first-user admin role).
    admin_emails: str = ""
    # Android app (apps/android): package name and comma-separated SHA-256 signing-certificate fingerprints.
    # When set, /.well-known/assetlinks.json lets the app open the site full-screen (no browser address bar).
    android_package: str = "ai.finsight.app"
    android_cert_sha256: str = ""
    # Where /downloads/<installer> redirects (the website's "Get the app" buttons). Must end with "/".
    app_downloads_url: str = "https://github.com/kryptonite012/finsight-AI/releases/latest/download/"

    @field_validator("database_url")
    @classmethod
    def _psycopg3(cls, v: str) -> str:
        # Hosting providers hand out postgres:// or postgresql:// URLs; the installed driver is psycopg 3.
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix):]
        return v

    @field_validator("log_level")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.app_env == "production":
            if self.jwt_secret == _INSECURE_DEFAULT_SECRET or len(self.jwt_secret) < 32:
                raise ValueError("JWT_SECRET must be set to a random value of at least 32 characters in production")
            if not self.cookie_secure:
                raise ValueError("COOKIE_SECURE must be true in production")
            if self.embedded_worker and not self.allow_embedded_worker_in_production:
                raise ValueError(
                    "Run a dedicated worker in production (EMBEDDED_WORKER=false) "
                    "or set ALLOW_EMBEDDED_WORKER_IN_PRODUCTION=true"
                )
        return self

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allowlist.split(",") if o.strip()]

    @property
    def admin_email_set(self) -> set[str]:
        return {e.strip().lower() for e in self.admin_emails.split(",") if e.strip()}

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def uploads_dir(self) -> Path:
        return self.storage_dir / "uploads"

    @property
    def outputs_dir(self) -> Path:
        return self.storage_dir / "outputs"

    def ensure_dirs(self) -> None:
        for p in (self.storage_dir, self.uploads_dir, self.outputs_dir, self.artifact_dir, self.model_cache_dir):
            p.mkdir(parents=True, exist_ok=True)

    max_upload_bytes: int = Field(default=0, exclude=True)

    def upload_limit(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s
