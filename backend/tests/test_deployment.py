"""Single-service deployment: website served by the API, CSP scoping, public-demo and admin safeguards."""

from __future__ import annotations

from conftest import register
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import main as main_mod
from app.core.config import Settings, get_settings
from app.db.session import session_scope
from app.models import User
from app.security.passwords import hash_password

API = "/api/v1"
INDEX = '<!doctype html><html><head><script>document.documentElement.classList.add("dark")</script></head>' \
        '<body><div id="root"></div></body></html>'


def test_spa_served_with_scoped_csp(tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text(INDEX)
    (tmp_path / "assets" / "app-123.js").write_text("console.log(1)")
    try:
        monkeypatch.setattr(get_settings(), "frontend_dist", tmp_path)
        app = main_mod.create_app(start_worker=False, migrate=False)
        with TestClient(app) as c:
            for path in ("/", "/app/portfolio", "/login"):
                r = c.get(path)
                assert r.status_code == 200 and '<div id="root">' in r.text
                csp = r.headers["content-security-policy"]
                assert "default-src 'self'" in csp and "'sha256-" in csp and "frame-ancestors 'none'" in csp
            asset = c.get("/assets/app-123.js")
            assert asset.status_code == 200 and "immutable" in asset.headers["cache-control"]
            assert c.get("/assets/nope.js").status_code == 404
            assert c.head("/").status_code == 200
            # API keeps the strict policy and JSON 404s; unknown API paths never fall back to the website
            api = c.get(f"{API}/health")
            assert api.headers["content-security-policy"].startswith("default-src 'none'")
            missing = c.get(f"{API}/does-not-exist")
            assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"
            # path traversal resolves outside dist -> website index, never the file
            r = c.get("/..%2f..%2fpyproject.toml")
            assert "[project]" not in r.text
    finally:
        main_mod.mount_frontend(main_mod.FastAPI(), tmp_path / "missing", API)  # reset module CSP state


def test_installable_app_files_and_android_asset_links(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text(INDEX)
    (tmp_path / "sw.js").write_text("self.addEventListener('fetch', () => {})")
    (tmp_path / "manifest.webmanifest").write_text('{"name": "FinSight AI"}')
    try:
        monkeypatch.setattr(get_settings(), "frontend_dist", tmp_path)
        app = main_mod.create_app(start_worker=False, migrate=False)
        with TestClient(app) as c:
            # the service worker and manifest are revalidated on every visit so app updates reach installed apps
            sw = c.get("/sw.js")
            assert sw.status_code == 200 and sw.headers["cache-control"] == "no-cache"
            assert "javascript" in sw.headers["content-type"]
            man = c.get("/manifest.webmanifest")
            assert man.headers["content-type"].startswith("application/manifest+json")
            assert man.headers["cache-control"] == "no-cache"
            # app installers redirect to the configured download host; anything else is a 404
            r = c.get("/downloads/FinSight-AI.apk", follow_redirects=False)
            assert r.status_code == 302 and r.headers["location"].endswith("/download/FinSight-AI.apk")
            monkeypatch.setattr(get_settings(), "app_downloads_url", "https://files.example/dl")
            r = c.get("/downloads/FinSight-AI-Setup.exe", follow_redirects=False)
            assert r.headers["location"] == "https://files.example/dl/FinSight-AI-Setup.exe"
            assert c.get("/downloads/other.exe", follow_redirects=False).status_code == 404
            # Android asset links: 404 until a signing fingerprint is configured, then served as JSON
            assert c.get("/.well-known/assetlinks.json").status_code == 404
            monkeypatch.setattr(get_settings(), "android_cert_sha256", "aa:bb:cc, dd:ee")
            links = c.get("/.well-known/assetlinks.json")
            assert links.status_code == 200
            target = links.json()[0]["target"]
            assert target["package_name"] == "ai.finsight.app"
            assert target["sha256_cert_fingerprints"] == ["AA:BB:CC", "DD:EE"]
    finally:
        main_mod.mount_frontend(main_mod.FastAPI(), tmp_path / "missing", API)


def test_production_guards_and_postgres_url():
    secret = "x" * 40
    base = dict(app_env="production", jwt_secret=secret, cookie_secure=True)
    try:
        Settings(**base, embedded_worker=True)
        raise AssertionError("embedded worker must be refused in production by default")
    except ValueError:
        pass
    assert Settings(**base, embedded_worker=True, allow_embedded_worker_in_production=True).embedded_worker
    s = Settings(**base, embedded_worker=False, database_url="postgres://u:p@h:5432/db")
    assert s.database_url == "postgresql+psycopg://u:p@h:5432/db"
    assert Settings(database_url="postgresql://u@h/db").database_url.startswith("postgresql+psycopg://")


def test_shared_demo_account_cannot_be_hijacked_or_locked(client):
    email = "public-demo@finsight.example"
    with session_scope() as db:
        if db.scalar(select(User).where(User.email == email)) is None:
            db.add(User(email=email, full_name="Demo", password_hash=hash_password("DemoPass123!"), role="user",
                        is_demo=True, email_verified=True))
    for _ in range(6):
        assert client.post(f"{API}/auth/login", json={"email": email, "password": "wrong-password-1"}).status_code == 401
    r = client.post(f"{API}/auth/login", json={"email": email, "password": "DemoPass123!"})
    assert r.status_code == 200, r.text
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    r = client.post(f"{API}/auth/password", headers=h,
                    json={"current_password": "DemoPass123!", "new_password": "Hijacked12345"})
    assert r.status_code == 403
    assert client.post(f"{API}/auth/login", json={"email": email, "password": "DemoPass123!"}).status_code == 200


def test_admin_emails_restrict_admin_role(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_emails", "Owner@FinSight.example")
    stranger = register(client, "stranger@finsight.example")
    owner = register(client, "owner@finsight.example")
    assert stranger["user"]["role"] == "user"
    assert owner["user"]["role"] == "admin"
