from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, time, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import Integer, cast, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import DB, CurrentUser, Page, require_role
from app.core import ratelimit
from app.core.errors import Conflict, NotFound
from app.core.events import audit
from app.core.timeutil import IST
from app.db.base import utcnow
from app.models import (
    AnalystFeedback,
    ArticleTicker,
    ClaimEvidence,
    CredibilityAssessment,
    EvidenceDocument,
    ExtractedClaim,
    NewsArticle,
    SavedArticle,
    SentimentAssessment,
    Symbol,
    User,
)
from app.security.safety import csv_safe
from app.services.credibility.pipeline import process_article
from app.services.ingestion.service import insert_article

router = APIRouter(prefix="/news", tags=["news"])


def _visible(user: User):  # type: ignore[no-untyped-def]
    return or_(NewsArticle.uploaded_by.is_(None), NewsArticle.uploaded_by == user.id)


def get_article(db: Session, user: User, aid: int) -> NewsArticle:
    a = db.get(NewsArticle, aid)
    if a is None or (a.uploaded_by is not None and a.uploaded_by != user.id):
        raise NotFound("article not found")
    return a


def _latest_ids(model: Any):  # type: ignore[no-untyped-def]
    return select(func.max(model.id).label("mid")).group_by(model.article_id).subquery()


def latest_cred(db: Session, aid: int) -> CredibilityAssessment | None:
    return db.scalar(select(CredibilityAssessment).where(CredibilityAssessment.article_id == aid).order_by(CredibilityAssessment.as_of.desc(), CredibilityAssessment.id.desc()).limit(1))


def latest_sent(db: Session, aid: int) -> SentimentAssessment | None:
    return db.scalar(select(SentimentAssessment).where(SentimentAssessment.article_id == aid).order_by(SentimentAssessment.id.desc()).limit(1))


def cred_out(ca: CredibilityAssessment | None) -> dict[str, Any] | None:
    if ca is None:
        return None
    return {"id": ca.id, "as_of": ca.as_of.isoformat(), "status": ca.status, "model_name": ca.model_name, "model_version": ca.model_version,
            "model_is_calibrated": ca.model_is_calibrated, "model_trained_on": ca.model_trained_on,
            "predicted_credibility": ca.predicted_credibility, "credibility_score": ca.credibility_score, "evidence_status": ca.evidence_status,
            "evidence_support_score": ca.evidence_support_score, "verification_coverage": ca.verification_coverage,
            "source_reputation": ca.source_reputation, "confidence_level": ca.confidence_level, "uncertainty": ca.uncertainty,
            "aggregate_confidence": ca.aggregate_confidence, "features": ca.features, "explanation": ca.explanation,
            "pipeline_version": ca.pipeline_version}


def sent_out(sa: SentimentAssessment | None) -> dict[str, Any] | None:
    if sa is None:
        return None
    return {"model_name": sa.model_name, "model_version": sa.model_version, "is_fallback": sa.is_fallback, "p_positive": round(sa.p_positive, 4),
            "p_negative": round(sa.p_negative, 4), "p_neutral": round(sa.p_neutral, 4), "polarity": round(sa.polarity, 4), "label": sa.label,
            "explanation": sa.explanation}


def article_row(a: NewsArticle, ca: CredibilityAssessment | None, sa: SentimentAssessment | None, tickers: list[str]) -> dict[str, Any]:
    return {"id": a.id, "title": a.title, "summary": a.body[:280], "publisher": a.publisher, "url": a.url, "source_key": a.source_key,
            "published_at": a.published_at.isoformat() if a.published_at else None, "first_seen_at": a.first_seen_at.isoformat(),
            "is_demo": a.is_demo, "is_duplicate": a.duplicate_of_id is not None, "cluster_size": a.cluster_size, "tickers": tickers,
            "processing_status": a.processing_status,
            "credibility": None if ca is None else {"status": ca.status, "score": ca.credibility_score, "predicted": ca.predicted_credibility,
                                                    "evidence_status": ca.evidence_status, "confidence_level": ca.confidence_level,
                                                    "calibrated": ca.model_is_calibrated},
            "sentiment": None if sa is None else {"label": sa.label, "polarity": round(sa.polarity, 3), "is_fallback": sa.is_fallback}}


class NewsFilters:
    def __init__(self, q: str = Query("", max_length=200), symbol_id: int | None = None, publisher: str | None = Query(None, max_length=200),
                 date_from: date | None = None, date_to: date | None = None, cred_min: float | None = Query(None, ge=0, le=100),
                 cred_max: float | None = Query(None, ge=0, le=100), sentiment: Literal["positive", "negative", "neutral"] | None = None,
                 status: str | None = Query(None, max_length=30), evidence_status: str | None = Query(None, max_length=30),
                 demo: bool | None = None, duplicates: Literal["include", "hide", "only"] = "include", saved_only: bool = False,
                 sort: Literal["newest", "oldest", "credibility_asc", "credibility_desc"] = "newest"):
        self.__dict__.update(locals())
        del self.__dict__["self"]


def filtered_stmt(db: Session, user: User, f: NewsFilters):  # type: ignore[no-untyped-def]
    lc, ls = _latest_ids(CredibilityAssessment), _latest_ids(SentimentAssessment)
    stmt = (select(NewsArticle, CredibilityAssessment, SentimentAssessment)
            .select_from(NewsArticle)
            .outerjoin(CredibilityAssessment, (CredibilityAssessment.article_id == NewsArticle.id) & CredibilityAssessment.id.in_(select(lc.c.mid)))
            .outerjoin(SentimentAssessment, (SentimentAssessment.article_id == NewsArticle.id) & SentimentAssessment.id.in_(select(ls.c.mid)))
            .where(_visible(user)))
    if f.q:
        like = f"%{f.q.lower()}%"
        stmt = stmt.where(or_(func.lower(NewsArticle.title).like(like), func.lower(NewsArticle.body).like(like)))
    if f.symbol_id:
        stmt = stmt.where(NewsArticle.id.in_(select(ArticleTicker.article_id).where(ArticleTicker.symbol_id == f.symbol_id)))
    if f.publisher:
        stmt = stmt.where(NewsArticle.publisher == f.publisher)
    if f.date_from:
        stmt = stmt.where(NewsArticle.first_seen_at >= datetime.combine(f.date_from, time.min, tzinfo=IST))
    if f.date_to:
        stmt = stmt.where(NewsArticle.first_seen_at < datetime.combine(f.date_to + timedelta(days=1), time.min, tzinfo=IST))
    if f.cred_min is not None:
        stmt = stmt.where(CredibilityAssessment.predicted_credibility >= f.cred_min / 100)
    if f.cred_max is not None:
        stmt = stmt.where(CredibilityAssessment.predicted_credibility <= f.cred_max / 100)
    if f.sentiment:
        stmt = stmt.where(SentimentAssessment.label == f.sentiment)
    if f.status:
        stmt = stmt.where(CredibilityAssessment.status == f.status)
    if f.evidence_status:
        stmt = stmt.where(CredibilityAssessment.evidence_status == f.evidence_status)
    if f.demo is not None:
        stmt = stmt.where(NewsArticle.is_demo.is_(f.demo))
    if f.duplicates == "hide":
        stmt = stmt.where(NewsArticle.duplicate_of_id.is_(None))
    elif f.duplicates == "only":
        stmt = stmt.where(NewsArticle.duplicate_of_id.is_not(None))
    if f.saved_only:
        stmt = stmt.where(NewsArticle.id.in_(select(SavedArticle.article_id).where(SavedArticle.user_id == user.id)))
    order = {"newest": NewsArticle.first_seen_at.desc(), "oldest": NewsArticle.first_seen_at.asc(),
             "credibility_asc": CredibilityAssessment.predicted_credibility.asc(), "credibility_desc": CredibilityAssessment.predicted_credibility.desc()}[f.sort]
    return stmt.order_by(order, NewsArticle.id.desc())


def _tickers(db: Session, ids: list[int]) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    if not ids:
        return out
    for aid, tk in db.execute(select(ArticleTicker.article_id, Symbol.ticker).join(Symbol, Symbol.id == ArticleTicker.symbol_id)
                              .where(ArticleTicker.article_id.in_(ids))):
        out.setdefault(aid, []).append(tk)
    return out


@router.get("")
def list_news(db: DB, user: CurrentUser, page: Page = Depends(), f: NewsFilters = Depends()) -> dict:
    res = page.apply(db, filtered_stmt(db, user, f), lambda r: r)
    tk = _tickers(db, [r[0].id for r in res["items"]])
    res["items"] = [article_row(a, ca, sa, tk.get(a.id, [])) for a, ca, sa in res["items"]]
    return res


@router.get("/publishers")
def publishers(db: DB, user: CurrentUser) -> list[dict]:
    rows = db.execute(select(NewsArticle.publisher, func.count(), func.max(cast(NewsArticle.is_demo, Integer)))
                      .where(_visible(user)).group_by(NewsArticle.publisher).order_by(func.count().desc())).all()
    return [{"publisher": p, "count": c, "is_demo": bool(d)} for p, c, d in rows]


@router.get("/export")
def export_news(db: DB, user: CurrentUser, fmt: Literal["csv", "json"] = Query("csv", alias="format"), f: NewsFilters = Depends()) -> Response:
    rows = db.execute(filtered_stmt(db, user, f).limit(5000)).all()
    tk = _tickers(db, [r[0].id for r in rows])
    data = [article_row(a, ca, sa, tk.get(a.id, [])) for a, ca, sa in rows]
    audit(db, "news.export", user_id=user.id, details={"rows": len(data), "format": fmt})
    db.commit()
    if fmt == "json":
        return Response(json.dumps({"exported_at": utcnow().isoformat(), "items": data}, indent=1), media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="finsight_news.json"'})
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "first_seen_at", "published_at", "publisher", "title", "tickers", "url", "is_demo", "is_duplicate", "credibility_status",
                "credibility_score", "predicted_credibility", "evidence_status", "sentiment", "polarity"])
    for d in data:
        c, s = d["credibility"] or {}, d["sentiment"] or {}
        w.writerow([d["id"], d["first_seen_at"], d["published_at"], csv_safe(d["publisher"]), csv_safe(d["title"]), csv_safe(";".join(d["tickers"])),
                    csv_safe(d["url"] or ""), d["is_demo"], d["is_duplicate"], c.get("status"), c.get("score"), c.get("predicted"),
                    c.get("evidence_status"), s.get("label"), s.get("polarity")])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="finsight_news.csv"'})


def _evidence(db: Session, a: NewsArticle) -> list[dict[str, Any]]:
    claims = db.scalars(select(ExtractedClaim).where(ExtractedClaim.article_id == a.id)).all()
    out = []
    for c in claims:
        matches = db.execute(select(ClaimEvidence, EvidenceDocument).join(EvidenceDocument, EvidenceDocument.id == ClaimEvidence.evidence_id)
                             .where(ClaimEvidence.claim_id == c.id).order_by(ClaimEvidence.relevance.desc())).all()
        out.append({"claim": {"id": c.id, "text": c.text, "type": c.claim_type, "polarity": c.polarity, "quantities": c.quantities, "dates": c.dates},
                    "matches": [{"evidence_id": e.id, "title": e.title, "url": e.url, "authority": e.authority, "doc_type": e.doc_type,
                                 "published_at": e.published_at.isoformat(), "first_seen_at": e.first_seen_at.isoformat(), "is_demo": e.is_demo,
                                 "relevance": m.relevance, "stance": m.stance, "stance_score": m.stance_score, "numeric_match": m.numeric_match,
                                 "date_consistent": m.date_consistent, "direct": m.direct, "snippet": m.snippet, "method": m.method}
                                for m, e in matches]})
    return out


@router.get("/{aid}")
def get_news(aid: int, db: DB, user: CurrentUser) -> dict:
    a = get_article(db, user, aid)
    ca, sa = latest_cred(db, aid), latest_sent(db, aid)
    links = db.execute(select(ArticleTicker, Symbol).join(Symbol, Symbol.id == ArticleTicker.symbol_id).where(ArticleTicker.article_id == aid)).all()
    history = db.scalars(select(CredibilityAssessment).where(CredibilityAssessment.article_id == aid).order_by(CredibilityAssessment.as_of)).all()
    dups = []
    if a.cluster_key:
        dups = [{"id": d.id, "title": d.title, "publisher": d.publisher, "first_seen_at": d.first_seen_at.isoformat(), "is_original": d.duplicate_of_id is None}
                for d in db.scalars(select(NewsArticle).where(NewsArticle.cluster_key == a.cluster_key, NewsArticle.id != a.id, _visible(user)).limit(20))]
    related = []
    sym_ids = [lk.symbol_id for lk, _ in links]
    if sym_ids:
        t = a.published_at or a.first_seen_at
        related = [{"id": e.id, "title": e.title, "url": e.url, "authority": e.authority, "doc_type": e.doc_type,
                    "published_at": e.published_at.isoformat(), "is_demo": e.is_demo}
                   for e in db.scalars(select(EvidenceDocument).where(EvidenceDocument.symbol_id.in_(sym_ids),
                                                                      EvidenceDocument.published_at >= t - timedelta(days=30),
                                                                      EvidenceDocument.published_at <= t + timedelta(days=30))
                                       .order_by(EvidenceDocument.published_at.desc()).limit(10))]
    fb = db.scalars(select(AnalystFeedback).where(AnalystFeedback.article_id == aid, AnalystFeedback.user_id == user.id)).all()
    saved = db.scalar(select(SavedArticle.id).where(SavedArticle.article_id == aid, SavedArticle.user_id == user.id)) is not None
    warnings = []
    if ca and not ca.model_is_calibrated:
        warnings.append("Credibility model is an uncalibrated baseline; no 0-100 score is shown.")
    if ca and ca.confidence_level == "low":
        warnings.append("Low confidence: treat this assessment as tentative.")
    if sa and sa.is_fallback:
        warnings.append("Sentiment from lexicon fallback (FinBERT not loaded).")
    if a.uploaded_by is not None:
        warnings.append("User-submitted text (private to you); entity linking used the "
                        + ("synthetic DEMO universe." if a.is_demo else "real-symbol universe."))
    elif a.is_demo:
        warnings.append("SYNTHETIC demo article about a fictional company.")
    return {
        "article": {"id": a.id, "title": a.title, "body": a.body, "url": a.url, "publisher": a.publisher, "source_key": a.source_key,
                    "published_at": a.published_at.isoformat() if a.published_at else None, "first_seen_at": a.first_seen_at.isoformat(),
                    "ingested_at": a.ingested_at.isoformat(), "content_hash": a.content_hash, "language": a.language,
                    "retrieval_method": a.retrieval_method, "pipeline_version": a.pipeline_version, "processing_status": a.processing_status,
                    "processing_error": a.processing_error, "is_demo": a.is_demo, "cluster_size": a.cluster_size,
                    "duplicate_of_id": a.duplicate_of_id, "user_submitted": a.uploaded_by is not None},
        "tickers": [{"symbol_id": s.id, "ticker": s.ticker, "name": s.name, "relevance": lk.relevance, "method": lk.method} for lk, s in links],
        "credibility": cred_out(ca), "sentiment": sent_out(sa),
        "assessment_history": [{"id": h.id, "as_of": h.as_of.isoformat(), "status": h.status, "evidence_status": h.evidence_status,
                                "predicted_credibility": h.predicted_credibility} for h in history],
        "evidence": _evidence(db, a), "duplicates": dups, "related_announcements": related,
        "my_feedback": [{"id": x.id, "analyst_label": x.analyst_label, "review_status": x.review_status, "created_at": x.created_at.isoformat()} for x in fb],
        "saved": saved, "warnings": warnings,
    }


@router.get("/{aid}/evidence")
def evidence(aid: int, db: DB, user: CurrentUser) -> list[dict]:
    return _evidence(db, get_article(db, user, aid))


class FeedbackIn(BaseModel):
    analyst_label: Literal["credible", "misleading", "fabricated", "unsure"]
    sentiment_label: Literal["positive", "negative", "neutral"] | None = None
    evidence_url: HttpUrl | None = None
    comment: str = Field(default="", max_length=2000)


@router.post("/{aid}/feedback", status_code=201)
def submit_feedback(aid: int, body: FeedbackIn, db: DB, user: CurrentUser) -> dict:
    ratelimit.check(f"feedback:{user.id}", 30, 3600)
    a = get_article(db, user, aid)
    ca, sa = latest_cred(db, aid), latest_sent(db, aid)
    fb = AnalystFeedback(article_id=a.id, user_id=user.id, original_status=ca.status if ca else "unassessed",
                         original_score=ca.predicted_credibility if ca else None, original_sentiment=sa.label if sa else None,
                         model_version=ca.model_version if ca else "", analyst_label=body.analyst_label, sentiment_label=body.sentiment_label,
                         evidence_url=str(body.evidence_url) if body.evidence_url else None, comment=body.comment, review_status="pending")
    db.add(fb)
    db.flush()
    audit(db, "news.feedback", user_id=user.id, resource_type="article", resource_id=aid, details={"label": body.analyst_label})
    db.commit()
    return {"id": fb.id, "review_status": fb.review_status,
            "note": "Feedback is stored for review. It does not change the model until an approved retraining run."}


@router.get("/{aid}/feedback")
def list_feedback(aid: int, db: DB, user: CurrentUser) -> list[dict]:
    get_article(db, user, aid)
    q = select(AnalystFeedback).where(AnalystFeedback.article_id == aid)
    if user.role not in ("admin", "analyst"):
        q = q.where(AnalystFeedback.user_id == user.id)
    return [{"id": f.id, "analyst_label": f.analyst_label, "sentiment_label": f.sentiment_label, "comment": f.comment, "evidence_url": f.evidence_url,
             "review_status": f.review_status, "original_status": f.original_status, "model_version": f.model_version,
             "created_at": f.created_at.isoformat()} for f in db.scalars(q.order_by(AnalystFeedback.id.desc()))]


@router.post("/{aid}/save", status_code=201)
def save(aid: int, db: DB, user: CurrentUser) -> dict:
    get_article(db, user, aid)
    if db.scalar(select(SavedArticle.id).where(SavedArticle.article_id == aid, SavedArticle.user_id == user.id)):
        raise Conflict("already saved")
    db.add(SavedArticle(user_id=user.id, article_id=aid))
    db.commit()
    return {"saved": True}


@router.delete("/{aid}/save", status_code=204)
def unsave(aid: int, db: DB, user: CurrentUser) -> None:
    s = db.scalar(select(SavedArticle).where(SavedArticle.article_id == aid, SavedArticle.user_id == user.id))
    if s:
        db.delete(s)
        db.commit()


@router.post("/{aid}/reanalyze")
def reanalyze(aid: int, db: DB, user: User = Depends(require_role("admin", "analyst"))) -> dict:
    a = get_article(db, user, aid)
    syms = list(db.scalars(select(Symbol).where(Symbol.is_demo.is_(a.is_demo))))
    process_article(db, a, syms)
    audit(db, "news.reanalyze", user_id=user.id, resource_type="article", resource_id=aid)
    db.commit()
    return {"processing_status": a.processing_status, "credibility": cred_out(latest_cred(db, aid))}


class AnalyzeIn(BaseModel):
    title: str = Field(min_length=5, max_length=500)
    body: str = Field(default="", max_length=20000)
    url: HttpUrl | None = None
    publisher: str = Field(default="User submitted", max_length=200)
    published_at: datetime | None = None
    demo_universe: bool = True


def analyze_text(db: Session, user: User, body: AnalyzeIn) -> dict:
    ratelimit.check(f"analyze:{user.id}", 30, 3600)
    a = insert_article(db, title=body.title, body=body.body, url=str(body.url) if body.url else None, publisher=body.publisher,
                       source_key="user_submitted", published_at=body.published_at, retrieval_method="user_submitted",
                       is_demo=body.demo_universe, uploaded_by=user.id)
    if a is None:  # this user already submitted identical text: return their existing private analysis
        from app.services.credibility.text import content_hash

        h = content_hash(body.title, f"{body.body}\x00private:{user.id}")
        existing = db.scalar(select(NewsArticle).where(NewsArticle.content_hash == h, NewsArticle.uploaded_by == user.id))
        if existing is None:
            raise Conflict("Identical content already exists")
        return {"article_id": existing.id, "duplicate": True}
    syms = list(db.scalars(select(Symbol).where(Symbol.is_demo.is_(body.demo_universe))))
    process_article(db, a, syms)
    audit(db, "credibility.analyze", user_id=user.id, resource_type="article", resource_id=a.id)
    db.commit()
    return {"article_id": a.id, "duplicate": False}
