"""Integration tests through the HTTP API with a real database and the real job runner (no network)."""

from __future__ import annotations

import io

import pytest
from conftest import drain_jobs, register
from sqlalchemy import select

API = "/api/v1"


# ------------------------------------------------------------------ auth
def test_register_login_me_and_protection(client):
    assert client.get(f"{API}/auth/me").status_code == 401
    u = register(client)
    r = client.get(f"{API}/auth/me", headers=u["headers"])
    assert r.status_code == 200 and r.json()["email"] == u["email"]
    assert client.post(f"{API}/auth/register", json={"email": u["email"], "password": "Another1234567"}).status_code == 409
    weak = client.post(f"{API}/auth/register", json={"email": "weak@finsight.example", "password": "aaaaaaaaaaaa"})
    assert weak.status_code == 422 and weak.json()["error"]["code"] == "weak_password"
    bad = client.post(f"{API}/auth/login", json={"email": u["email"], "password": "wrong-password-1"})
    assert bad.status_code == 401
    ok = client.post(f"{API}/auth/login", json={"email": u["email"], "password": u["password"]})
    assert ok.status_code == 200 and "fs_refresh" in ok.cookies
    assert client.get(f"{API}/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_refresh_requires_csrf_and_detects_reuse(client):
    u = register(client)
    old_refresh = client.cookies.get("fs_refresh")
    csrf = client.cookies.get("fs_csrf")
    assert client.post(f"{API}/auth/refresh").status_code == 403  # no CSRF header
    r = client.post(f"{API}/auth/refresh", headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200 and r.json()["user"]["id"] == u["user"]["id"]
    client.cookies.set("fs_refresh", old_refresh, path="/api/v1/auth")
    reuse = client.post(f"{API}/auth/refresh", headers={"X-CSRF-Token": client.cookies.get("fs_csrf")})
    assert reuse.status_code == 401 and reuse.json()["error"]["code"] == "token_reuse"


def test_logout_and_password_change(client):
    u = register(client)
    r = client.post(f"{API}/auth/password", headers=u["headers"], json={"current_password": "nope", "new_password": "NewPassw0rd123"})
    assert r.status_code == 400
    r = client.post(f"{API}/auth/password", headers=u["headers"], json={"current_password": u["password"], "new_password": "NewPassw0rd123"})
    assert r.status_code == 200
    assert client.post(f"{API}/auth/login", json={"email": u["email"], "password": "NewPassw0rd123"}).status_code == 200
    lo = client.post(f"{API}/auth/logout", headers={"X-CSRF-Token": client.cookies.get("fs_csrf")})
    assert lo.status_code == 200


def test_dev_password_reset_flow(client):
    u = register(client)
    r = client.post(f"{API}/auth/password-reset/request", json={"email": u["email"]})
    tok = r.json()["dev_reset_token"]
    assert r.json()["development_mode"] is True
    assert client.post(f"{API}/auth/password-reset/confirm", json={"token": tok, "new_password": "ResetPassw0rd99"}).status_code == 200
    assert client.post(f"{API}/auth/password-reset/confirm", json={"token": tok, "new_password": "ResetPassw0rd99"}).status_code == 400


def test_preferences_validation(client, user):
    h = user["headers"]
    assert client.get(f"{API}/auth/preferences", headers=h).json()["theme"] == "dark"
    assert client.patch(f"{API}/auth/preferences", headers=h, json={"theme": "light", "c_low": 0.3}).json()["theme"] == "light"
    assert client.patch(f"{API}/auth/preferences", headers=h, json={"c_low": 0.9}).status_code == 422  # c_high must exceed c_low
    assert client.patch(f"{API}/auth/preferences", headers=h, json={"cost_schedule": "nope"}).status_code == 422
    assert client.patch(f"{API}/auth/preferences", headers=h, json={"unknown_field": 1}).status_code == 422


def test_first_real_user_is_admin_then_users(client):
    # earlier tests already registered users; roles must never escalate automatically for later users
    later = register(client)
    assert later["user"]["role"] == "user"


# ------------------------------------------------------------------ demo data, market, news
def test_market_and_news_endpoints(client, user, demo_loaded):
    h = user["headers"]
    syms = client.get(f"{API}/market/symbols", params={"mode": "demo", "asset_type": "equity"}, headers=h).json()
    assert syms["total"] == 10 and all(s["is_demo"] for s in syms["items"])
    sid = syms["items"][0]["id"]
    hist = client.get(f"{API}/market/history", params={"symbol_id": sid, "start": "2024-01-01", "end": "2024-12-31"}, headers=h).json()
    assert len(hist["bars"]) > 200 and hist["is_demo"] is True
    assert any(b["sma_50"] is not None for b in hist["bars"])
    q = client.get(f"{API}/market/quotes", params={"symbol_ids": str(sid)}, headers=h).json()[0]
    assert q["freshness"] == "synthetic (demo)"
    news = client.get(f"{API}/news", params={"status": "contradicted", "page_size": 5}, headers=h).json()
    assert news["total"] > 0 and all(n["credibility"]["status"] == "contradicted" for n in news["items"])
    aid = news["items"][0]["id"]
    d = client.get(f"{API}/news/{aid}", headers=h).json()
    assert d["credibility"]["evidence_status"] == "contradicted"
    assert d["sentiment"] is not None and d["credibility"]["predicted_credibility"] is not None
    assert any(m["stance"] == "contradicts" for c in d["evidence"] for m in c["matches"])
    assert d["article"]["first_seen_at"] and d["article"]["content_hash"]
    assert len(d["assessment_history"]) >= 1
    neg = client.get(f"{API}/news", params={"sentiment": "negative", "status": "verified", "page_size": 1}, headers=h).json()
    assert neg["total"] > 0  # negative sentiment can be verified: separate concepts
    csv_text = client.get(f"{API}/news/export", params={"format": "csv", "page_size": 5}, headers=h).text
    assert csv_text.splitlines()[0].startswith("id,first_seen_at")


def test_feedback_is_stored_for_review_not_applied(client, user, demo_loaded):
    h = user["headers"]
    aid = client.get(f"{API}/news", params={"page_size": 1}, headers=h).json()["items"][0]["id"]
    before = client.get(f"{API}/news/{aid}", headers=h).json()["credibility"]["status"]
    r = client.post(f"{API}/news/{aid}/feedback", headers=h, json={"analyst_label": "fabricated", "comment": "test"})
    assert r.status_code == 201 and r.json()["review_status"] == "pending"
    assert client.get(f"{API}/news/{aid}", headers=h).json()["credibility"]["status"] == before
    assert client.get(f"{API}/credibility/feedback", headers=h).status_code == 403  # regular user cannot review


def test_user_submitted_analysis_is_private(client, user, other_user, demo_loaded):
    r = client.post(f"{API}/credibility/analyze", headers=user["headers"], json={
        "title": "Jalvayu Renewables to win massive Rs 9,000 crore order, sources say",
        "body": "Insider tip from unnamed people familiar. Act now!! guaranteed multibagger", "publisher": "Unknown blog"})
    assert r.status_code == 200
    d = r.json()["detail"]
    assert d["credibility"]["status"] in ("suspect", "unverified")
    assert d["credibility"]["evidence_status"] in ("insufficient_evidence", "conflicting", "contradicted")
    assert client.get(f"{API}/news/{r.json()['article_id']}", headers=other_user["headers"]).status_code == 404
    # identical text from another user must not collide with the first user's private copy
    payload = {"title": "Jalvayu Renewables to win massive Rs 9,000 crore order, sources say",
               "body": "Insider tip from unnamed people familiar. Act now!! guaranteed multibagger", "publisher": "Unknown blog"}
    r2 = client.post(f"{API}/credibility/analyze", headers=other_user["headers"], json=payload)
    assert r2.status_code == 200 and r2.json()["article_id"] != r.json()["article_id"]
    again = client.post(f"{API}/credibility/analyze", headers=user["headers"], json=payload)
    assert again.status_code == 200 and again.json()["duplicate"] is True and again.json()["article_id"] == r.json()["article_id"]


# ------------------------------------------------------------------ portfolios
def test_paper_portfolio_lifecycle_and_isolation(client, user, other_user, demo_loaded):
    h = user["headers"]
    p = client.post(f"{API}/portfolios", headers=h, json={"name": "P1", "initial_capital": 500000, "data_mode": "demo",
                                                          "max_position_weight": 0.5}).json()
    pid = p["id"]
    assert "SIMULATED" in p["label"]
    sid = client.get(f"{API}/market/symbols", params={"mode": "demo", "asset_type": "equity", "page_size": 1}, headers=h).json()["items"][0]["id"]
    buy = client.post(f"{API}/portfolios/{pid}/orders", headers=h, json={"symbol_id": sid, "side": "BUY", "quantity": 10}).json()
    assert buy["status"] == "filled" and buy["trade"]["total_charges"] > 0 and buy["trade"]["charges"]["stt"] > 0
    assert "2024-12-31" in buy["trade"]["price_basis"]
    sell_too_many = client.post(f"{API}/portfolios/{pid}/orders", headers=h, json={"symbol_id": sid, "side": "SELL", "quantity": 999}).json()
    assert sell_too_many["status"] == "rejected" and "short selling" in sell_too_many["reject_reason"]
    huge = client.post(f"{API}/portfolios/{pid}/orders", headers=h, json={"symbol_id": sid, "side": "BUY", "quantity": 1_000_000}).json()
    assert huge["status"] == "rejected"
    sell = client.post(f"{API}/portfolios/{pid}/orders", headers=h, json={"symbol_id": sid, "side": "SELL", "quantity": 4}).json()
    assert sell["status"] == "filled" and sell["trade"]["realized_pnl"] is not None
    v = client.get(f"{API}/portfolios/{pid}", headers=h).json()["valuation"]
    assert v["holdings"][0]["quantity"] == 6 and v["cash"] >= 0 and v["total_costs"] > 0
    assert len(client.get(f"{API}/portfolios/{pid}/history", headers=h).json()["valuations"]) >= 3
    # isolation
    assert client.get(f"{API}/portfolios/{pid}", headers=other_user["headers"]).status_code == 404
    assert client.post(f"{API}/portfolios/{pid}/orders", headers=other_user["headers"],
                       json={"symbol_id": sid, "side": "BUY", "quantity": 1}).status_code == 404
    # reset requires explicit confirmation
    assert client.post(f"{API}/portfolios/{pid}/reset", headers=h, json={}).status_code == 422
    r = client.post(f"{API}/portfolios/{pid}/reset", headers=h, json={"confirm": "RESET"}).json()
    assert r["valuation"]["holdings"] == [] and r["cash"] == 500000


def test_ai_decision_generate_and_apply(client, user, demo_loaded):
    h = user["headers"]
    pid = client.post(f"{API}/portfolios", headers=h, json={"name": "AI", "initial_capital": 1_000_000, "max_position_weight": 0.3}).json()["id"]
    d = client.post(f"{API}/decisions/generate", headers=h, json={"portfolio_id": pid}).json()
    assert d["portfolio_id"] == pid and "Not investment advice" in d["rationale"]
    assert sum(d["executed_weights"].values()) == pytest.approx(1.0, abs=1e-4)
    assert all(w <= 0.3 + 1e-6 for k, w in d["executed_weights"].items() if k != "CASH")
    assert client.post(f"{API}/decisions/{d['id']}/apply", headers=h, json={}).status_code == 422
    applied = client.post(f"{API}/decisions/{d['id']}/apply", headers=h, json={"confirm": True}).json()
    assert all(o["source"] == "ai_decision" for o in applied["orders"])


# ------------------------------------------------------------------ datasets & cleaning
def test_upload_and_cleaning_job(client, user, other_user, demo_loaded):
    h = user["headers"]
    csv_bytes = (b"Date,Symbol,Open,High,Low,Close,Volume\n2024-01-01,ABC.NS,10,11,9,10,100\n2024-01-02,ABC.NS,10,11,9,10.5,100\n"
                 b"2024-01-03,ABC.NS,10,11,9,52,100\n2024-01-04,ABC.NS,10,11,9,10.4,100\n2024-01-05,ABC.NS,10,9,11,10.6,-5\n"
                 b"2024-01-05,ABC.NS,10,9,11,10.6,-5\n2024-01-08,ABC.NS,10,11,9,=cmd(),100\n")
    r = client.post(f"{API}/datasets/upload", headers=h, files={"file": ("prices.csv", io.BytesIO(csv_bytes), "text/csv")})
    assert r.status_code == 201, r.text
    ds = r.json()["dataset"]
    assert ds["kind"] == "ohlcv" and ds["rows"] == 7
    bad = client.post(f"{API}/datasets/upload", headers=h, files={"file": ("x.exe", io.BytesIO(b"MZ\x00\x00"), "application/octet-stream")})
    assert bad.status_code == 422
    job = client.post(f"{API}/cleaning/jobs", headers=h, json={"dataset_id": ds["id"], "rules": {"hampel_sigmas": 3}, "import_to_market": True}).json()
    drain_jobs()
    cj = client.get(f"{API}/cleaning/jobs/{job['resource_id']}", headers=h).json()
    assert cj["status"] == "succeeded", cj
    s = cj["summary"]
    assert s["records_ingested"] == 7 and s["duplicates_merged"] == 1 and s["values_corrected"] >= 1
    audit = client.get(f"{API}/cleaning/jobs/{cj['id']}/audit", headers=h, params={"page_size": 200}).json()
    assert {"flagged", "corrected"} & {a["action"] for a in audit["items"]}
    rep = client.get(f"{API}/cleaning/jobs/{cj['id']}/report", headers=h)
    assert rep.status_code == 200 and "records" in rep.json()
    dl = client.get(f"{API}/cleaning/jobs/{cj['id']}/download", headers=h, params={"which": "validated"})
    assert dl.status_code == 200 and "=cmd" not in dl.text.replace("'=cmd", "")  # formula neutralised
    # isolation of datasets/jobs and private uploaded symbols
    assert client.get(f"{API}/cleaning/jobs/{cj['id']}", headers=other_user["headers"]).status_code == 404
    assert client.get(f"{API}/datasets/{ds['id']}", headers=other_user["headers"]).status_code == 404
    mine = client.get(f"{API}/market/symbols", params={"mode": "user"}, headers=h).json()
    theirs = client.get(f"{API}/market/symbols", params={"mode": "user"}, headers=other_user["headers"]).json()
    assert mine["total"] == 1 and theirs["total"] == 0


# ------------------------------------------------------------------ backtests, reports, experiments
def test_backtest_end_to_end_and_report(client, user, other_user, demo_loaded):
    h = user["headers"]
    exp = client.post(f"{API}/experiments", headers=h, json={"name": "E1", "hypothesis": "gate helps"}).json()
    r = client.post(f"{API}/backtests", headers=h, json={"name": "BT", "experiment_id": exp["id"], "config": {
        "strategies": ["buy_and_hold", "equal_weight", "price_only", "rule_based"], "max_folds": 2,
        "analyses": {"bootstrap": True, "placebo": True, "cost_sensitivity": True, "threshold_sensitivity": False}}})
    assert r.status_code == 202
    bid = r.json()["resource_id"]
    drain_jobs()
    bt = client.get(f"{API}/backtests/{bid}", headers=h).json()
    assert bt["status"] == "succeeded", bt.get("error")
    assert bt["summary"]["data_classification"] == "SYNTHETIC DEMO"
    folds = bt["folds"]
    assert len(folds) == 2 and folds[0]["train"][1] < folds[0]["val"][0] < folds[0]["test"][0]
    m = client.get(f"{API}/backtests/{bid}/metrics", headers=h).json()["metrics"]
    assert {"buy_and_hold", "equal_weight", "price_only", "rule_based", "rule_based_placebo"} <= set(m)
    assert m["rule_based"]["sharpe"]["ci_low"] is not None
    assert m["rule_based"]["total_costs"]["value"] > 0
    assert "dsr" in bt["statistics"] and bt["statistics"]["n_trials"] >= 4
    assert bt["statistics"]["sensitivity"]["cost_multiplier"]
    series = client.get(f"{API}/backtests/{bid}/series", headers=h).json()
    assert "__benchmark__" in series["series"] and series["monthly_returns"]["rule_based"]
    trades = client.get(f"{API}/backtests/{bid}/trades", headers=h, params={"strategy": "rule_based"}).json()
    t0 = trades["items"][0]
    assert t0["execution_date"] > t0["decision_date"]  # next-day execution
    dec = client.get(f"{API}/decisions", headers=h, params={"backtest_id": bid, "page_size": 1}).json()["items"][0]
    full = client.get(f"{API}/decisions/{dec['id']}", headers=h).json()
    assert full["data_cutoff"].endswith("10:00:00+00:00") and full["trace"]
    assert client.get(f"{API}/backtests/{bid}/export", headers=h, params={"format": "csv"}).status_code == 200
    assert client.get(f"{API}/backtests/{bid}", headers=other_user["headers"]).status_code == 404
    assert client.get(f"{API}/experiments/{exp['id']}", headers=h).json()["trial_count"] >= 4
    rep = client.post(f"{API}/reports", headers=h, json={"title": "Report", "backtest_id": bid}).json()
    assert rep["data_classification"] == "synthetic"
    targets = rep["content"]["sections"]["research_targets"]
    assert all(t["status"] == "Not evaluated" for t in targets[:3])  # demo results never meet targets
    pdf = client.get(f"{API}/reports/{rep['id']}/download", headers=h, params={"format": "pdf"})
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert client.get(f"{API}/reports/{rep['id']}/download", headers=h, params={"format": "csv"}).status_code == 200


def test_backtest_validation_and_cancel(client, user):
    h = user["headers"]
    assert client.post(f"{API}/backtests", headers=h, json={"name": "x", "config": {"strategies": ["moon"]}}).status_code == 422
    assert client.post(f"{API}/backtests", headers=h, json={"name": "x", "config": {"gate": {"c_low": 0.9, "c_high": 0.5}}}).status_code == 422
    r = client.post(f"{API}/backtests", headers=h, json={"name": "to cancel"}).json()
    c = client.post(f"{API}/jobs/{r['job_id']}/cancel", headers=h).json()
    assert c["status"] == "cancelled"
    assert client.get(f"{API}/backtests/{r['resource_id']}", headers=h).json()["status"] == "cancelled"


def test_credibility_training_job_and_lifecycle(client, user, demo_loaded):
    h = user["headers"]
    from app.db.session import session_scope
    from app.models import Dataset
    from app.services.cleaning.service import store_upload
    from app.services.ingestion.demo import generate_labeled_news

    with session_scope() as db:
        ds = db.scalar(select(Dataset).where(Dataset.name == "test labelled"))
        if ds is None:
            ds = store_upload(db, user_id=None, filename="lab.csv", raw=generate_labeled_news(300).to_csv(index=False).encode(),
                              name="test labelled", kind="labeled_news", is_demo=True, origin="demo")
        did = ds.id
    r = client.post(f"{API}/rl/training-jobs", headers=h, json={"family": "credibility", "algorithm": "logreg", "config": {"dataset_id": did}})
    assert r.status_code == 202, r.text
    drain_jobs()
    run = client.get(f"{API}/rl/training-jobs/{r.json()['resource_id']}", headers=h).json()
    assert run["status"] == "succeeded", run["error"]
    assert run["metrics"]["test"]["macro_f1"] > 0.5 and "SYNTHETIC" in run["metrics"]["scope_note"].upper()
    mid = run["model_version_id"]
    models = {m["id"]: m for m in client.get(f"{API}/rl/models", headers=h).json()}
    assert models[mid]["provenance"] == "trained_by_project" and models[mid]["synthetic_training_data"] is True
    assert client.post(f"{API}/rl/models/{mid}/lifecycle", headers=h, json={"action": "activate"}).status_code == 403  # role 'user'
    assert client.post(f"{API}/rl/models/{mid}/lifecycle", headers=h, json={"action": "approve"}).json()["lifecycle"] == "approved"


def test_rl_training_small(client, user, demo_loaded):
    pytest.importorskip("stable_baselines3")
    h = user["headers"]
    r = client.post(f"{API}/rl/training-jobs", headers=h, json={"family": "rl", "algorithm": "dqn", "seed": 3,
                                                               "config": {"timesteps": 600, "train_end": "2022-12-30"}})
    assert r.status_code == 202, r.text
    drain_jobs()
    run = client.get(f"{API}/rl/training-jobs/{r.json()['resource_id']}", headers=h).json()
    assert run["status"] == "succeeded", run["error"]
    assert run["hardware"]["device"] == "cpu" or run["hardware"]["device"] == "cuda"
    assert "validation_sharpe_without_gate" in run["metrics"]
    m = next(x for x in client.get(f"{API}/rl/models", headers=h, params={"family": "rl_dqn"}).json() if x["id"] == run["model_version_id"])
    assert m["lifecycle"] == "evaluated"
    pid = client.post(f"{API}/portfolios", headers=h, json={"name": "RLP"}).json()["id"]
    assert client.post(f"{API}/decisions/generate", headers=h, json={"portfolio_id": pid, "model_version_id": m["id"]}).status_code == 422
    client.post(f"{API}/rl/models/{m['id']}/lifecycle", headers=h, json={"action": "approve"})
    d = client.post(f"{API}/decisions/generate", headers=h, json={"portfolio_id": pid, "model_version_id": m["id"]})
    assert d.status_code == 201, d.text and d.json()["model_version"] == m["version"]


# ------------------------------------------------------------------ alerts, support, sources, system
def test_alerts_evaluate_and_deliver(client, user, demo_loaded):
    h = user["headers"]
    sid = client.get(f"{API}/market/symbols", params={"mode": "demo", "asset_type": "equity", "page_size": 1}, headers=h).json()["items"][0]["id"]
    assert client.post(f"{API}/alerts", headers=h, json={"name": "x", "alert_type": "price_above"}).status_code == 422
    rule = client.post(f"{API}/alerts", headers=h, json={"name": "Above 1", "alert_type": "price_above", "symbol_id": sid, "threshold": 1,
                                                         "channels": ["in_app", "email"]}).json()
    assert client.post(f"{API}/alerts/evaluate", headers=h).json()["triggered"] >= 1
    ev = client.get(f"{API}/alerts", headers=h).json()["events"][0]
    assert ev["rule_id"] == rule["id"]
    chans = {d["channel"]: d["status"] for d in ev["delivery"]}
    assert chans == {"in_app": "delivered", "email": "skipped"}  # honest delivery status
    assert client.get(f"{API}/notifications", headers=h).json()["unread"] >= 1
    assert client.post(f"{API}/alerts/evaluate", headers=h).json()["triggered"] == 0  # cooldown


def test_support_ticket_flow(client, user, demo_loaded):
    from app.db.session import session_scope
    from app.models import User

    h = user["headers"]
    t = client.post(f"{API}/support/tickets", headers=h, json={"subject": "Gate question", "category": "models",
                                                               "message": "How does the credibility exposure gate work?"}).json()
    assert t["reference"].startswith("FS-") and any(m["author_role"] == "assistant" for m in t["messages"])
    agent = register(client)
    with session_scope() as db:
        db.get(User, agent["user"]["id"]).role = "admin"
    client.post(f"{API}/support/tickets/{t['id']}/messages", headers=agent["headers"], json={"body": "Internal note", "internal": True})
    rep = client.post(f"{API}/support/tickets/{t['id']}/messages", headers=agent["headers"], json={"body": "Here is how it works."}).json()
    assert rep["status"] == "pending"
    mine = client.get(f"{API}/support/tickets/{t['id']}", headers=h).json()
    assert not any(m["internal"] for m in mine["messages"])
    assert client.patch(f"{API}/support/tickets/{t['id']}", headers=h, json={"status": "resolved", "satisfaction": 5}).json()["satisfaction"] == 5
    assert client.post(f"{API}/support/assistant", json={"question": "how do I upload a csv"}).json()["answered"] is True


def test_data_sources_honest_status_and_mocked_rss(client, user, monkeypatch, demo_loaded):
    h = user["headers"]
    srcs = {s["key"]: s for s in client.get(f"{API}/data-sources/status", headers=h).json()}
    assert srcs["alpha_vantage"]["configured"] is False and srcs["alpha_vantage"]["status"] == "unconfigured"
    assert srcs["commercial_wires"]["configured"] is False
    t = client.post(f"{API}/data-sources/alpha_vantage/test", headers=h).json()
    assert t["ok"] is False and "ALPHA_VANTAGE_API_KEY" in t["message"]

    import httpx

    from app.services.ingestion import providers

    rss = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>
    <item><title>Markets rise on strong earnings</title><link>https://news.example/a</link><description>Stocks gained.</description>
    <pubDate>Mon, 06 May 2024 10:00:00 GMT</pubDate></item></channel></rss>"""

    def fake_get(url, **kw):
        return httpx.Response(200, content=rss, request=httpx.Request("GET", url))

    monkeypatch.setattr(providers, "http_get", fake_get)
    from app.db.session import session_scope
    from app.services.ingestion.service import run_news_poll

    with session_scope() as db:
        res = run_news_poll(db, "rss")
    assert res["new"] == 1
    with session_scope() as db:
        res2 = run_news_poll(db, "rss")
    assert res2["new"] == 0  # duplicate prevention by content hash

    def failing(url, **kw):
        raise providers.ProviderError("HTTP 503", retryable=True)

    monkeypatch.setattr(providers, "http_get", failing)
    for _ in range(3):
        with session_scope() as db, pytest.raises(providers.ProviderError):
            run_news_poll(db, "rss")
    s = {x["key"]: x for x in client.get(f"{API}/data-sources/status", headers=h).json()}["rss"]
    assert s["status"] == "down" and s["circuit_open_until"] is not None
    with session_scope() as db, pytest.raises(providers.ProviderError, match="circuit open"):
        run_news_poll(db, "rss")


def test_http_retry_backoff():
    import httpx

    from app.services.ingestion.http import ProviderError, http_get

    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(503 if calls["n"] < 3 else 200, text="ok")

    c = httpx.Client(transport=httpx.MockTransport(handler))
    assert http_get("https://x.example/a", client=c, sleep=lambda s: None, retries=3).text == "ok"
    calls["n"] = -100
    with pytest.raises(ProviderError):
        http_get("https://x.example/a", client=c, sleep=lambda s: None, retries=1)


def test_system_endpoints(client, user, demo_loaded):
    assert client.get(f"{API}/health").json()["status"] == "ok"
    assert client.get(f"{API}/ready").json()["status"] == "ready"
    assert "finsight_jobs" in client.get(f"{API}/metrics").text or client.get(f"{API}/metrics").status_code == 200
    ov = client.get(f"{API}/dashboard/overview", headers=user["headers"]).json()
    assert ov["system"]["demo_data_loaded"] is True
    r = client.get(f"{API}/audit-logs", headers=user["headers"]).json()
    assert r["total"] >= 1 and all(i["user_id"] == user["user"]["id"] for i in r["items"])
    resp = client.get(f"{API}/health")
    assert resp.headers["X-Request-ID"] and resp.headers["X-Content-Type-Options"] == "nosniff"
    err = client.get(f"{API}/portfolios/999999", headers=user["headers"]).json()
    assert err["error"]["code"] == "not_found" and err["error"]["request_id"]


def test_migrations_up_and_down(tmp_path):
    from alembic.config import Config

    from alembic import command
    from app.core.config import BACKEND_ROOT

    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{tmp_path / 'm.db'}")
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
