r"""Credibility-weighted, entity-level sentiment aggregation (research paper, Equation 1).

For asset *i* at decision cutoff *t*, over eligible articles *k* (first seen before the cutoff, within the window):

    base_k = r_k \cdot \exp(-\lambda \cdot age_k) \cdot d_k
    S(i,t) = \sum_{k: c_k >= \theta} c_k base_k \sigma_k / (\epsilon + \sum_{k: c_k >= \theta} c_k base_k)
    cbar(i,t) = \sum_k c_k base_k / \sum_k base_k          (ALL items, including rejected ones)

    c_k    calibrated credibility Pr(genuine) from the stacked credibility model (Equation 11)
    \theta hard credibility threshold (paper default 0.5): items below it never move the sentiment
    r_k    entity relevance of the article to asset i, in [0, 1]
    age_k  (t - first_seen_k) in days; items with age_k < 0 are *never* eligible (no look-ahead)
    \lambda = ln 2 / half-life
    d_k    syndication de-duplication weight = 1 / cluster_size_k (a story reprinted n times counts once)
    \sigma_k  sentiment polarity p_pos - p_neg in [-1, 1]

cbar deliberately includes the rejected items: a burst of low-credibility chatter about a stock lowers it, and the
exposure gate (Equation 5) reacts even though none of those items moves S. ``None`` when no eligible article
exists (callers substitute ``c_no_news``; absence of news is not evidence of misinformation).

Modes (the ablation grid of paper Table 8):
    ``unfiltered``  every item at weight 1, nothing excluded              (A1, raw sentiment)
    ``generic``     hard threshold on a generic (LIAR/FakeNewsNet) detector, weight 1     (A2)
    ``text``        hard threshold on the TEXT model probability only, weight 1   (A3, text-only filter)
    ``hard``        hard threshold on c_k, survivors at weight 1            (A4, full filter, hard)
    ``weighted``    hard threshold on c_k, survivors weighted by c_k        (A5/A6, the paper's Equation 1)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

STATUS_DEFAULT_WEIGHT = {
    "verified": 1.0,
    "likely_credible": 0.8,
    "unverified": 0.4,
    "suspect": 0.1,
    "contradicted": 0.0,
}


@dataclass(frozen=True)
class AggregationParams:
    half_life_days: float = 3.0
    window_days: float = 10.0
    min_relevance: float = 0.3
    theta: float = 0.5  # hard credibility threshold (paper Table 6)
    exclude_statuses: tuple[str, ...] = ("contradicted",)
    unverified_weight: float = 0.4  # legacy status weighting (mode "status")
    use_model_probability: bool = True

    @property
    def decay_lambda(self) -> float:
        return math.log(2) / self.half_life_days

    def as_dict(self) -> dict[str, Any]:
        return {
            "half_life_days": self.half_life_days,
            "lambda": self.decay_lambda,
            "window_days": self.window_days,
            "min_relevance": self.min_relevance,
            "theta": self.theta,
            "exclude_statuses": list(self.exclude_statuses),
            "unverified_weight": self.unverified_weight,
            "use_model_probability": self.use_model_probability,
        }


@dataclass
class ArticleSignal:
    article_id: int
    first_seen_at: datetime
    polarity: float
    relevance: float
    cluster_key: str
    cluster_size: int
    status: str
    confidence: float  # c_k in [0,1] from the credibility assessment (aggregate_confidence)
    assessed_at: datetime | None = None
    title: str = ""
    text_probability: float | None = None  # text model Pr(credible) alone (for the text-only ablation)
    generic_probability: float | None = None  # generic (LIAR/FakeNewsNet) model Pr(credible), ablation A2


@dataclass
class AggregateResult:
    signal: float
    credibility_confidence: float | None
    n_articles: int
    n_effective: float
    contributions: list[dict[str, Any]] = field(default_factory=list)


MODES = ("unfiltered", "generic", "text", "hard", "weighted", "status")


def mode_weight(a: ArticleSignal, params: AggregationParams, mode: str) -> float:
    """Weight of one item in the sentiment numerator for an aggregation mode (see module docstring)."""
    if mode == "unfiltered":
        return 1.0
    if mode == "text":
        p = a.text_probability if a.text_probability is not None else a.confidence
        return 1.0 if p >= params.theta else 0.0
    if mode == "generic":
        return 1.0 if (a.generic_probability or 0.0) >= params.theta else 0.0
    if mode == "status":
        return credibility_weight(a, params)
    if a.status in params.exclude_statuses or a.confidence < params.theta:
        return 0.0
    if mode == "hard":
        return 1.0
    if mode == "weighted":
        return max(0.0, min(1.0, a.confidence))
    raise ValueError(f"unknown aggregation mode {mode}")


def credibility_weight(a: ArticleSignal, params: AggregationParams) -> float:
    """Legacy status-based soft weighting (kept as the ``status`` mode for comparison)."""
    if a.status in params.exclude_statuses:
        return 0.0
    if a.status == "unverified":
        base = params.unverified_weight
        return min(base, a.confidence) if params.use_model_probability else base
    if params.use_model_probability:
        return max(0.0, min(1.0, a.confidence))
    return STATUS_DEFAULT_WEIGHT.get(a.status, params.unverified_weight)


def aggregate(
    articles: list[ArticleSignal], cutoff: datetime, params: AggregationParams, mode: str = "weighted"
) -> AggregateResult:
    lam = params.decay_lambda
    num = den = cnum = cden = 0.0
    contributions: list[dict[str, Any]] = []
    n = 0
    for a in articles:
        age = (cutoff - a.first_seen_at).total_seconds() / 86400.0
        if age < 0:
            continue  # not yet observable at the cutoff (look-ahead guard)
        if a.assessed_at is not None and a.assessed_at > cutoff:
            continue  # the credibility assessment itself was not available yet
        if age > params.window_days or a.relevance < params.min_relevance:
            continue
        decay = math.exp(-lam * age)
        dup = 1.0 / max(1, a.cluster_size)
        base = a.relevance * decay * dup
        c = mode_weight(a, params, mode)
        w = c * base
        n += 1
        num += w * a.polarity
        den += w
        cnum += base * a.confidence
        cden += base
        contributions.append(
            {
                "article_id": a.article_id,
                "title": a.title[:160],
                "first_seen_at": a.first_seen_at.isoformat(),
                "age_days": round(age, 3),
                "polarity": round(a.polarity, 4),
                "relevance": round(a.relevance, 3),
                "decay": round(decay, 4),
                "dedup_weight": round(dup, 4),
                "credibility_weight": round(c, 4),
                "credibility": round(a.confidence, 4),
                "rejected": c == 0.0,
                "status": a.status,
                "weight": round(w, 6),
            }
        )
    signal = num / den if den > 1e-12 else 0.0
    for item in contributions:
        item["share"] = round(item["weight"] / den, 4) if den > 1e-12 else 0.0
        item["contribution"] = round(item["share"] * item["polarity"], 5)
    contributions.sort(key=lambda item: -abs(item["contribution"]))
    return AggregateResult(
        signal=float(signal),
        credibility_confidence=(cnum / cden) if cden > 1e-12 else None,
        n_articles=n,
        n_effective=float(den),
        contributions=contributions,
    )
