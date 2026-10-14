from __future__ import annotations

import csv
import io
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import DB, CurrentUser, Page, require_role
from app.api.v1.news import AnalyzeIn, analyze_text, get_news
from app.core.errors import NotFound
from app.core.events import audit
from app.db.base import utcnow
from app.models import AnalystFeedback, ModelVersion, NewsArticle, User
from app.security.safety import csv_safe
from app.services.reporting.reports import credibility_overview, research_targets
from app.services.sentiment.aggregation import AggregationParams
from app.services.sentiment.models import sentiment_status

router = APIRouter(prefix="/credibility", tags=["credibility"])


@router.post("/analyze")
def analyze(body: AnalyzeIn, db: DB, user: CurrentUser) -> dict:
    """Analyse a user-supplied article. It is stored privately (visible only to the submitter) with full provenance."""
    res = analyze_text(db, user, body)
    return {"article_id": res["article_id"], "duplicate": res["duplicate"], "detail": get_news(res["article_id"], db, user)}


@router.get("/results")
def results(db: DB, _: CurrentUser) -> dict:
    return credibility_overview(db)


@router.get("/evaluations")
def evaluations(db: DB, _: CurrentUser) -> dict:
    models = db.scalars(select(ModelVersion).where(ModelVersion.family == "credibility").order_by(ModelVersion.created_at.desc())).all()
    return {
        "models": [{"id": m.id, "name": m.name, "version": m.version, "provenance": m.provenance, "lifecycle": m.lifecycle, "is_active": m.is_active,
                    "training_data": m.training_data, "synthetic": m.training_data_is_synthetic, "metrics": m.metrics, "notes": m.notes,
                    "created_at": m.created_at.isoformat()} for m in models],
        "research_targets": research_targets(db),
        "overview": credibility_overview(db),
    }


@router.get("/models/status")
def model_status(db: DB, _: CurrentUser) -> dict:
    active = db.scalar(select(ModelVersion).where(ModelVersion.family == "credibility", ModelVersion.is_active.is_(True)))
    return {
        "sentiment": sentiment_status(),
        "credibility": {"active": None if not active else {"id": active.id, "name": active.name, "version": active.version,
                                                           "provenance": active.provenance, "synthetic_training_data": active.training_data_is_synthetic,
                                                           "lifecycle": active.lifecycle},
                        "fallback": "credibility-heuristic (uncalibrated baseline)" if not active else None},
        "nli": {"configured": False, "note": "Optional NLI model not configured; rule-based stance detection is used."},
        "aggregation_defaults": AggregationParams().as_dict(),
    }


@router.get("/feedback")
def feedback_queue(db: DB, page: Page = Depends(), status: Literal["pending", "accepted", "rejected", "all"] = "pending",
                   _: User = Depends(require_role("admin", "analyst"))) -> dict:
    q = select(AnalystFeedback, NewsArticle.title).join(NewsArticle, NewsArticle.id == AnalystFeedback.article_id)
    if status != "all":
        q = q.where(AnalystFeedback.review_status == status)
    res = page.apply(db, q.order_by(AnalystFeedback.id.desc()), lambda r: r)
    res["items"] = [{"id": f.id, "article_id": f.article_id, "title": t, "analyst_label": f.analyst_label, "original_status": f.original_status,
                     "original_score": f.original_score, "comment": f.comment, "evidence_url": f.evidence_url, "review_status": f.review_status,
                     "model_version": f.model_version, "user_id": f.user_id, "created_at": f.created_at.isoformat()} for f, t in res["items"]]
    return res


class ReviewIn(BaseModel):
    review_status: Literal["accepted", "rejected"]


@router.post("/feedback/{fid}/review")
def review_feedback(fid: int, body: ReviewIn, db: DB, user: User = Depends(require_role("admin", "analyst"))) -> dict:
    f = db.get(AnalystFeedback, fid)
    if f is None:
        raise NotFound("feedback not found")
    f.review_status = body.review_status
    f.reviewed_by = user.id
    f.reviewed_at = utcnow()
    # an accepted label updates the source's Beta posterior (paper Eq. 10); a rejected one removes its effect
    from app.services.credibility.stacking import record_analyst_label

    if body.review_status == "accepted":
        record_analyst_label(db, f)
    audit(db, "feedback.review", user_id=user.id, resource_type="feedback", resource_id=fid, details={"status": body.review_status})
    db.commit()
    return {"id": f.id, "review_status": f.review_status}


@router.get("/feedback/export")
def export_reviewed(db: DB, _: User = Depends(require_role("admin", "analyst"))) -> Response:
    """Accepted feedback as a labelled CSV (title, body, label) for a *controlled* retraining run. Kept separate from evaluation labels."""
    rows = db.execute(select(AnalystFeedback, NewsArticle).join(NewsArticle, NewsArticle.id == AnalystFeedback.article_id)
                      .where(AnalystFeedback.review_status == "accepted", AnalystFeedback.analyst_label != "unsure")).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["title", "body", "publisher", "url", "label", "feedback_id", "is_demo"])
    for f, a in rows:
        w.writerow([csv_safe(a.title), csv_safe(a.body), csv_safe(a.publisher), csv_safe(a.url or ""),
                    "credible" if f.analyst_label == "credible" else "not_credible", f.id, a.is_demo])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="reviewed_feedback.csv"'})



# ------------------------------------------------------------------------------- Eq. 10 / Eq. 11
class StackerTrainIn(BaseModel):
    data: Literal["demo", "real"] = "demo"
    activate: bool = True
    C: float = 1.0
    seed: int = 42


def _stacker_out(mv: ModelVersion | None) -> dict | None:
    if mv is None:
        return None
    return {"id": mv.id, "version": mv.version, "is_active": mv.is_active, "lifecycle": mv.lifecycle, "training_data": mv.training_data,
            "synthetic": mv.training_data_is_synthetic, "metrics": mv.metrics, "notes": mv.notes, "created_at": mv.created_at.isoformat()}


@router.get("/stacker")
def stacker_status(db: DB, _: CurrentUser) -> dict:
    """The combination model of paper Eq. 11 currently in use, its coefficients and evaluation."""
    from app.services.credibility.stacking import FAMILY, FEATURES, PRIOR_COEF, get_stacker

    st = get_stacker(db)
    versions = db.scalars(select(ModelVersion).where(ModelVersion.family == FAMILY).order_by(ModelVersion.id.desc()).limit(10)).all()
    return {"active": {"name": st.name, "version": st.version, "trained": st.trained, "calibrated": st.calibrated,
                       "coefficients": st.coef},
            "features": FEATURES, "prior_coefficients": PRIOR_COEF, "theta": AggregationParams().theta,
            "versions": [_stacker_out(v) for v in versions],
            "equation": "c_k = sigma(b0 + b1 logit(p_text) + b2 V+ + b3 V- + b4 logit(q_source) + b5' x_ctx), isotonic-calibrated"}


@router.post("/stacker/train", status_code=201)
def stacker_train(body: StackerTrainIn, db: DB, user: User = Depends(require_role("admin", "analyst"))) -> dict:
    """Fit Eq. 11 on labelled articles (time split 60/20/20). Re-run 'reprocess news' afterwards to rescore articles."""
    from app.core.errors import AppError
    from app.services.credibility.stacking import activate_stacker, train_stacker

    try:
        mv = train_stacker(db, is_demo=body.data == "demo", seed=body.seed, C=body.C, user_id=user.id)
    except ValueError as e:
        raise AppError(str(e), status_code=422, code="insufficient_labels")
    if body.activate:
        activate_stacker(db, mv)
    audit(db, "credibility.stacker.train", user_id=user.id, resource_type="model", resource_id=mv.id,
          details={"data": body.data, "activated": body.activate})
    db.commit()
    return _stacker_out(mv)


@router.get("/sources")
def source_reputations(db: DB, _: CurrentUser, demo: bool | None = None, limit: int = 100) -> list[dict]:
    """Track record of each publisher: Beta posterior of its genuine-item rate (paper Eq. 10), as of now."""
    from sqlalchemy import func

    from app.models import SourceReputationEvent
    from app.services.credibility.stacking import norm_source, source_posterior

    q = select(NewsArticle.publisher, func.count(NewsArticle.id)).group_by(NewsArticle.publisher)
    if demo is not None:
        q = q.where(NewsArticle.is_demo.is_(demo))
    out = []
    now = utcnow()
    for pub, n in db.execute(q.order_by(func.count(NewsArticle.id).desc()).limit(min(limit, 500))).all():
        post = source_posterior(db, pub, now)
        last = db.scalar(select(func.max(SourceReputationEvent.at)).where(SourceReputationEvent.source == norm_source(pub)))
        out.append({"publisher": pub, "articles": int(n), **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in post.items()},
                    "last_outcome_at": last.isoformat() if last else None})
    return out


@router.get("/clusters")
def clusters(db: DB, _: CurrentUser, hours: float = 48, min_items: int = 3, demo: bool | None = None,
             as_of: str | None = None) -> dict:
    """Bursts of low-credibility items about a single stock (paper Section 3.8 alerts view)."""
    from datetime import datetime

    from app.core.errors import AppError
    from app.services.credibility.clusters import misinformation_clusters

    if not (1 <= hours <= 24 * 90 and 2 <= min_items <= 50):
        raise AppError("hours must be 1..2160 and min_items 2..50", status_code=422, code="validation_error")
    now = None
    if as_of:
        try:
            now = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
        except ValueError:
            raise AppError("as_of must be an ISO timestamp", status_code=422, code="validation_error")
        if now.tzinfo is None:
            raise AppError("as_of must include a timezone", status_code=422, code="validation_error")
    theta = AggregationParams().theta
    return {"hours": hours, "min_items": min_items, "theta": theta, "as_of": (now or utcnow()).isoformat(),
            "clusters": misinformation_clusters(db, hours=hours, min_items=min_items, theta=theta, demo=demo, now=now)}
