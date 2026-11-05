"""Vercel deployment: environment defaults, start-up, jobs after the response, short event polls, vercel.json."""

from __future__ import annotations

import json
import re
import tomllib

from conftest import register
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import serverless
from app.core.config import REPO_ROOT, Settings, get_settings
from app.db.session import session_scope
from app.main import spa_csp
from app.models import Job
from app.workers.handlers import HANDLERS
from app.workers.queue import enqueue

API = "/api/v1"


def test_environment_defaults_pass_production_guards(monkeypatch):
    env: dict[str, str] = {}
    serverless.configure_environment(env)
    assert env["APP_ENV"] == "production" and env["SERVERLESS"] == "true" and env["EMBEDDED_WORKER"] == "false"
    for key in ("STORAGE_DIR", "ARTIFACT_DIR", "MODEL_CACHE_DIR"):
        assert "finsight" in env[key] and not env[key].startswith(str(REPO_ROOT))  # writable temp dir, not the bundle
    assert env["DATABASE_URL"].startswith("sqlite:///") and len(env["JWT_SECRET"]) >= 32
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    s = Settings(_env_file=None)
    assert s.app_env == "production" and s.cookie_secure and s.serverless and not s.embedded_worker
    assert s.seed_demo_on_start


def test_environment_keeps_dashboard_values_and_derives_a_stable_secret():
    env = {"APP_ENV": "test", "POSTGRES_URL": "postgres://u:pw@db.example/neondb?sslmode=require"}
    serverless.configure_environment(env)
    assert env["APP_ENV"] == "test"  # values set in the Vercel dashboard win
    assert env["DATABASE_URL"] == env["POSTGRES_URL"]
    again = {"POSTGRES_URL": env["POSTGRES_URL"]}
    serverless.configure_environment(again)
    assert env["JWT_SECRET"] == again["JWT_SECRET"] and len(env["JWT_SECRET"]) == 64  # same key on every instance
    assert "pw" not in env["JWT_SECRET"]
    explicit = {"DATABASE_URL": "postgresql://u:pw@h/db", "JWT_SECRET": "s" * 40}
    serverless.configure_environment(explicit)
    assert explicit["JWT_SECRET"] == "s" * 40


def test_backend_only_deployment_uses_the_bundled_website_and_files(tmp_path):
    backend = tmp_path / "backend"  # a Vercel project whose Root Directory is backend/ (vercel_build.sh output)
    (backend / "web").mkdir(parents=True)
    (backend / "web" / "index.html").write_text("<html></html>")
    (backend / "_repo" / "configs").mkdir(parents=True)
    env: dict[str, str] = {}
    serverless.configure_environment(env, backend_root=backend)
    assert env["FRONTEND_DIST"] == str(backend / "web") and env["CONFIGS_DIR"] == str(backend / "_repo" / "configs")
    # repository root deployed: the CDN serves the website and the repository's configs/ folder is used
    (tmp_path / "configs").mkdir()
    (backend / "web" / "index.html").unlink()
    env = {}
    serverless.configure_environment(env, backend_root=backend)
    assert env["FRONTEND_DIST"].endswith("no-website") and "CONFIGS_DIR" not in env


def test_backend_vercel_config_targets_the_fastapi_entrypoint():
    cfg = json.loads((REPO_ROOT / "backend" / "vercel.json").read_text())
    assert cfg["framework"] == "fastapi" and cfg["buildCommand"] == "sh vercel_build.sh"
    assert all((REPO_ROOT / "backend" / path).is_file() for path in cfg["functions"])
    script = (REPO_ROOT / "backend" / "vercel_build.sh").read_text()
    for copied in (serverless.BUNDLED_WEBSITE, serverless.BUNDLED_REPO_FILES, "configs", "seed_demo_data.py"):
        assert copied in script


def test_client_ip_comes_from_vercel_headers():
    assert serverless.forwarded_client_ip([(b"x-forwarded-for", b"203.0.113.9, 10.0.0.1")]) == "203.0.113.9"
    assert serverless.forwarded_client_ip([(b"x-real-ip", b"2001:db8::1"), (b"x-forwarded-for", b"1.2.3.4")]) == "2001:db8::1"
    assert serverless.forwarded_client_ip([(b"x-real-ip", b"not-an-ip")]) is None
    assert serverless.forwarded_client_ip([]) is None


def test_first_request_prepares_the_instance(monkeypatch):
    seeded = []
    monkeypatch.setattr(serverless, "_ready", False)
    monkeypatch.setattr(serverless, "seed_public_demo", lambda: seeded.append(True))
    monkeypatch.setattr(get_settings(), "seed_demo_on_start", True)
    inner = FastAPI()
    inner.get(f"{API}/ping")(lambda: {"ok": True})
    with TestClient(serverless.ServerlessMiddleware(inner)) as c:
        assert c.get(f"{API}/ping").json() == {"ok": True}
        assert c.get(f"{API}/ping").status_code == 200
    assert serverless._ready and seeded == [True]  # migrations ran on the test database, demo seeding once


def test_failed_start_up_returns_a_clear_error(monkeypatch):
    def broken() -> None:
        raise RuntimeError("database unreachable")

    monkeypatch.setattr(serverless, "_ready", False)
    monkeypatch.setattr(serverless, "ensure_ready", broken)
    inner = FastAPI()
    inner.get(f"{API}/ping")(lambda: {"ok": True})
    with TestClient(serverless.ServerlessMiddleware(inner)) as c:
        r = c.get(f"{API}/ping")
    assert r.status_code == 503 and "DATABASE_URL" in r.json()["error"]["message"]


def test_queued_jobs_run_after_the_response(monkeypatch):
    ran: list[int] = []

    def handler(ctx):  # type: ignore[no-untyped-def]
        ran.append(ctx.job_id)
        return {"ok": True}

    monkeypatch.setitem(HANDLERS, "serverless_test", handler)
    monkeypatch.setattr(serverless, "_ready", True)
    inner = FastAPI()

    @inner.post(f"{API}/work")
    def work() -> dict:
        with session_scope() as db:
            job_id = enqueue(db, "serverless_test", {}, user_id=None, title="test job").id
        assert not ran  # nothing runs before the response
        return {"job": job_id}

    with TestClient(serverless.ServerlessMiddleware(inner)) as c:
        job_id = c.post(f"{API}/work").json()["job"]
    assert job_id in ran
    with session_scope() as db:
        assert db.get(Job, job_id).status == "succeeded"


def test_event_stream_answers_a_poll_and_closes_on_serverless(client, monkeypatch):
    u = register(client)
    monkeypatch.setattr(get_settings(), "serverless", True)
    r = client.get(f"{API}/events/stream", headers=u["headers"])
    assert r.status_code == 200
    assert "retry: 5000" in r.text and re.search(r"^id: \d+$", r.text, re.M) and "event: hello" in r.text
    last = re.search(r"^id: (\d+)$", r.text, re.M).group(1)
    with session_scope() as db:
        job = enqueue(db, "serverless_test", {}, user_id=u["user"]["id"], title="visible to the next poll")
        job.status = "cancelled"  # never run by anything else in the test session
    nxt = client.get(f"{API}/events/stream", headers={**u["headers"], "Last-Event-ID": last})
    assert "visible to the next poll" in nxt.text  # events between polls are not lost


def test_vercel_config_matches_the_app():
    cfg = json.loads((REPO_ROOT / "vercel.json").read_text())
    assert cfg["outputDirectory"] == "frontend/dist" and "frontend" in cfg["buildCommand"]
    assert (REPO_ROOT / "api" / "index.py").is_file() and "api/index.py" in cfg["functions"]
    routes = {r["source"]: r["destination"] for r in cfg["rewrites"]}
    assert routes["/api/(.*)"] == "/api/index" and routes["/downloads/(.*)"] == "/api/index"
    assert list(routes.values())[-1] == "/index.html"  # the website fallback comes after the API routes
    # the website's CSP must allow exactly the inline theme script in index.html (update vercel.json if it changes)
    static = next(h for h in cfg["headers"] if any(x["key"] == "Content-Security-Policy" for x in h["headers"]))
    csp = next(x["value"] for x in static["headers"] if x["key"] == "Content-Security-Policy")
    assert csp == spa_csp((REPO_ROOT / "frontend" / "index.html").read_text(encoding="utf-8"))


def test_vercel_requirements_match_pyproject():
    project = tomllib.loads((REPO_ROOT / "backend" / "pyproject.toml").read_text())["project"]
    wanted = [d for d in project["dependencies"] if not d.startswith("uvicorn")] + project["optional-dependencies"]["providers"]
    lines = (REPO_ROOT / "requirements.txt").read_text().splitlines()
    have = {ln.strip() for ln in lines if ln.strip() and not ln.startswith("#")}
    assert set(wanted) == have
