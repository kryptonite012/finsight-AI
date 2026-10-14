r"""Credibility combination (research paper, Section 3.5): source reputation (Eq. 10) and the stacked model (Eq. 11).

Source reputation, Beta posterior (Eq. 10)
    q_j = (alpha0 + a_j) / (alpha0 + beta0 + a_j + b_j)
    a_j / b_j = verified-genuine / verified-false items from source j that were known *before* the assessment time
    (filing outcomes: supported -> genuine, contradicted -> false; accepted analyst labels override them).
    Prior: a configured publisher prior q0 becomes Beta(q0 * K, (1 - q0) * K) with strength K = 10;
    new and anonymous sources start at Beta(2, 2) (mean 0.5) and have to earn trust.

Stacked credibility (Eq. 11)
    c_k = sigma(b0 + b1 logit(p_text) + b2 V+ + b3 V- + b4 logit(q_j) + b5' x_ctx), then isotonic calibration
    p_text  text model Pr(credible)  (= 1 - pi_k, the paper's misleading probability)
    V+ / V- indicator that a retrieved filing supports / refutes a claim
    x_ctx   context priors: liquidity (log median traded value), small/micro-cap band, re-share burst

Until a stacker is trained on labelled articles (``train_stacker``), documented prior coefficients are used and the
output is reported as *not calibrated*. Absence of evidence is neutral: it never sets V-.
"""

from __future__ import annotations

import io
import logging
import math
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import joblib
import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import utcnow
from app.models import (
    AnalystFeedback,
    ArticleTicker,
    CredibilityAssessment,
    MarketPrice,
    ModelVersion,
    NewsArticle,
    SourceReputationEvent,
    Symbol,
)

log = logging.getLogger(__name__)

PRIOR_STRENGTH = 10.0
UNKNOWN_PRIOR = (2.0, 2.0)
FEATURES = ["logit_text", "v_plus", "v_minus", "logit_reputation", "liquidity", "small_cap", "reshare_burst"]
# Documented prior coefficients (heuristic, NOT fitted): used until a stacker is trained and activated.
PRIOR_COEF = {"intercept": 0.2, "logit_text": 1.0, "v_plus": 2.0, "v_minus": -3.0, "logit_reputation": 0.8,
              "liquidity": 0.25, "small_cap": -0.3, "reshare_burst": -0.2}
FAMILY = "credibility_stacker"
NEGATIVE_LABELS = {"not_credible", "fabricated", "misleading", "exaggerated", "fake", "false", "0"}
POSITIVE_LABELS = {"credible", "genuine", "verified", "true", "1"}


def _logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def norm_source(publisher: str | None) -> str:
    return (publisher or "unknown").strip().lower()[:200] or "unknown"


# ------------------------------------------------------------------------------------- Eq. 10
def source_prior(publisher: str | None) -> tuple[float, float]:
    from app.services.credibility.pipeline import reputation_for

    q0 = reputation_for(publisher or "")
    if q0 is None:
        return UNKNOWN_PRIOR
    return q0 * PRIOR_STRENGTH, (1 - q0) * PRIOR_STRENGTH


def source_posterior(db: Session, publisher: str | None, as_of: datetime, exclude_article_id: int | None = None) -> dict[str, Any]:
    a0, b0 = source_prior(publisher)
    q = (select(SourceReputationEvent.outcome, func.count()).where(SourceReputationEvent.source == norm_source(publisher),
                                                                   SourceReputationEvent.at <= as_of)
         .group_by(SourceReputationEvent.outcome))
    if exclude_article_id is not None:
        q = q.where(SourceReputationEvent.article_id != exclude_article_id)
    counts = dict(db.execute(q).all())
    a, b = int(counts.get("genuine", 0)), int(counts.get("false", 0))
    return {"q_hat": (a0 + a) / (a0 + b0 + a + b), "alpha0": round(a0, 3), "beta0": round(b0, 3), "genuine": a, "false": b}


def record_outcome(db: Session, article: NewsArticle, outcome: str, origin: str, at: datetime) -> None:
    """Add/replace the reputation outcome of one article. Analyst outcomes are never overwritten by evidence."""
    ev = db.scalar(select(SourceReputationEvent).where(SourceReputationEvent.article_id == article.id))
    if ev is not None and ev.origin == "analyst" and origin != "analyst":
        return
    if outcome not in ("genuine", "false"):
        if ev is not None and origin == ev.origin:
            db.delete(ev)
        return
    if ev is None:
        db.add(SourceReputationEvent(article_id=article.id, source=norm_source(article.publisher), outcome=outcome, origin=origin, at=at))
    else:
        ev.outcome, ev.origin, ev.at = outcome, origin, at


def record_analyst_label(db: Session, fb: AnalystFeedback) -> None:
    art = db.get(NewsArticle, fb.article_id)
    if art is None or fb.review_status != "accepted":
        return
    outcome = "genuine" if fb.analyst_label == "credible" else "false" if fb.analyst_label in ("misleading", "fabricated") else "none"
    record_outcome(db, art, outcome, "analyst", fb.reviewed_at or utcnow())


# ------------------------------------------------------------------------------------- context priors
def context_features(db: Session, symbol_ids: list[int], as_of: datetime, cluster_size: int) -> dict[str, float]:
    liquidity, small = 0.0, 0.0
    if symbol_ids:
        sym = db.get(Symbol, symbol_ids[0])
        rows = db.execute(select(MarketPrice.close, MarketPrice.volume).where(MarketPrice.symbol_id == symbol_ids[0],
                                                                              MarketPrice.trade_date < as_of.date())
                          .order_by(MarketPrice.trade_date.desc()).limit(20)).all()
        values = [c * v for c, v in rows if c and v]
        if values:
            # log10 of median daily traded value, centred on Rs 10 crore (1e8) and clipped
            liquidity = max(-2.0, min(2.0, (math.log10(float(np.median(values))) - 8.0) / 1.5))
        if sym is not None and sym.market_cap_bucket in ("small", "micro", "sme"):
            small = 1.0
    return {"liquidity": round(liquidity, 4), "small_cap": small, "reshare_burst": round(math.log1p(max(0, cluster_size - 1)), 4)}


# ------------------------------------------------------------------------------------- Eq. 11
@dataclass
class Stacker:
    coef: dict[str, float] = field(default_factory=lambda: dict(PRIOR_COEF))
    isotonic: Any = None  # sklearn IsotonicRegression fitted on a held-out calibration fold
    name: str = "credibility-stacker-prior"
    version: str = "prior-v1"
    trained: bool = False

    @property
    def calibrated(self) -> bool:
        return self.isotonic is not None

    def raw(self, x: dict[str, float]) -> float:
        z = self.coef.get("intercept", 0.0) + sum(self.coef.get(k, 0.0) * x.get(k, 0.0) for k in FEATURES)
        return 1.0 / (1.0 + math.exp(-z))

    def predict(self, x: dict[str, float]) -> float:
        r = self.raw(x)
        if self.isotonic is not None:
            r = float(self.isotonic.predict([r])[0])
        return min(max(r, 0.0), 1.0)

    def contributions(self, x: dict[str, float]) -> dict[str, float]:
        return {k: round(self.coef.get(k, 0.0) * x.get(k, 0.0), 4) for k in FEATURES}


def stack_inputs(p_text: float, evidence_status: str, q_hat: float, ctx: dict[str, float]) -> dict[str, float]:
    return {"logit_text": round(_logit(p_text), 4), "v_plus": 1.0 if evidence_status == "supported" else 0.0,
            "v_minus": 1.0 if evidence_status == "contradicted" else 0.0, "logit_reputation": round(_logit(q_hat), 4), **ctx}


_cache: dict[str, Stacker] = {}
_lock = threading.Lock()


def clear_stacker_cache() -> None:
    with _lock:
        _cache.clear()


def get_stacker(db: Session) -> Stacker:
    with _lock:
        if "active" in _cache:
            return _cache["active"]
    st = Stacker()
    mv = db.scalar(select(ModelVersion).where(ModelVersion.family == FAMILY, ModelVersion.is_active.is_(True)).limit(1))
    if mv is not None and mv.artifact_path:
        try:
            blob = joblib.load(mv.artifact_path)
            st = Stacker(blob["coef"], blob.get("isotonic"), mv.name, mv.version, True)
        except Exception as e:  # missing/corrupt artifact: fall back to the documented prior, loudly
            log.warning("could not load stacker %s (%s); using prior coefficients", mv.version, e)
    with _lock:
        _cache["active"] = st
    return st


# ------------------------------------------------------------------------------------- training + evaluation
def _label(a: NewsArticle, fb: dict[int, str]) -> int | None:
    v = (fb.get(a.id) or a.demo_label or "").strip().lower()
    if v in POSITIVE_LABELS:
        return 1
    if v in NEGATIVE_LABELS:
        return 0
    return None


def _ece(y: np.ndarray, p: np.ndarray, bins: int = 10) -> float:
    edges = np.linspace(0, 1, bins + 1)
    e = 0.0
    for i in range(bins):
        m = (p >= edges[i]) & ((p < edges[i + 1]) if i < bins - 1 else (p <= edges[i + 1]))
        if m.any():
            e += m.mean() * abs(y[m].mean() - p[m].mean())
    return float(e)


def evaluate(y: np.ndarray, p: np.ndarray, theta: float, bands: list[str] | None = None) -> dict[str, Any]:
    """Paper Section 3.9.4 credibility metrics. Positive class for PR-AUC / recall = misleading (y = 0)."""
    from sklearn.metrics import average_precision_score, f1_score, precision_score, recall_score

    pred_mis = (p < theta).astype(int)
    mis = (y == 0).astype(int)
    out: dict[str, Any] = {
        "n": int(len(y)), "macro_f1": float(f1_score(mis, pred_mis, average="macro", zero_division=0)),
        "precision_misleading": float(precision_score(mis, pred_mis, zero_division=0)),
        "recall_misleading": float(recall_score(mis, pred_mis, zero_division=0)),
        "false_positive_rate": float(((pred_mis == 1) & (mis == 0)).sum() / max(1, (mis == 0).sum())),
        "pr_auc_misleading": float(average_precision_score(mis, 1 - p)) if 0 < mis.sum() < len(mis) else None,
        "ece": _ece(y.astype(float), p),
    }
    if bands is not None:
        by: dict[str, Any] = {}
        for b in sorted(set(bands)):
            m = np.array([x == b for x in bands])
            genuine = m & (mis == 0)
            by[b] = {"n": int(m.sum()), "genuine": int(genuine.sum()),
                     "false_positive_rate": float((pred_mis[genuine] == 1).mean()) if genuine.any() else None}
        out["fpr_by_market_cap_band"] = by
    return out


def train_stacker(db: Session, *, is_demo: bool, seed: int = 42, C: float = 1.0, theta: float = 0.5,
                  user_id: int | None = None) -> ModelVersion:
    """Fit Eq. 11 on labelled articles (demo ground truth or accepted analyst labels), time-split 60/20/20:
    logistic on the earliest 60%, isotonic calibration on the next 20%, metrics on the latest 20%."""
    from sklearn.isotonic import IsotonicRegression
    from sklearn.linear_model import LogisticRegression

    fb = {aid: lab for aid, lab in db.execute(select(AnalystFeedback.article_id, AnalystFeedback.analyst_label)
                                                .where(AnalystFeedback.review_status == "accepted"))}
    arts = list(db.scalars(select(NewsArticle).where(NewsArticle.is_demo.is_(is_demo), NewsArticle.processing_status == "processed")
                           .order_by(NewsArticle.first_seen_at)))
    rows: list[tuple[NewsArticle, int, dict[str, float], CredibilityAssessment]] = []
    for a in arts:
        y = _label(a, fb)
        if y is None:
            continue
        ca = db.scalar(select(CredibilityAssessment).where(CredibilityAssessment.article_id == a.id)
                       .order_by(CredibilityAssessment.as_of.desc(), CredibilityAssessment.id.desc()).limit(1))
        x = (ca.features or {}).get("stack_inputs") if ca else None
        if x:
            rows.append((a, y, x, ca))
    ys = np.array([r[1] for r in rows])
    if len(rows) < 60 or len(set(ys.tolist())) < 2:
        raise ValueError(f"need at least 60 labelled, assessed articles with both classes (found {len(rows)})")
    X = np.array([[r[2].get(k, 0.0) for k in FEATURES] for r in rows])
    n = len(rows)
    tr, ca_end = int(n * 0.6), int(n * 0.8)
    clf = LogisticRegression(C=C, max_iter=2000, random_state=seed)
    clf.fit(X[:tr], ys[:tr])
    coef = {"intercept": float(clf.intercept_[0]), **{k: float(v) for k, v in zip(FEATURES, clf.coef_[0], strict=True)}}
    iso = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
    iso.fit(clf.predict_proba(X[tr:ca_end])[:, 1], ys[tr:ca_end])
    st = Stacker(coef, iso, "credibility-stacker", "", True)
    test = rows[ca_end:]
    p_test = np.array([st.predict(r[2]) for r in test])
    bands = []
    for a, *_ in test:
        sid = db.scalar(select(ArticleTicker.symbol_id).where(ArticleTicker.article_id == a.id).limit(1))
        sym = db.get(Symbol, sid) if sid else None
        bands.append(sym.market_cap_bucket if sym else "no_symbol")
    metrics = {"split": {"method": "time (first_seen_at)", "train": tr, "calibration": ca_end - tr, "test": n - ca_end},
               "test": evaluate(ys[ca_end:], p_test, theta, bands),
               "prior_coefficients_test": evaluate(ys[ca_end:], np.array([Stacker().predict(r[2]) for r in test]), theta),
               "time_to_correct_flag": time_to_correct_flag(db, st, [r[0] for r in test if r[1] == 0], theta),
               "coefficients": {k: round(v, 4) for k, v in coef.items()}, "theta": theta,
               "label_source": "synthetic demo ground truth" if is_demo else "accepted analyst labels"}
    version = f"stacker-{utcnow().strftime('%Y%m%d%H%M%S')}-s{seed}"
    path = get_settings().artifact_dir / "credibility" / f"{version}.joblib"
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    joblib.dump({"coef": coef, "isotonic": iso, "features": FEATURES}, buf)
    path.write_bytes(buf.getvalue())
    import hashlib

    mv = ModelVersion(user_id=user_id, name="credibility-stacker", family=FAMILY, version=version, provenance="trained_by_project",
                      lifecycle="evaluated", artifact_path=str(path), artifact_sha256=hashlib.sha256(buf.getvalue()).hexdigest(),
                      training_data=f"{n} labelled {'SYNTHETIC demo' if is_demo else 'real'} articles", training_data_is_synthetic=is_demo,
                      config={"C": C, "seed": seed, "theta": theta, "features": FEATURES}, metrics=metrics,
                      notes="Eq. 11 stacked logistic + isotonic calibration. " + (
                          "Synthetic labels: validates mechanics only." if is_demo else "Evaluated on the latest 20% of labelled articles."))
    db.add(mv)
    db.flush()
    return mv


def time_to_correct_flag(db: Session, st: Stacker, misleading: list[NewsArticle], theta: float) -> dict[str, Any]:
    """Delay from first appearance to the first assessment whose credibility falls below theta (paper 3.9.4)."""
    delays: list[float] = []
    never = 0
    for a in misleading:
        cas = db.scalars(select(CredibilityAssessment).where(CredibilityAssessment.article_id == a.id)
                         .order_by(CredibilityAssessment.as_of)).all()
        hit = next((c for c in cas if (c.features or {}).get("stack_inputs") and st.predict(c.features["stack_inputs"]) < theta), None)
        if hit is None:
            never += 1
        else:
            delays.append(max(0.0, (hit.as_of - a.first_seen_at) / timedelta(minutes=1)))
    return {"n_misleading": len(misleading), "flagged": len(delays), "never_flagged": never,
            "median_minutes": float(np.median(delays)) if delays else None,
            "note": "Assessment times are system first-seen / evidence times, not wall-clock latency."}


def activate_stacker(db: Session, mv: ModelVersion) -> None:
    for other in db.scalars(select(ModelVersion).where(ModelVersion.family == FAMILY, ModelVersion.is_active.is_(True))):
        other.is_active = False
    mv.is_active = True
    mv.lifecycle = "approved"
    clear_stacker_cache()
