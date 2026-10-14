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
from app.services.credibility.stacking import (
    clear_stacker_cache,
    context_features,
    get_stacker,
    record_outcome,
    source_posterior,
    stack_inputs,
)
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
    clear_stacker_cache()


# ---------------------------------------------------------------------------- entity linking
_TOKEN = re.compile(r"[A-Za-z0-9&]+")
# Upper-case words common in Indian market news that are not company references even when a ticker matches them
_TICKER_STOPWORDS = frozenset(["THE", "AND", "FOR", "ARE", "NEW", "ALL", "ONE", "TWO", "OUT", "TOP", "HIGH", "LOW", "BUY", "SELL", "HOLD", "IDEA", "BEST", "GOLD", "HOME", "LIFE", "CASH", "BANK", "CEO", "CFO", "IPO", "GDP", "USA", "RBI", "SEBI", "NSE", "BSE", "FII", "FPI", "DII", "EPS", "PAT", "YOY", "QOQ", "CAGR", "ETF", "MSCI", "LTD", "INDIA", "POWER", "STAR", "TECH", "JUST", "EASY", "FAIR", "HERO", "GOOD", "RAIN", "SAFE", "TIME", "TRUE", "WELL", "PLUS", "NIFTY", "SENSEX", "GST", "USD", "INR", "AGM", "NPA", "CPI", "WPI", "IIP", "PMI", "EBITDA", "NAV", "AUM", "SIP", "MF", "IMF", "WTO", "FDI", "ESG", "OPEC", "LIC"])
_link_index_cache: dict[int, tuple[dict[str, list[Symbol]], dict[str, list[Symbol]], int]] = {}


def _norm_tokens(text: str) -> list[str]:
    return _TOKEN.findall(text or "")


def _link_index(syms: list[Symbol]) -> tuple[dict[str, list[Symbol]], dict[str, list[Symbol]], int]:
    """(case-insensitive name grams, case-sensitive ticker grams, max gram length), cached per symbol set."""
    key = hash(tuple((s.id, s.ticker, s.name, tuple(s.aliases or ()), s.is_demo) for s in syms))
    hit = _link_index_cache.get(key)
    if hit is not None:
        return hit
    ci: dict[str, list[Symbol]] = {}
    cs: dict[str, list[Symbol]] = {}
    maxn = 1
    for s in syms:
        if s.asset_type != "equity":
            continue
        ticker = s.ticker.split(":")[-1]
        names = {s.name, *(s.aliases or [])}
        if s.is_demo:
            names.add(ticker)  # demo tickers are fictional words: match case-insensitively like names
        for n in names:
            toks = _norm_tokens(n)
            if not toks or len(n) < (3 if s.is_demo else 4):
                continue
            g = " ".join(toks).lower()
            if s not in ci.setdefault(g, []):
                ci[g].append(s)
            maxn = max(maxn, len(toks))
        if not s.is_demo:
            toks = _norm_tokens(ticker)
            g = " ".join(toks)
            if len(ticker) >= 3 and not ticker.isdigit() and ticker not in _TICKER_STOPWORDS and g:
                if s not in cs.setdefault(g, []):
                    cs[g].append(s)
                maxn = max(maxn, len(toks))
    if len(_link_index_cache) > 16:
        _link_index_cache.clear()
    _link_index_cache[key] = (ci, cs, maxn)
    return ci, cs, maxn


def _count_hits(text: str, ci: dict[str, list[Symbol]], cs: dict[str, list[Symbol]], maxn: int) -> dict[int, int]:
    toks = _norm_tokens(text)
    hits: dict[int, int] = {}
    i = 0
    while i < len(toks):
        step = 1
        for n in range(min(maxn, len(toks) - i), 0, -1):
            gram = " ".join(toks[i:i + n])
            found = ci.get(gram.lower(), []) + [s for s in cs.get(gram, []) if s not in ci.get(gram.lower(), [])]
            if found:
                for s in found:
                    hits[s.id] = hits.get(s.id, 0) + 1
                step = n
                break
        i += step
    return hits


def link_entities(db: Session, article: NewsArticle, symbols: list[Symbol] | None = None) -> list[tuple[Symbol, float]]:
    """Link an article to companies mentioned by name/alias (case-insensitive) or by exact upper-case ticker.

    Uses one token n-gram index for the whole universe (thousands of symbols) instead of a regex per symbol.
    Real tickers must appear in upper case and are skipped when they are common words or abbreviations.
    """
    syms = symbols if symbols is not None else list(
        db.scalars(select(Symbol).where(Symbol.is_active.is_(True), Symbol.is_demo.is_(article.is_demo)))
    )
    ci, cs, maxn = _link_index(syms)
    t_hits = _count_hits(article.title or "", ci, cs, maxn)
    b_hits = _count_hits(article.body or "", ci, cs, maxn)
    by_id = {s.id: s for s in syms}
    out: list[tuple[Symbol, float]] = []
    for sid in sorted(set(t_hits) | set(b_hits)):
        rel = min(1.0, 0.6 * min(t_hits.get(sid, 0), 1) + 0.15 * min(b_hits.get(sid, 0), 4))
        out.append((by_id[sid], round(max(rel, 0.3), 3)))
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

    rep = reputation_for(article.publisher)  # configured prior: the text model was trained with this feature
    feats = engineered_features(article.title, article.body, has_url=bool(article.url), source_reputation=rep,
                                cluster_size=article.cluster_size)
    model = get_credibility_model(db)
    pred = model.predict(feats, f"{article.title}. {article.body}")
    status, _rule_c, level, unc = derive_status(ver.status, pred.probability, pred.calibrated)
    # Eq. 10 (point-in-time source posterior) + Eq. 11 (stacked, calibrated credibility c_k)
    assessed_at = max(evidence_used_times)
    posterior = source_posterior(db, article.publisher, assessed_at, exclude_article_id=article.id)
    ctx = context_features(db, symbol_ids, assessed_at, article.cluster_size)
    x = stack_inputs(pred.probability, ver.status, posterior["q_hat"], ctx)
    stacker = get_stacker(db)
    c_k = round(stacker.predict(x), 4)
    ca = CredibilityAssessment(
        article_id=article.id,
        as_of=assessed_at,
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
        source_reputation=round(posterior["q_hat"], 4),
        confidence_level=level,
        uncertainty=unc,
        status=status,
        aggregate_confidence=c_k,
        features={**{n: round(float(v), 4) for n, v in zip(
            ["hype_terms", "anonymous_sourcing", "hedging", "attribution", "exclamations", "caps_ratio", "has_url",
             "numeric_specificity", "length_log", "source_reputation", "duplicate_count_log", "question_marks"],
            feats, strict=True)},
            "stack_inputs": x, "source_posterior": posterior},
        explanation={
            "method": "linear SHAP (log-odds), exact for linear model under feature independence"
            if pred.calibrated else "heuristic weight x (value - reference)",
            "base_value": round(pred.base_value, 4),
            "contributions": pred.contributions,
            "evidence_candidates": ver.n_candidates,
            "status_rule": f"evidence={ver.status}, p={pred.probability:.3f}, calibrated={pred.calibrated}",
            "stacker": {"equation": "c = sigma(b0 + b1 logit(p_text) + b2 V+ + b3 V- + b4 logit(q_source) + b5 x_ctx), isotonic-calibrated",
                        "model": f"{stacker.name}:{stacker.version}", "trained": stacker.trained, "calibrated": stacker.calibrated,
                        "contributions": stacker.contributions(x), "c_k": c_k},
            "disclaimer": "Model assessment with stated uncertainty, not a factual determination about any person or publisher.",
        },
        pipeline_version=settings.pipeline_version,
    )
    db.add(ca)
    # filing outcomes update the publisher's track record (Eq. 10); "no evidence" is neutral and records nothing
    record_outcome(db, article, {"supported": "genuine", "contradicted": "false"}.get(ver.status, "none"), "evidence", assessed_at)
    return ca


def process_article(db: Session, article: NewsArticle, symbols: list[Symbol] | None = None,
                    as_of: datetime | None = None) -> None:
    try:
        assign_cluster(db, article)
        # Explicit links from a symbol-specific search ("query") are kept; alias links are recomputed.
        kept: set[int] = set()
        for old in db.scalars(select(ArticleTicker).where(ArticleTicker.article_id == article.id)):
            if old.method == "query":
                kept.add(old.symbol_id)
            else:
                db.delete(old)
        db.flush()
        for sym, rel in link_entities(db, article, symbols):
            if sym.id not in kept:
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
