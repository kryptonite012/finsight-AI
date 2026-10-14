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

