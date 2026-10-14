"""End-to-end news processing: dedup -> entity linking -> sentiment -> claims -> evidence -> credibility.

Outputs stay *separate*: sentiment, model-predicted credibility, evidence status/support, source reputation,
verification coverage, uncertainty. The status and the gate weight ``aggregate_confidence`` (c_k) are derived
by documented rules (docs/MODEL_CARD.md); c_k is a heuristic confidence weight, **not** a calibrated probability.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import utcnow
from app.models import (
    ArticleTicker,
    ClaimEvidence,
    CredibilityAssessment,
    EvidenceDocument,
    ExtractedClaim,
    ModelVersion,
    NewsArticle,
    SentimentAssessment,
    Symbol,
)
from app.services.credibility.claims import extract_claims
from app.services.credibility.classifier import (
    HeuristicCredibilityModel,
    TrainedCredibilityModel,
    engineered_features,
)
from app.services.credibility.evidence import EvidenceCandidate, verify_claims
from app.services.credibility.text import is_near_duplicate, simhash
from app.services.sentiment.models import get_sentiment_model

log = logging.getLogger(__name__)


@lru_cache
def publisher_reputation() -> dict[str, float]:
    cfg_dir = get_settings().configs_dir
    for name in ("data_sources.yaml", "data_sources.example.yaml"):
        p = cfg_dir / name
        if p.exists():
            raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            return {k.lower(): float(v) for k, v in (raw.get("publisher_reputation") or {}).items()}
    return {}


def reputation_for(publisher: str) -> float | None:
    return publisher_reputation().get((publisher or "").strip().lower())


_model_cache: dict[str, Any] = {}


def get_credibility_model(db: Session) -> HeuristicCredibilityModel | TrainedCredibilityModel:
    mv = db.scalar(
        select(ModelVersion).where(ModelVersion.family == "credibility", ModelVersion.is_active.is_(True)).limit(1)
    )
    if mv and mv.artifact_path:
        key = f"{mv.name}:{mv.version}"
        if key not in _model_cache:
            try:
                _model_cache.clear()
                _model_cache[key] = TrainedCredibilityModel.load(Path(mv.artifact_path))
            except Exception as e:
                log.error("Failed to load credibility model %s (%s); falling back to heuristic", key, e)
                return HeuristicCredibilityModel()
        model = _model_cache[key]
        model.trained_on = mv.training_data + (" [SYNTHETIC]" if mv.training_data_is_synthetic else "")
        return model
    return HeuristicCredibilityModel()


def clear_model_cache() -> None:
    _model_cache.clear()


# ---------------------------------------------------------------------------- entity linking
def link_entities(db: Session, article: NewsArticle, symbols: list[Symbol] | None = None) -> list[tuple[Symbol, float]]:
    syms = symbols if symbols is not None else list(
        db.scalars(select(Symbol).where(Symbol.is_active.is_(True), Symbol.is_demo.is_(article.is_demo)))
    )
    title = article.title or ""
    body = article.body or ""
    out: list[tuple[Symbol, float]] = []
    for s in syms:
        if s.asset_type != "equity":
            continue
        names = {s.ticker.split(":")[-1], s.name, *(s.aliases or [])}
        pat = re.compile(r"\b(" + "|".join(re.escape(n) for n in names if n and len(n) >= 3) + r")\b", re.I)
        t_hits = len(pat.findall(title))
        b_hits = len(pat.findall(body))
        if not (t_hits or b_hits):
            continue
        rel = min(1.0, 0.6 * min(t_hits, 1) + 0.15 * min(b_hits, 4))
        out.append((s, round(max(rel, 0.3), 3)))
    return out


# ---------------------------------------------------------------------------- dedup
def assign_cluster(db: Session, article: NewsArticle, lookback: int = 400) -> None:
    sh = simhash(f"{article.title} {article.body}")
    article.simhash = format(sh, "016x")
    recent = db.scalars(
        select(NewsArticle).where(NewsArticle.id != article.id, NewsArticle.is_demo.is_(article.is_demo))
        .order_by(NewsArticle.first_seen_at.desc()).limit(lookback)
    ).all()
    text = f"{article.title} {article.body}"
    for other in recent:
        if not other.simhash:
            continue
        if other.first_seen_at > article.first_seen_at:
            continue
        if is_near_duplicate(sh, int(other.simhash, 16), text, f"{other.title} {other.body}"):
            root_id = other.duplicate_of_id or other.id
            article.duplicate_of_id = root_id
            article.cluster_key = other.cluster_key or f"c{root_id}"
            members = db.scalars(select(NewsArticle).where(NewsArticle.cluster_key == article.cluster_key)).all()
            size = len(members) + 1
            for m in members:
                m.cluster_size = size
            article.cluster_size = size
            return
    article.cluster_key = f"c{article.id}"
    article.cluster_size = 1


# ---------------------------------------------------------------------------- status rules
def derive_status(evidence_status: str, p: float, calibrated: bool) -> tuple[str, float, str, float]:
    """Return (status, aggregate_confidence c_k, confidence_level, uncertainty)."""
    model_conf = abs(2 * p - 1)
    if evidence_status == "contradicted":
        return "contradicted", round(0.05 + 0.1 * p, 4), "high" if p < 0.6 else "medium", round(0.15 + 0.2 * p, 4)
    if evidence_status == "supported":
        status = "verified" if p >= 0.4 else "unverified"
        return status, round(0.6 + 0.4 * p, 4), "high" if p >= 0.5 else "medium", round(0.1 + 0.3 * (1 - p), 4)
    if evidence_status == "conflicting":
        return "unverified", round(0.2 + 0.3 * p, 4), "low", 0.8
    # insufficient_evidence / verification_unavailable -> rely on model, shrunk toward neutral
    c = 0.15 + 0.7 * p
    uncertainty = round(1 - 0.6 * model_conf if calibrated else 1 - 0.3 * model_conf, 4)
    if p >= 0.7 and calibrated:
        return "likely_credible", round(c, 4), "medium", uncertainty
    if p <= 0.3:
        return "suspect", round(c, 4), "medium" if calibrated else "low", uncertainty
    return "unverified", round(c, 4), "low", uncertainty


# ---------------------------------------------------------------------------- main entry points
def run_sentiment(db: Session, article: NewsArticle) -> SentimentAssessment:
    model = get_sentiment_model()
    out = model.predict([f"{article.title}. {article.body[:1500]}"])[0]
    sa = SentimentAssessment(
        article_id=article.id, created_at=utcnow(), model_name=model.name, model_version=model.version,
        is_fallback=model.is_fallback, p_positive=out.p_positive, p_negative=out.p_negative,
        p_neutral=out.p_neutral, polarity=out.polarity, label=out.label, explanation=out.explanation,
    )
    db.add(sa)
    return sa


def assess_credibility(db: Session, article: NewsArticle, *, as_of: datetime | None = None) -> CredibilityAssessment:
    """Assess with information first seen by the system at or before ``as_of`` (default: now)."""
    as_of = as_of or utcnow()
    settings = get_settings()
    links = db.scalars(select(ArticleTicker).where(ArticleTicker.article_id == article.id)).all()
    symbol_ids = [lk.symbol_id for lk in links]

    # claims (re-extracted per assessment, previous claims replaced)
    for old in db.scalars(select(ExtractedClaim).where(ExtractedClaim.article_id == article.id)).all():
        db.delete(old)
    db.flush()
    claims = extract_claims(article.title, article.body)
    claim_rows: list[ExtractedClaim] = []
    for c in claims:
        row = ExtractedClaim(
            article_id=article.id, text=c.text, claim_type=c.claim_type, polarity=c.polarity,
            symbol_id=symbol_ids[0] if symbol_ids else None,
            quantities=[q.as_dict() for q in c.quantities], dates=c.dates, keywords=c.keywords,
        )
        db.add(row)
        claim_rows.append(row)
    db.flush()

    # evidence candidates for linked companies (only documents first seen by as_of)
    candidates: list[EvidenceCandidate] = []
    coverage_available = False
    if symbol_ids:
        docs = db.scalars(
            select(EvidenceDocument).where(
                EvidenceDocument.symbol_id.in_(symbol_ids), EvidenceDocument.is_demo.is_(article.is_demo)
            )
        ).all()
        coverage_available = len(docs) > 0 or db.scalar(
            select(EvidenceDocument.id).where(EvidenceDocument.is_demo.is_(article.is_demo)).limit(1)
        ) is not None
        candidates = [
            EvidenceCandidate(d.id, d.title, d.body, d.doc_type, d.authority, d.authority_level, d.url,
                              d.published_at, d.first_seen_at)
            for d in docs
        ]
    article_time = article.published_at or article.first_seen_at
    ver = verify_claims(claims, candidates, article_time=article_time, as_of=as_of, coverage_available=coverage_available)
    evidence_used_times = [article.first_seen_at]
    cand_by_id = {c.id: c for c in candidates}
    for row, cv in zip(claim_rows, ver.claims, strict=False):
        for m in cv.matches:
            db.add(ClaimEvidence(
                claim_id=row.id, evidence_id=m.evidence_id, relevance=m.relevance, stance=m.stance,
                stance_score=m.stance_score, numeric_match=m.numeric_match, date_consistent=m.date_consistent,
                direct=m.direct, snippet=m.snippet, method=m.method,
            ))
            evidence_used_times.append(cand_by_id[m.evidence_id].first_seen_at)

    rep = reputation_for(article.publisher)
    feats = engineered_features(article.title, article.body, has_url=bool(article.url), source_reputation=rep,
                                cluster_size=article.cluster_size)
    model = get_credibility_model(db)
    pred = model.predict(feats, f"{article.title}. {article.body}")
    status, c_k, level, unc = derive_status(ver.status, pred.probability, pred.calibrated)
    ca = CredibilityAssessment(
        article_id=article.id,
        as_of=max(evidence_used_times),
        created_at=utcnow(),
        model_name=pred.model_name,
        model_version=pred.model_version,
        model_is_calibrated=pred.calibrated,
        model_trained_on=getattr(model, "trained_on", ""),
        predicted_credibility=round(pred.probability, 4),
        credibility_score=round(pred.probability * 100, 1) if pred.calibrated else None,
        evidence_status=ver.status,
        evidence_support_score=None if ver.support_score is None else round(ver.support_score, 4),
        verification_coverage=round(ver.coverage, 3),
        source_reputation=rep,
        confidence_level=level,
        uncertainty=unc,
        status=status,
        aggregate_confidence=c_k,
        features={n: round(float(v), 4) for n, v in zip(
            ["hype_terms", "anonymous_sourcing", "hedging", "attribution", "exclamations", "caps_ratio", "has_url",
             "numeric_specificity", "length_log", "source_reputation", "duplicate_count_log", "question_marks"],
            feats, strict=True)},
        explanation={
            "method": "linear SHAP (log-odds), exact for linear model under feature independence"
            if pred.calibrated else "heuristic weight x (value - reference)",
            "base_value": round(pred.base_value, 4),
            "contributions": pred.contributions,
            "evidence_candidates": ver.n_candidates,
            "status_rule": f"evidence={ver.status}, p={pred.probability:.3f}, calibrated={pred.calibrated}",
            "disclaimer": "Model assessment with stated uncertainty, not a factual determination about any person or publisher.",
        },
        pipeline_version=settings.pipeline_version,
    )
    db.add(ca)
    return ca


def process_article(db: Session, article: NewsArticle, symbols: list[Symbol] | None = None,
                    as_of: datetime | None = None) -> None:
    try:
        assign_cluster(db, article)
        for old in list(article.tickers):
            db.delete(old)
        db.flush()
        for sym, rel in link_entities(db, article, symbols):
            db.add(ArticleTicker(article_id=article.id, symbol_id=sym.id, relevance=rel, method="alias"))
        db.flush()
        run_sentiment(db, article)
        # Point-in-time assessment using only evidence observable when the article was first seen ...
        first = assess_credibility(db, article, as_of=article.first_seen_at)
        # ... and a later re-assessment if newer evidence has since arrived (backtests choose by ``as_of``).
        final_as_of = as_of or utcnow()
        sym_ids = [t.symbol_id for t in db.scalars(select(ArticleTicker).where(ArticleTicker.article_id == article.id))]
        if sym_ids and final_as_of > article.first_seen_at:
            newer = db.scalar(
                select(EvidenceDocument.id).where(
                    EvidenceDocument.symbol_id.in_(sym_ids),
                    EvidenceDocument.first_seen_at > first.as_of,
                    EvidenceDocument.first_seen_at <= final_as_of,
                ).limit(1)
            )
            if newer is not None:
                assess_credibility(db, article, as_of=final_as_of)
        article.processing_status = "processed"
        article.processing_error = None
        article.pipeline_version = get_settings().pipeline_version
    except Exception as e:
        log.exception("processing article %s failed", article.id)
        article.processing_status = "failed"
        article.processing_error = f"{type(e).__name__}: {e}"[:1000]
