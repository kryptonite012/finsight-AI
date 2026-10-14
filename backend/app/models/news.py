from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime


class NewsArticle(IdMixin, TimestampMixin, Base):
    """A news item with full provenance.

    ``first_seen_at`` is the moment *this system* first observed the item. Backtests only use
    news whose ``first_seen_at`` is at or before the decision cutoff.
    """

    __tablename__ = "news_articles"
    __table_args__ = (Index("ix_news_first_seen", "first_seen_at"),)

    title: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    publisher: Mapped[str] = mapped_column(String(200), default="unknown")
    source_key: Mapped[str] = mapped_column(String(60), index=True)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime())
    ingested_at: Mapped[datetime] = mapped_column(UTCDateTime())
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)
    simhash: Mapped[str] = mapped_column(String(32), default="")
    language: Mapped[str] = mapped_column(String(10), default="en")
    retrieval_method: Mapped[str] = mapped_column(String(40), default="rss")
    pipeline_version: Mapped[str] = mapped_column(String(40), default="")
    processing_status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    processing_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    duplicate_of_id: Mapped[int | None] = mapped_column(ForeignKey("news_articles.id"), nullable=True)
    cluster_key: Mapped[str] = mapped_column(String(64), default="", index=True)
    cluster_size: Mapped[int] = mapped_column(Integer, default=1)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    demo_label: Mapped[str | None] = mapped_column(String(20), nullable=True)  # ground truth for synthetic items only
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    tickers: Mapped[list[ArticleTicker]] = relationship(cascade="all, delete-orphan", back_populates="article")


class ArticleTicker(IdMixin, Base):
    __tablename__ = "article_tickers"
    __table_args__ = (UniqueConstraint("article_id", "symbol_id"),)

    article_id: Mapped[int] = mapped_column(ForeignKey("news_articles.id", ondelete="CASCADE"), index=True)
    symbol_id: Mapped[int] = mapped_column(ForeignKey("symbols.id", ondelete="CASCADE"), index=True)
    relevance: Mapped[float] = mapped_column(Float, default=1.0)
    method: Mapped[str] = mapped_column(String(30), default="alias")
    article: Mapped[NewsArticle] = relationship(back_populates="tickers")


class ExtractedClaim(IdMixin, Base):
    __tablename__ = "extracted_claims"

    article_id: Mapped[int] = mapped_column(ForeignKey("news_articles.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text)
    claim_type: Mapped[str] = mapped_column(String(40))
    polarity: Mapped[str] = mapped_column(String(10), default="neutral")
    symbol_id: Mapped[int | None] = mapped_column(ForeignKey("symbols.id"), nullable=True)
    quantities: Mapped[list] = mapped_column(default=list)
    dates: Mapped[list] = mapped_column(default=list)
    keywords: Mapped[list] = mapped_column(default=list)


class EvidenceDocument(IdMixin, TimestampMixin, Base):
    """Primary-source document (exchange announcement, regulatory order, filing)."""

    __tablename__ = "evidence_documents"

    source_key: Mapped[str] = mapped_column(String(60), index=True)
    doc_type: Mapped[str] = mapped_column(String(40))  # announcement | regulatory_order | filing | clarification
    authority: Mapped[str] = mapped_column(String(100))  # e.g. NSE, BSE, SEBI, SEC
    authority_level: Mapped[float] = mapped_column(Float, default=1.0)
    symbol_id: Mapped[int | None] = mapped_column(ForeignKey("symbols.id"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    published_at: Mapped[datetime] = mapped_column(UTCDateTime())
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime())
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, index=True)


class ClaimEvidence(IdMixin, Base):
    __tablename__ = "claim_evidence"
    __table_args__ = (UniqueConstraint("claim_id", "evidence_id"),)

    claim_id: Mapped[int] = mapped_column(ForeignKey("extracted_claims.id", ondelete="CASCADE"), index=True)
    evidence_id: Mapped[int] = mapped_column(ForeignKey("evidence_documents.id", ondelete="CASCADE"))
    relevance: Mapped[float] = mapped_column(Float)
    stance: Mapped[str] = mapped_column(String(20))  # supports | contradicts | neutral
    stance_score: Mapped[float] = mapped_column(Float, default=0.0)
    numeric_match: Mapped[str] = mapped_column(String(20), default="n/a")  # match | mismatch | n/a
    date_consistent: Mapped[bool] = mapped_column(Boolean, default=True)
    direct: Mapped[bool] = mapped_column(Boolean, default=False)
    snippet: Mapped[str] = mapped_column(Text, default="")
    method: Mapped[str] = mapped_column(String(40), default="tfidf+rules")


class CredibilityAssessment(IdMixin, Base):
    """Separate, non-collapsed credibility quantities for one article at one point in time."""

    __tablename__ = "credibility_assessments"
    __table_args__ = (Index("ix_cred_article_asof", "article_id", "as_of"),)

    article_id: Mapped[int] = mapped_column(ForeignKey("news_articles.id", ondelete="CASCADE"))
    as_of: Mapped[datetime] = mapped_column(UTCDateTime())  # latest timestamp of any information used
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    model_name: Mapped[str] = mapped_column(String(80))
    model_version: Mapped[str] = mapped_column(String(80))
    model_is_calibrated: Mapped[bool] = mapped_column(Boolean, default=False)
    model_trained_on: Mapped[str] = mapped_column(String(120), default="")
    predicted_credibility: Mapped[float | None] = mapped_column(Float, nullable=True)  # P(credible), 0..1
    credibility_score: Mapped[float | None] = mapped_column(Float, nullable=True)  # 0..100, only if calibrated
    evidence_status: Mapped[str] = mapped_column(String(30))
    evidence_support_score: Mapped[float | None] = mapped_column(Float, nullable=True)  # -1..1
    verification_coverage: Mapped[float] = mapped_column(Float, default=0.0)  # share of claims with evidence
    source_reputation: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence_level: Mapped[str] = mapped_column(String(10))  # high | medium | low
    uncertainty: Mapped[float] = mapped_column(Float, default=1.0)
    status: Mapped[str] = mapped_column(String(30))  # verified | likely_credible | unverified | suspect | contradicted
    aggregate_confidence: Mapped[float] = mapped_column(Float, default=0.5)  # c_k used by the gate
    features: Mapped[dict] = mapped_column(default=dict)
    explanation: Mapped[dict] = mapped_column(default=dict)
    pipeline_version: Mapped[str] = mapped_column(String(40), default="")


class SentimentAssessment(IdMixin, Base):
    __tablename__ = "sentiment_assessments"

    article_id: Mapped[int] = mapped_column(ForeignKey("news_articles.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    model_name: Mapped[str] = mapped_column(String(80))
    model_version: Mapped[str] = mapped_column(String(80))
    is_fallback: Mapped[bool] = mapped_column(Boolean, default=False)
    p_positive: Mapped[float] = mapped_column(Float)
    p_negative: Mapped[float] = mapped_column(Float)
    p_neutral: Mapped[float] = mapped_column(Float)
    polarity: Mapped[float] = mapped_column(Float)  # p_pos - p_neg in [-1, 1]
    label: Mapped[str] = mapped_column(String(10))
    explanation: Mapped[dict] = mapped_column(default=dict)


class SentimentSnapshot(IdMixin, Base):
    """Point-in-time credibility-weighted sentiment for one symbol (reconstructable for backtests)."""

    __tablename__ = "sentiment_snapshots"
    __table_args__ = (Index("ix_snap_symbol_asof", "symbol_id", "as_of"),)

    symbol_id: Mapped[int] = mapped_column(ForeignKey("symbols.id", ondelete="CASCADE"))
    as_of: Mapped[datetime] = mapped_column(UTCDateTime())
    mode: Mapped[str] = mapped_column(String(20), default="weighted")  # weighted | unfiltered
    signal: Mapped[float] = mapped_column(Float)
    credibility_confidence: Mapped[float] = mapped_column(Float)
    n_articles: Mapped[int] = mapped_column(Integer)
    n_effective: Mapped[float] = mapped_column(Float)
    params: Mapped[dict] = mapped_column(default=dict)
    contributions: Mapped[list] = mapped_column(default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())


class AnalystFeedback(IdMixin, TimestampMixin, Base):
    __tablename__ = "analyst_feedback"

    article_id: Mapped[int] = mapped_column(ForeignKey("news_articles.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    original_status: Mapped[str] = mapped_column(String(30))
    original_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    original_sentiment: Mapped[str | None] = mapped_column(String(10), nullable=True)
    model_version: Mapped[str] = mapped_column(String(80))
    analyst_label: Mapped[str] = mapped_column(String(30))  # credible | misleading | fabricated | unsure
    sentiment_label: Mapped[str | None] = mapped_column(String(10), nullable=True)
    evidence_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    comment: Mapped[str] = mapped_column(Text, default="")
    review_status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | accepted | rejected
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class SavedArticle(IdMixin, TimestampMixin, Base):
    __tablename__ = "saved_articles"
    __table_args__ = (UniqueConstraint("user_id", "article_id"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("news_articles.id", ondelete="CASCADE"))


class SourceReputationEvent(IdMixin, Base):
    """One verified outcome for a source (paper Eq. 10): a genuine (+1 to a_j) or false (+1 to b_j) item.

    One row per article; an accepted analyst label overrides an evidence-derived outcome for the same article.
    ``at`` is when the outcome became known, so reputation can be evaluated point-in-time (no look-ahead).
    """

    __tablename__ = "source_reputation_events"
    __table_args__ = (Index("ix_srcrep_source_at", "source", "at"),)

    article_id: Mapped[int] = mapped_column(ForeignKey("news_articles.id", ondelete="CASCADE"), unique=True)
    source: Mapped[str] = mapped_column(String(200))  # normalised publisher name
    outcome: Mapped[str] = mapped_column(String(10))  # genuine | false
    origin: Mapped[str] = mapped_column(String(20))  # evidence | analyst
    at: Mapped[datetime] = mapped_column(UTCDateTime())
