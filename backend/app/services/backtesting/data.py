"""Point-in-time data assembly for research: price panel, features and sentiment panel.

Leakage controls:
  * Features at row t use closes/volumes up to and including day t only (backward rolling windows).
  * Sentiment at row t uses articles with first_seen_at <= cutoff(t) = 15:30 IST on day t, and for each
    article the latest credibility assessment whose ``as_of`` <= cutoff(t).
  * The feature scaler is fitted on training rows only (``FeatureScaler.fit``).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.timeutil import decision_cutoff
from app.models import (
    ArticleTicker,
    CredibilityAssessment,
    MarketPrice,
    NewsArticle,
    SentimentAssessment,
    Symbol,
)
from app.services.portfolio.simulator import PricePanel
from app.services.sentiment.aggregation import AggregationParams, ArticleSignal, aggregate

IST = ZoneInfo("Asia/Kolkata")
FEATURE_NAMES = ["ret_1d", "ret_5d", "ret_20d", "vol_20d", "mom_60d", "ma50_gap", "volume_z20", "dd_60d"]
SENT_FEATURES = ["sentiment", "credibility_conf", "news_intensity"]


@dataclass
class ResearchData:
    panel: PricePanel
    symbols: list[Symbol]
    features: np.ndarray  # [T, N, F]
    sentiment: dict[str, np.ndarray]  # mode -> [T, N]
    confidence: dict[str, np.ndarray]  # mode -> [T, N] (nan when no news)
    news_count: np.ndarray  # [T, N]
    benchmark: np.ndarray | None
    benchmark_name: str
    article_index: dict[int, list[tuple[datetime, int]]] = field(default_factory=dict)  # symbol_id -> (first_seen, article_id)
    warnings: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)  # documented misinformation episodes (event study)
    generic_model: str | None = None  # model used for the A2 generic-filter ablation, if any


def load_panel(db: Session, symbols: list[Symbol], start: date, end: date) -> PricePanel:
    ids = [s.id for s in symbols]
    rows = db.execute(
        select(MarketPrice.symbol_id, MarketPrice.trade_date, MarketPrice.open, MarketPrice.high, MarketPrice.low,
               MarketPrice.close, MarketPrice.adj_close, MarketPrice.volume, MarketPrice.is_demo)
        .where(MarketPrice.symbol_id.in_(ids), MarketPrice.trade_date >= start, MarketPrice.trade_date <= end)
        .order_by(MarketPrice.trade_date)
    ).all()
    if not rows:
        raise ValueError("No price data in the requested range for the selected universe")
    df = pd.DataFrame(rows, columns=["sid", "date", "open", "high", "low", "close", "adj", "volume", "is_demo"])
    df = df.drop_duplicates(["sid", "date"], keep="first")
    factor = (df["adj"] / df["close"]).where(df["adj"].notna() & (df["close"] > 0), 1.0)
    for c in ("open", "high", "low", "close"):
        df[c] = df[c] * factor  # adjustment-consistent OHLC (split/bonus/dividend per provider adj_close)
    dates = sorted(df["date"].unique())
    tick = {s.id: s.ticker for s in symbols}

    def mat(col: str) -> np.ndarray:
        p = df.pivot(index="date", columns="sid", values=col).reindex(index=dates, columns=ids)
        return p.to_numpy(dtype=float)

    return PricePanel(list(dates), [tick[i] for i in ids], mat("open"), mat("high"), mat("low"), mat("close"),
                      np.nan_to_num(mat("volume"), nan=0.0), bool(df["is_demo"].all()))


def compute_features(panel: PricePanel) -> np.ndarray:
    close = pd.DataFrame(panel.close).ffill()
    vol = pd.DataFrame(panel.volume)
    r = close.pct_change(fill_method=None)
    feats = [
        r,
        close.pct_change(5, fill_method=None),
        close.pct_change(20, fill_method=None),
        r.rolling(20, min_periods=10).std() * np.sqrt(252),
        close.pct_change(60, fill_method=None),
        close / close.rolling(50, min_periods=20).mean() - 1,
        (vol - vol.rolling(20, min_periods=10).mean()) / (vol.rolling(20, min_periods=10).std() + 1e-9),
        close / close.rolling(60, min_periods=20).max() - 1,
    ]
    return np.stack([f.to_numpy(dtype=float) for f in feats], axis=-1)


class FeatureScaler:
    """Per-feature standardisation fitted on training rows only."""

    def __init__(self) -> None:
        self.mean: np.ndarray | None = None
        self.std: np.ndarray | None = None

    def fit(self, x: np.ndarray) -> FeatureScaler:
        flat = x.reshape(-1, x.shape[-1])
        self.mean = np.nanmean(flat, axis=0)
        self.std = np.nanstd(flat, axis=0) + 1e-8
        return self

    def transform(self, x: np.ndarray) -> np.ndarray:
        assert self.mean is not None and self.std is not None, "fit the scaler first"
        z = (x - self.mean) / self.std
        return np.clip(np.nan_to_num(z, nan=0.0), -5, 5)

    def state(self) -> dict[str, list[float]]:
        return {"mean": [float(v) for v in (self.mean if self.mean is not None else [])],
                "std": [float(v) for v in (self.std if self.std is not None else [])]}


# Sentiment variants computed for every backtest (ablation grid A1, A3, A4, A5/A6)
SENTIMENT_MODES = ("weighted", "unfiltered", "hard", "text")


def build_sentiment(
    db: Session, symbols: list[Symbol], dates: list[date], params: AggregationParams,
    generic: dict[int, float] | None = None,
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], np.ndarray, dict[int, list[tuple[datetime, int]]]]:
    ids = [s.id for s in symbols]
    links = db.execute(
        select(ArticleTicker.symbol_id, ArticleTicker.article_id, ArticleTicker.relevance, NewsArticle.first_seen_at,
               NewsArticle.cluster_key, NewsArticle.cluster_size, NewsArticle.title)
        .join(NewsArticle, NewsArticle.id == ArticleTicker.article_id)
        .where(ArticleTicker.symbol_id.in_(ids), NewsArticle.processing_status == "processed")
    ).all()
    art_ids = list({lk.article_id for lk in links})
    sent: dict[int, float] = {}
    creds: dict[int, list[tuple[datetime, str, float, float | None]]] = defaultdict(list)
    for chunk in range(0, len(art_ids), 500):
        part = art_ids[chunk: chunk + 500]
        for aid, pol in db.execute(select(SentimentAssessment.article_id, SentimentAssessment.polarity)
                                   .where(SentimentAssessment.article_id.in_(part)).order_by(SentimentAssessment.id)):
            sent[aid] = pol
        for aid, as_of, status, conf, text_p in db.execute(
            select(CredibilityAssessment.article_id, CredibilityAssessment.as_of, CredibilityAssessment.status,
                   CredibilityAssessment.aggregate_confidence, CredibilityAssessment.predicted_credibility)
            .where(CredibilityAssessment.article_id.in_(part))
        ):
            creds[aid].append((as_of, status, conf, text_p))
    for v in creds.values():
        v.sort(key=lambda x: x[0])
    per_sym: dict[int, list[Any]] = defaultdict(list)
    index: dict[int, list[tuple[datetime, int]]] = defaultdict(list)
    for lk in links:
        if lk.article_id in sent:
            per_sym[lk.symbol_id].append(lk)
            index[lk.symbol_id].append((lk.first_seen_at, lk.article_id))
    T, N = len(dates), len(ids)
    modes = SENTIMENT_MODES + (("generic",) if generic is not None else ())
    S = {m: np.zeros((T, N)) for m in modes}
    C = {m: np.full((T, N), np.nan) for m in modes}
    cnt = np.zeros((T, N))
    window = params.window_days
    for j, sid in enumerate(ids):
        arts = sorted(per_sym.get(sid, []), key=lambda x: x.first_seen_at)
        if not arts:
            continue
        seen = np.array([a.first_seen_at.timestamp() for a in arts])
        for t, d in enumerate(dates):
            cut = decision_cutoff(d)
            hi = np.searchsorted(seen, cut.timestamp(), side="right")
            lo = np.searchsorted(seen, cut.timestamp() - window * 86400, side="left")
            if hi <= lo:
                continue
            sigs = []
            for a in arts[lo:hi]:
                avail = [c for c in creds.get(a.article_id, []) if c[0] <= cut]
                if not avail:
                    continue
                as_of, status, conf, text_p = avail[-1]
                sigs.append(ArticleSignal(a.article_id, a.first_seen_at, sent[a.article_id], a.relevance, a.cluster_key,
                                          a.cluster_size, status, conf, as_of, a.title, text_p,
                                          (generic or {}).get(a.article_id)))
            if not sigs:
                continue
            cnt[t, j] = len(sigs)
            for m in modes:
                res = aggregate(sigs, cut, params, mode=m)
                S[m][t, j] = res.signal
                C[m][t, j] = np.nan if res.credibility_confidence is None else res.credibility_confidence
    return S, C, cnt, index


def explain_sentiment(db: Session, symbol: Symbol, d: date, params: AggregationParams, mode: str = "weighted") -> dict[str, Any]:
    """Full contribution breakdown for one symbol at one decision cutoff (used by decision explanations)."""
    cut = decision_cutoff(d)
    from datetime import timedelta

    rows = db.execute(
        select(ArticleTicker.article_id, ArticleTicker.relevance, NewsArticle.first_seen_at, NewsArticle.cluster_key,
               NewsArticle.cluster_size, NewsArticle.title)
        .join(NewsArticle, NewsArticle.id == ArticleTicker.article_id)
        .where(ArticleTicker.symbol_id == symbol.id, NewsArticle.first_seen_at <= cut,
               NewsArticle.first_seen_at >= cut - timedelta(days=params.window_days))
    ).all()
    sigs = []
    for r in rows:
        pol = db.scalar(select(SentimentAssessment.polarity).where(SentimentAssessment.article_id == r.article_id).limit(1))
        ca = db.scalar(select(CredibilityAssessment).where(CredibilityAssessment.article_id == r.article_id,
                                                           CredibilityAssessment.as_of <= cut).order_by(CredibilityAssessment.as_of.desc()).limit(1))
        if pol is None or ca is None:
            continue
        sigs.append(ArticleSignal(r.article_id, r.first_seen_at, pol, r.relevance, r.cluster_key, r.cluster_size, ca.status,
                                  ca.aggregate_confidence, ca.as_of, r.title))
    res = aggregate(sigs, cut, params, mode=mode)
    return {"ticker": symbol.ticker, "cutoff": cut.isoformat(), "signal": res.signal, "credibility_confidence": res.credibility_confidence,
            "n_articles": res.n_articles, "contributions": res.contributions[:12], "params": params.as_dict(), "mode": mode}


def load_research_data(db: Session, symbols: list[Symbol], benchmark: Symbol | None, start: date, end: date,
                       params: AggregationParams) -> ResearchData:
    panel = load_panel(db, symbols, start, end)
    warnings: list[str] = []
    missing = np.isnan(panel.close).mean(axis=0)
    for tk, m in zip(panel.tickers, missing, strict=True):
        if m > 0.2:
            warnings.append(f"{tk}: {m:.0%} of sessions have no close; positions in it cannot be traded on those days")
    feats = compute_features(panel)
    generic, generic_name = generic_probabilities(db, symbols)
    S, C, cnt, idx = build_sentiment(db, symbols, panel.dates, params, generic)
    bench = None
    bname = "equal-weight buy-and-hold of universe (no benchmark index available)"
    if benchmark is not None:
        bp = load_panel(db, [benchmark], start, end)
        m = dict(zip(bp.dates, bp.close[:, 0], strict=True))
        series = pd.Series([m.get(d, np.nan) for d in panel.dates]).ffill().bfill().to_numpy()
        if not np.isnan(series).all():
            bench, bname = series, benchmark.name
    if bench is None:
        c = pd.DataFrame(panel.close).ffill().bfill().to_numpy()
        bench = np.nanmean(c / c[0], axis=1)
    if panel.is_demo:
        warnings.append("SYNTHETIC DEMO DATA: results demonstrate pipeline mechanics only, not real-world performance.")
    return ResearchData(panel, symbols, feats, S, C, cnt, bench, bname, idx, warnings,
                        misinformation_events(db, symbols, panel.dates), generic_name)


GENERIC_REGISTRY_KEYS = ("liar", "fakenewsnet")


def generic_probabilities(db: Session, symbols: list[Symbol]) -> tuple[dict[int, float] | None, str | None]:
    """Score linked articles with the newest credibility model trained on a generic fake-news corpus (LIAR or
    FakeNewsNet), for ablation A2. Returns (None, None) when no such model is registered."""
    from pathlib import Path

    from app.models import ModelVersion
    from app.services.credibility.classifier import TrainedCredibilityModel, engineered_features
    from app.services.credibility.pipeline import reputation_for

    mvs = db.scalars(select(ModelVersion).where(ModelVersion.family == "credibility").order_by(ModelVersion.id.desc())).all()
    mv = next((m for m in mvs if str((m.metrics or {}).get("registry_key") or (m.config or {}).get("registry_key") or "").lower()
               in GENERIC_REGISTRY_KEYS and m.artifact_path), None)
    if mv is None:
        return None, None
    try:
        model = TrainedCredibilityModel.load(Path(mv.artifact_path))  # type: ignore[arg-type]
    except Exception:
        return None, None
    ids = [s.id for s in symbols]
    arts = db.execute(select(NewsArticle.id, NewsArticle.title, NewsArticle.body, NewsArticle.url, NewsArticle.publisher,
                             NewsArticle.cluster_size).join(ArticleTicker, ArticleTicker.article_id == NewsArticle.id)
                      .where(ArticleTicker.symbol_id.in_(ids)).distinct()).all()
    out = {}
    for aid, title, body, url, pub, cs in arts:
        f = engineered_features(title, body, has_url=bool(url), source_reputation=reputation_for(pub or ""), cluster_size=cs)
        out[aid] = model.predict(f, f"{title}. {body}").probability
    return out, f"{mv.name}:{mv.version}"


def misinformation_events(db: Session, symbols: list[Symbol], dates: list[date]) -> list[dict[str, Any]]:
    """Documented misinformation episodes for the event study (paper 3.9.7): an article whose claim was later
    contradicted by a primary-source document. start = first false item; correction = contradicting filing."""
    from app.models import ClaimEvidence, EvidenceDocument, ExtractedClaim

    if not dates:
        return []
    ids = {s.id: s.ticker for s in symbols}
    rows = db.execute(
        select(NewsArticle.id, NewsArticle.first_seen_at, NewsArticle.cluster_key, ArticleTicker.symbol_id,
               func.min(EvidenceDocument.first_seen_at))
        .join(ArticleTicker, ArticleTicker.article_id == NewsArticle.id)
        .join(ExtractedClaim, ExtractedClaim.article_id == NewsArticle.id)
        .join(ClaimEvidence, ClaimEvidence.claim_id == ExtractedClaim.id)
        .join(EvidenceDocument, EvidenceDocument.id == ClaimEvidence.evidence_id)
        .where(ArticleTicker.symbol_id.in_(list(ids)), ClaimEvidence.stance == "contradicts")
        .group_by(NewsArticle.id, NewsArticle.first_seen_at, NewsArticle.cluster_key, ArticleTicker.symbol_id)
    ).all()
    seen: set[tuple[int, str]] = set()
    events = []
    for aid, first_seen, cluster, sid, corrected in sorted(rows, key=lambda r: r[1]):
        if (sid, cluster) in seen:  # syndicated copies are one episode
            continue
        seen.add((sid, cluster))
        ist = first_seen.astimezone(IST)
        # paper 3.4: an item seen after the 15:30 IST cut-off belongs to the next session
        start = ist.date() if first_seen <= decision_cutoff(ist.date()) else ist.date() + timedelta(days=1)
        corr = (corrected or first_seen).astimezone(IST).date()
        events.append({"article_id": aid, "symbol_id": sid, "ticker": ids[sid], "first_false": start.isoformat(),
                       "correction": max(corr, start).isoformat()})
    return events
