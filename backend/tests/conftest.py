"""Test configuration: isolated SQLite database (or an empty database from TEST_DATABASE_URL), real Alembic migrations, no network, jobs drained in-process."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="finsight-test-"))
os.environ.update({
    "APP_ENV": "test",
    "DATABASE_URL": os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_TMP / 'test.db'}",
    "STORAGE_DIR": str(_TMP / "data"),
    "ARTIFACT_DIR": str(_TMP / "artifacts"),
    "MODEL_CACHE_DIR": str(_TMP / "models"),
    "EMBEDDED_WORKER": "false",
    "SENTIMENT_BACKEND": "lexicon",
    "RATE_LIMIT_API_PER_MINUTE": "100000",
    "RATE_LIMIT_LOGIN_PER_MINUTE": "1000",
    "LOG_LEVEL": "WARNING",
    "REDIS_URL": "",
    "LIVE_QUOTES_ENABLED": "false",
    "LIVE_MARKET_SCHEDULER": "false",
})

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core import ratelimit  # noqa: E402
from app.main import create_app, run_migrations  # noqa: E402

run_migrations()


@pytest.fixture(scope="session")
def app():
    return create_app(start_worker=False, migrate=False)


@pytest.fixture()
def client(app):
    ratelimit.reset()
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="session")
def demo_loaded():
    from app.db.session import session_scope
    from app.models import Symbol
    from app.services.ingestion.service import load_demo_dataset, sync_sources

    with session_scope() as db:
        if db.scalar(select(Symbol.id).where(Symbol.is_demo.is_(True)).limit(1)) is None:
            sync_sources(db)
            load_demo_dataset(db)
    return True


def drain_jobs(max_jobs: int = 20) -> list[int]:
    """Run all queued jobs synchronously through the real worker code path."""
    from app.workers.queue import claim_next
    from app.workers.runner import run_job

    done = []
    for _ in range(max_jobs):
        jid = claim_next("test-worker")
        if jid is None:
            break
        run_job(jid)
        done.append(jid)
    return done


_counter = {"n": 0}


def register(client: TestClient, email: str | None = None, password: str = "Str0ngPassw0rd!") -> dict:
    _counter["n"] += 1
    email = email or f"user{_counter['n']}@finsight.example"
    r = client.post("/api/v1/auth/register", json={"email": email, "password": password, "full_name": "Test User"})
    assert r.status_code == 201, r.text
    data = r.json()
    return {"email": email, "password": password, "token": data["access_token"], "user": data["user"],
            "headers": {"Authorization": f"Bearer {data['access_token']}"}}


@pytest.fixture()
def user(client):
    return register(client)


@pytest.fixture()
def other_user(client):
    return register(client)
