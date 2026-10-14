"""Claim-evidence matching against primary-source documents.

Retrieval: TF-IDF cosine similarity between the claim and candidate documents for the linked company,
restricted to documents first seen by the system at or before ``as_of`` (no look-ahead) and published
within a configurable window around the article.

Stance (rule-based, with an optional NLI model hook):
  * a *clarification/denial* document that is relevant to the claim contradicts it;
  * normalised numeric quantities that agree (±10%) support; disagree contradicts;
  * opposite event polarity contradicts; same event type with high relevance supports.
  * contradiction (and support without a numeric match) requires the document to be within PROXIMITY_DAYS
    of the article: documents far apart in time usually describe a different event of the same company.

Status rules (a missing filing is **never** proof of falsity):
  supported | contradicted | conflicting | insufficient_evidence | verification_unavailable
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.services.credibility.claims import Claim, Quantity, extract_quantities, polarity_of

_DENIAL = re.compile(
    r"\b(den(y|ies|ied)|baseless|no such|not aware|categorically|speculative|false|clarif\w+|has not (received|been awarded|entered))\b",
    re.I,
)

RELEVANCE_MIN = 0.12
RELEVANCE_DIRECT = 0.30
PROXIMITY_DAYS = 7.0


@dataclass
class EvidenceCandidate:
    id: int
    title: str
    body: str
    doc_type: str
    authority: str
    authority_level: float
    url: str | None
    published_at: datetime
    first_seen_at: datetime


@dataclass
class EvidenceMatch:
    evidence_id: int
    relevance: float
    stance: str  # supports | contradicts | neutral
    stance_score: float
    numeric_match: str
    date_consistent: bool
    direct: bool
    snippet: str
    method: str


@dataclass
class ClaimVerification:
    claim: Claim
    matches: list[EvidenceMatch] = field(default_factory=list)
    status: str = "insufficient_evidence"


@dataclass
class VerificationResult:
    status: str
    support_score: float | None  # in [-1, 1]; None if no evidence
    coverage: float  # share of claims with at least one relevant document
    claims: list[ClaimVerification]
    n_candidates: int


NliFn = Callable[[str, str], dict[str, float]]  # premise, hypothesis -> {entailment, contradiction, neutral}


def _numbers_agree(a: list[Quantity], b: list[Quantity]) -> str:
    comparable = [(x, y) for x in a for y in b if x.unit == y.unit and x.unit != "percent"]
    if not comparable:
        comparable = [(x, y) for x in a for y in b if x.unit == y.unit]
    if not comparable:
        return "n/a"
    for x, y in comparable:
        hi = max(abs(x.value), abs(y.value), 1e-9)
        if abs(x.value - y.value) / hi <= 0.10:
            return "match"
    return "mismatch"


def _snippet(body: str, claim: str, width: int = 280) -> str:
    words = {w for w in re.findall(r"[a-z]{4,}", claim.lower())}
    sentences = re.split(r"(?<=[.!?])\s+", body)
    best = max(sentences, key=lambda s: len(words & set(re.findall(r"[a-z]{4,}", s.lower()))), default="")
    return best[:width]


def verify_claims(
    claims: list[Claim],
    candidates: list[EvidenceCandidate],
    *,
    article_time: datetime,
    as_of: datetime,
    window_days: int = 45,
    nli: NliFn | None = None,
    coverage_available: bool = True,
) -> VerificationResult:
    if not coverage_available:
        return VerificationResult("verification_unavailable", None, 0.0, [ClaimVerification(c, [], "verification_unavailable") for c in claims], 0)
    eligible = [
        c for c in candidates
        if c.first_seen_at <= as_of and abs((c.published_at - article_time).total_seconds()) <= window_days * 86400
    ]
    if not claims:
        return VerificationResult("insufficient_evidence", None, 0.0, [], len(eligible))
    if not eligible:
        return VerificationResult("insufficient_evidence", None, 0.0, [ClaimVerification(c) for c in claims], 0)

    docs = [f"{e.title}. {e.body}" for e in eligible]
    vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words="english", min_df=1)
    mat = vec.fit_transform(docs + [c.text for c in claims])
    doc_m, claim_m = mat[: len(docs)], mat[len(docs):]
    sims = cosine_similarity(claim_m, doc_m)

    results: list[ClaimVerification] = []
    for ci, claim in enumerate(claims):
        cv = ClaimVerification(claim)
        for di, ev in enumerate(eligible):
            rel = float(sims[ci, di])
            if rel < RELEVANCE_MIN:
                continue
            text = f"{ev.title}. {ev.body}"
            num = _numbers_agree(claim.quantities, extract_quantities(text))
            denial = bool(_DENIAL.search(text)) or ev.doc_type == "clarification"
            ev_pol = polarity_of(text)
            stance, score, method = "neutral", 0.0, "tfidf+rules"
            if nli is not None:
                probs = nli(text[:1500], claim.text)
                method = "nli"
                if probs.get("entailment", 0) > 0.6:
                    stance, score = "supports", probs["entailment"]
                elif probs.get("contradiction", 0) > 0.6:
                    stance, score = "contradicts", -probs["contradiction"]
            gap_days = abs((ev.published_at - article_time).total_seconds()) / 86400
            near = gap_days <= PROXIMITY_DAYS  # same event window; older/newer documents usually describe other events
            if method != "nli" or stance == "neutral":
                if denial and near and rel >= RELEVANCE_MIN:
                    stance, score = "contradicts", -min(1.0, 0.5 + rel)
                elif num == "mismatch" and near and rel >= RELEVANCE_DIRECT:
                    stance, score = "contradicts", -min(1.0, 0.4 + rel)
                elif num == "match":
                    stance, score = "supports", min(1.0, 0.5 + rel)
                elif near and claim.polarity != "neutral" and ev_pol != "neutral" and ev_pol != claim.polarity and rel >= RELEVANCE_DIRECT:
                    stance, score = "contradicts", -min(1.0, 0.3 + rel)
                elif near and rel >= RELEVANCE_DIRECT:
                    stance, score = "supports", min(1.0, 0.2 + rel)
            score *= ev.authority_level
            date_ok = True
            if claim.dates:
                date_ok = any(abs((datetime.fromisoformat(d).date() - ev.published_at.date()).days) <= 7 for d in claim.dates)
            cv.matches.append(
                EvidenceMatch(ev.id, round(rel, 4), stance, round(score, 4), num, date_ok,
                              rel >= RELEVANCE_DIRECT, _snippet(ev.body or ev.title, claim.text), method)
            )
        cv.matches.sort(key=lambda m: -m.relevance)
        cv.matches = cv.matches[:5]
        sup = [m for m in cv.matches if m.stance == "supports"]
        con = [m for m in cv.matches if m.stance == "contradicts"]
        if sup and con:
            cv.status = "conflicting"
        elif con:
            cv.status = "contradicted"
        elif sup:
            cv.status = "supported"
        else:
            cv.status = "insufficient_evidence"
        results.append(cv)

    covered = [r for r in results if r.matches]
    coverage = len(covered) / len(results)
    statuses = {r.status for r in results}
    if "contradicted" in statuses and "supported" in statuses or "conflicting" in statuses:
        status = "conflicting"
    elif "contradicted" in statuses:
        status = "contradicted"
    elif "supported" in statuses:
        status = "supported"
    else:
        status = "insufficient_evidence"
    scores = [m.stance_score for r in results for m in r.matches if m.stance != "neutral"]
    support = max(-1.0, min(1.0, sum(scores) / len(scores))) if scores else None
    return VerificationResult(status, support, coverage, results, len(eligible))


def evidence_window(article_time: datetime, days: int = 45) -> tuple[datetime, datetime]:
    return article_time - timedelta(days=days), article_time + timedelta(days=days)
