"""Credibility layer as specified in the research paper: Eq. 10 source reputation and Eq. 11 stacked credibility."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from conftest import register
from sqlalchemy import select

from app.db.session import session_scope
from app.models import AnalystFeedback, CredibilityAssessment, NewsArticle, User
from app.services.credibility.stacking import (
    PRIOR_COEF,
    Stacker,
    evaluate,
    record_analyst_label,
    record_outcome,
    source_posterior,
    stack_inputs,
)

API = "/api/v1"
T0 = datetime(2026, 1, 5, 10, tzinfo=UTC)


def _article(db, publisher: str, title: str) -> NewsArticle:  # noqa: ANN001
    from app.services.ingestion.service import insert_article

    return insert_article(db, title=title, body=title, url=None, publisher=publisher, source_key="test", published_at=T0,
                          first_seen_at=T0, retrieval_method="test")


def test_source_posterior_is_beta_and_point_in_time():
    with session_scope() as db:
        pub = "Example Reputation Wire"
        assert source_posterior(db, pub, T0)["q_hat"] == pytest.approx(0.5)  # unknown source: Beta(2,2) prior
        arts = [_article(db, pub, f"Reputation test item {i}") for i in range(4)]
        for i, a in enumerate(arts[:3]):
            record_outcome(db, a, "genuine", "evidence", T0 + timedelta(days=i))
        record_outcome(db, arts[3], "false", "evidence", T0 + timedelta(days=10))
        db.flush()
        mid = source_posterior(db, pub, T0 + timedelta(days=5))
        assert (mid["genuine"], mid["false"]) == (3, 0) and mid["q_hat"] == pytest.approx((2 + 3) / (4 + 3))
        late = source_posterior(db, pub, T0 + timedelta(days=11))
        assert late["q_hat"] == pytest.approx((2 + 3) / (4 + 4))  # Eq. 10
        # an analyst label overrides the evidence outcome, and later evidence cannot overwrite it
        u = User(email="rep-analyst@finsight.example", password_hash="x", role="analyst")
        db.add(u)
        db.flush()
        fb = AnalystFeedback(article_id=arts[0].id, user_id=u.id, original_status="verified", model_version="t",
                             analyst_label="misleading", review_status="accepted", reviewed_at=T0 + timedelta(days=1))
        db.add(fb)
        db.flush()
        record_analyst_label(db, fb)
        record_outcome(db, arts[0], "genuine", "evidence", T0 + timedelta(days=12))
        db.flush()
        after = source_posterior(db, pub, T0 + timedelta(days=13))
        assert (after["genuine"], after["false"]) == (2, 2)


def test_stacker_equation_11_directions():
    st = Stacker()
    ctx = {"liquidity": 0.0, "small_cap": 0.0, "reshare_burst": 0.0}
    neutral = st.predict(stack_inputs(0.5, "insufficient_evidence", 0.5, ctx))
    supported = st.predict(stack_inputs(0.5, "supported", 0.5, ctx))
    refuted = st.predict(stack_inputs(0.5, "contradicted", 0.5, ctx))
    assert refuted < 0.5 <= neutral < supported  # no evidence is neutral, never a penalty
    assert st.predict(stack_inputs(0.5, "insufficient_evidence", 0.9, ctx)) > neutral  # good track record helps
    illiquid = st.predict(stack_inputs(0.5, "insufficient_evidence", 0.5, {"liquidity": -2.0, "small_cap": 1.0, "reshare_burst": 2.0}))
    assert illiquid < neutral  # context prior: the same claim is more suspicious about a thin small cap
    assert set(st.contributions(stack_inputs(0.5, "supported", 0.5, ctx))) <= set(PRIOR_COEF)


def test_evaluate_reports_paper_metrics():
    y = np.array([1, 1, 1, 0, 0, 1, 0, 1])
    p = np.array([0.9, 0.8, 0.4, 0.1, 0.3, 0.7, 0.6, 0.95])
    m = evaluate(y, p, 0.5, ["large", "large", "small", "small", "mid", "mid", "large", "small"])
    assert {"macro_f1", "precision_misleading", "recall_misleading", "pr_auc_misleading", "ece", "fpr_by_market_cap_band"} <= set(m)
    assert m["recall_misleading"] == pytest.approx(2 / 3)
    assert m["fpr_by_market_cap_band"]["small"]["false_positive_rate"] == pytest.approx(0.5)


def test_assessment_uses_stacker_and_records_inputs(client, demo_loaded):
    with session_scope() as db:
        ca = db.scalar(select(CredibilityAssessment).where(CredibilityAssessment.evidence_status == "contradicted").limit(1))
        assert ca is not None
        x = ca.features["stack_inputs"]
        assert x["v_minus"] == 1.0 and ca.aggregate_confidence < 0.5
        assert "source_posterior" in ca.features and ca.explanation["stacker"]["c_k"] == ca.aggregate_confidence


def test_stacker_training_endpoint_on_demo_labels(client, demo_loaded):
    u = register(client)
    with session_scope() as db:
        db.get(User, u["user"]["id"]).role = "analyst"
    r = client.post(f"{API}/credibility/stacker/train", headers=u["headers"], json={"data": "demo", "activate": True})
    assert r.status_code == 201, r.text
    m = r.json()["metrics"]
    assert r.json()["synthetic"] and m["split"]["method"].startswith("time")
    assert {"pr_auc_misleading", "ece", "fpr_by_market_cap_band"} <= set(m["test"]) and "median_minutes" in m["time_to_correct_flag"]
    st = client.get(f"{API}/credibility/stacker", headers=u["headers"]).json()
    assert st["active"]["trained"] and st["active"]["calibrated"] and st["theta"] == 0.5
    srcs = client.get(f"{API}/credibility/sources", headers=u["headers"], params={"demo": True}).json()
    assert srcs and all(0 < s["q_hat"] < 1 for s in srcs)
    # leave the documented prior active for other tests
    from app.services.credibility.stacking import clear_stacker_cache

    with session_scope() as db:
        from app.models import ModelVersion

        for mv in db.scalars(select(ModelVersion).where(ModelVersion.family == "credibility_stacker")):
            mv.is_active = False
    clear_stacker_cache()


def test_misinformation_clusters_and_alert(client, demo_loaded):
    from sqlalchemy import func

    from app.models import AlertRule
    from app.services.alerts import evaluate_rule

    with session_scope() as db:
        last = db.scalar(select(func.max(NewsArticle.first_seen_at)).where(NewsArticle.is_demo.is_(True)))
    from app.services.credibility.clusters import misinformation_clusters

    h = register(client)["headers"]
    r = client.get(f"{API}/credibility/clusters", headers=h,
                   params={"hours": 24 * 90, "min_items": 3, "demo": True, "as_of": last.isoformat()})
    assert r.status_code == 200 and isinstance(r.json()["clusters"], list)
    # synthetic fabricated items are spread out (months apart), so detection is checked over the whole sample
    with session_scope() as db:
        found = misinformation_clusters(db, hours=24 * 2000, min_items=3, demo=True, now=last)
    assert found, "low-credibility items about the same stock should be grouped"
    c = found[0]
    assert c["low_credibility_items"] >= 3 and c["mean_credibility"] < 0.5 and all(i["credibility"] < 0.5 for i in c["items"])
    assert client.get(f"{API}/credibility/clusters", headers=h, params={"hours": 0}).status_code == 422
    with session_scope() as db:
        from app.db.base import utcnow
        from app.models import ArticleTicker, Symbol

        sym = db.scalar(select(Symbol).where(Symbol.is_demo.is_(True), Symbol.asset_type == "equity").limit(1))
        now = utcnow()
        for i in range(3):  # a fresh burst of low-credibility items about one stock
            a = _article(db, f"Burst Blog {i}", f"Cluster burst item {i} about {sym.name}")
            a.first_seen_at = now - timedelta(hours=i + 1)
            db.add(ArticleTicker(article_id=a.id, symbol_id=sym.id, relevance=1.0, method="query"))
            db.add(CredibilityAssessment(article_id=a.id, as_of=a.first_seen_at, created_at=now, model_name="t", model_version="t",
                                         evidence_status="insufficient_evidence", confidence_level="low", status="suspect",
                                         aggregate_confidence=0.1))
        u = User(email="cluster-alert@finsight.example", password_hash="x")
        db.add(u)
        db.flush()
        rule = AlertRule(user_id=u.id, name="Pump watch", alert_type="misinformation_cluster", symbol_id=sym.id, threshold=3,
                         channels=["in_app"], enabled=True, cooldown_minutes=0, state={})
        db.add(rule)
        db.flush()
        ev = evaluate_rule(db, rule)
        assert ev is not None and sym.ticker in ev.message
        assert evaluate_rule(db, rule) is None  # the same burst fires once
