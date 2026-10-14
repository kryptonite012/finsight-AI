"""Dedicated credibility classifier (separate from sentiment).

Two implementations behind one interface:

* ``HeuristicCredibilityModel`` — transparent, *uncalibrated* baseline using hand-specified weights over
  stylistic/provenance features. It never produces a 0–100 "calibrated" score.
* ``TrainedCredibilityModel`` — logistic regression over TF-IDF n-grams + engineered features, trained by
  this platform on a labelled dataset, then Platt-calibrated on a held-out calibration split. Calibration
  quality (ECE, Brier) is stored with the model. Explanations are exact linear SHAP values in log-odds
  space (coef * (x - E[x]) under a feature-independence assumption).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from scipy import sparse
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.model_selection import train_test_split

HYPE = re.compile(
    r"\b(guaranteed|sure[- ]shot|multibagger|to the moon|skyrocket\w*|100x|10x|jackpot|insider tip|don'?t miss|"
    r"huge news|massive|explosive|secret|leaked|whatsapp|telegram|act now|before it'?s too late|breaking)\b",
    re.I,
)
ANON = re.compile(r"\b(sources say|according to sources|people familiar|unnamed|rumou?r\w*|buzz|chatter|speculat\w*)\b", re.I)
HEDGE = re.compile(r"\b(may|might|could|reportedly|allegedly|likely|possibly)\b", re.I)
ATTRIB = re.compile(r"\b(exchange filing|regulatory filing|said in a statement|told (the )?(exchange|bse|nse)|annual report|press release|filing with)\b", re.I)

FEATURE_NAMES = [
    "hype_terms", "anonymous_sourcing", "hedging", "attribution", "exclamations", "caps_ratio",
    "has_url", "numeric_specificity", "length_log", "source_reputation", "duplicate_count_log", "question_marks",
]


def engineered_features(title: str, body: str, *, has_url: bool, source_reputation: float | None,
                        cluster_size: int = 1) -> np.ndarray:
    text = f"{title}. {body}"
    words = re.findall(r"[A-Za-z]{2,}", text)
    caps = sum(1 for w in words if w.isupper() and len(w) > 2)
    n = max(len(words), 1)
    nums = len(re.findall(r"\d", text))
    return np.array([
        min(len(HYPE.findall(text)), 5),
        min(len(ANON.findall(text)), 5),
        min(len(HEDGE.findall(text)), 8) / 2.0,
        min(len(ATTRIB.findall(text)), 3),
        min(text.count("!"), 5),
        caps / n * 10,
        1.0 if has_url else 0.0,
        min(nums, 30) / 10.0,
        math.log1p(n) / 3.0,
        0.5 if source_reputation is None else float(source_reputation),
        math.log1p(max(cluster_size - 1, 0)),
        min(text.count("?"), 3),
    ], dtype=float)


@dataclass
class CredibilityPrediction:
    probability: float  # P(credible)
    calibrated: bool
    contributions: list[dict[str, Any]]
    base_value: float
    model_name: str
    model_version: str


class HeuristicCredibilityModel:
    name = "credibility-heuristic"
    version = "heuristic-1.0"
    calibrated = False
    trained_on = "none (hand-specified weights)"
    provenance = "heuristic"
    _w = np.array([-0.9, -0.7, -0.15, 0.6, -0.35, -0.25, 0.3, 0.12, 0.1, 1.2, -0.05, -0.3])
    _bias = -0.35
    _ref = np.array([0, 0, 0.5, 0.3, 0, 0.5, 0.6, 0.8, 1.5, 0.5, 0, 0], dtype=float)

    def predict(self, feats: np.ndarray, text: str) -> CredibilityPrediction:
        contrib = self._w * (feats - self._ref)
        base = float(self._bias + self._w @ self._ref)
        logit = base + float(contrib.sum())
        p = 1 / (1 + math.exp(-logit))
        items = [{"feature": f, "value": round(float(v), 4), "contribution": round(float(c), 4)}
                 for f, v, c in zip(FEATURE_NAMES, feats, contrib, strict=True)]
        items.sort(key=lambda d: -abs(d["contribution"]))
        return CredibilityPrediction(p, False, items, base, self.name, self.version)


class TrainedCredibilityModel:
    provenance = "trained_by_project"

    def __init__(self, vectorizer: TfidfVectorizer, clf: LogisticRegression, platt: LogisticRegression,
                 feat_mean: np.ndarray, feat_scale: np.ndarray, text_mean: np.ndarray, meta: dict[str, Any]):
        self.vectorizer = vectorizer
        self.clf = clf
        self.platt = platt
        self.feat_mean = feat_mean
        self.feat_scale = feat_scale
        self.text_mean = text_mean
        self.meta = meta
        self.name = meta.get("name", "credibility-logreg")
        self.version = meta.get("version", "unversioned")
        self.calibrated = True
        self.trained_on = meta.get("trained_on", "")

    def _design(self, texts: list[str], feats: np.ndarray) -> sparse.csr_matrix:
        X_text = self.vectorizer.transform(texts)
        X_feat = sparse.csr_matrix((feats - self.feat_mean) / self.feat_scale)
        return sparse.hstack([X_text, X_feat]).tocsr()

    def predict(self, feats: np.ndarray, text: str) -> CredibilityPrediction:
        X = self._design([text], feats.reshape(1, -1))
        raw = float(self.clf.decision_function(X)[0])
        p = float(self.platt.predict_proba(np.array([[raw]]))[0, 1])
        coef = self.clf.coef_[0]
        n_text = len(self.vectorizer.vocabulary_)
        x = X.toarray()[0]
        ref = np.concatenate([self.text_mean, np.zeros(len(FEATURE_NAMES))])
        phi = coef * (x - ref)
        base = float(self.clf.intercept_[0] + coef @ ref)
        vocab_inv = {i: t for t, i in self.vectorizer.vocabulary_.items()}
        items: list[dict[str, Any]] = []
        for j in np.argsort(-np.abs(phi))[:15]:
            if abs(phi[j]) < 1e-6:
                continue
            if j < n_text:
                items.append({"feature": f"term:{vocab_inv[j]}", "value": round(float(x[j]), 4), "contribution": round(float(phi[j]), 4)})
            else:
                k = j - n_text
                items.append({"feature": FEATURE_NAMES[k], "value": round(float(feats[k]), 4), "contribution": round(float(phi[j]), 4)})
        return CredibilityPrediction(p, True, items, base, self.name, self.version)

    def save(self, path: Path) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self, path)
        return hashlib.sha256(path.read_bytes()).hexdigest()

    @staticmethod
    def load(path: Path) -> TrainedCredibilityModel:
        obj = joblib.load(path)
        if not isinstance(obj, TrainedCredibilityModel):
            raise TypeError("artifact is not a TrainedCredibilityModel")
        return obj


def expected_calibration_error(y: np.ndarray, p: np.ndarray, bins: int = 10) -> float:
    edges = np.linspace(0, 1, bins + 1)
    ece = 0.0
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        m = (p >= lo) & (p < hi if hi < 1 else p <= hi)
        if m.any():
            ece += m.mean() * abs(p[m].mean() - y[m].mean())
    return float(ece)


def reliability_curve(y: np.ndarray, p: np.ndarray, bins: int = 10) -> list[dict[str, float]]:
    edges = np.linspace(0, 1, bins + 1)
    out = []
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        m = (p >= lo) & (p < hi if hi < 1 else p <= hi)
        if m.any():
            out.append({"bin_low": float(lo), "bin_high": float(hi), "mean_predicted": float(p[m].mean()),
                        "observed_rate": float(y[m].mean()), "count": int(m.sum())})
    return out


def classification_report(y: np.ndarray, p: np.ndarray, threshold: float = 0.5) -> dict[str, Any]:
    pred = (p >= threshold).astype(int)
    cm = confusion_matrix(y, pred, labels=[0, 1])
    tn, fp, fn, tp = (int(v) for v in cm.ravel())
    per_class = f1_score(y, pred, average=None, labels=[0, 1], zero_division=0)
    return {
        "n": int(len(y)),
        "accuracy": float(accuracy_score(y, pred)),
        "precision_credible": float(precision_score(y, pred, zero_division=0)),
        "recall_credible": float(recall_score(y, pred, zero_division=0)),
        "macro_f1": float(f1_score(y, pred, average="macro", zero_division=0)),
        "f1_not_credible": float(per_class[0]),
        "f1_credible": float(per_class[1]),
        "confusion_matrix": {"labels": ["not_credible", "credible"], "matrix": cm.tolist()},
        # positive class for misinformation detection = not credible
        "false_positive_rate": float(fn / (fn + tp)) if (fn + tp) else None,  # credible flagged as not credible
        "false_negative_rate": float(fp / (fp + tn)) if (fp + tn) else None,  # misinformation passed as credible
        "brier": float(brier_score_loss(y, p)),
        # area under the precision-recall curve for the misleading (not credible) class, scored by 1 - p
        "pr_auc_not_credible": float(average_precision_score(1 - y, 1 - p)) if 0 < int(y.sum()) < len(y) else None,
        "ece": expected_calibration_error(y, p),
        "reliability": reliability_curve(y, p),
    }


def train_credibility_model(
    texts: list[str], feats: np.ndarray, labels: np.ndarray, *, name: str, version: str, trained_on: str,
    seed: int = 42, C: float = 1.0, test_size: float = 0.2, calib_size: float = 0.2, progress: Any = None,
) -> tuple[TrainedCredibilityModel, dict[str, Any]]:
    """Stratified split into train / calibration / test. Test is touched exactly once at the end."""
    y = np.asarray(labels).astype(int)
    if len(set(y.tolist())) < 2:
        raise ValueError("training data must contain both classes")
    if len(y) < 40:
        raise ValueError("at least 40 labelled examples are required")
    idx = np.arange(len(y))
    tr_idx, te_idx = train_test_split(idx, test_size=test_size, stratify=y, random_state=seed)
    tr_idx, ca_idx = train_test_split(tr_idx, test_size=calib_size, stratify=y[tr_idx], random_state=seed)
    vec = TfidfVectorizer(ngram_range=(1, 2), min_df=2, max_features=20000, sublinear_tf=True, stop_words="english")
    Xt_tr = vec.fit_transform([texts[i] for i in tr_idx])
    f_mean = feats[tr_idx].mean(axis=0)
    f_scale = feats[tr_idx].std(axis=0) + 1e-6
    text_mean = np.asarray(Xt_tr.mean(axis=0)).ravel()

    def design(ix: np.ndarray) -> sparse.csr_matrix:
        return sparse.hstack([vec.transform([texts[i] for i in ix]), sparse.csr_matrix((feats[ix] - f_mean) / f_scale)]).tocsr()

    if progress:
        progress(0.3, "fitting logistic regression")
    clf = LogisticRegression(C=C, max_iter=2000, class_weight="balanced", random_state=seed)
    clf.fit(design(tr_idx), y[tr_idx])
    if progress:
        progress(0.6, "Platt calibration on held-out calibration split")
    platt = LogisticRegression(random_state=seed)
    platt.fit(clf.decision_function(design(ca_idx)).reshape(-1, 1), y[ca_idx])
    model = TrainedCredibilityModel(vec, clf, platt, f_mean, f_scale, text_mean,
                                    {"name": name, "version": version, "trained_on": trained_on, "seed": seed, "C": C})
    if progress:
        progress(0.8, "evaluating on untouched test split")

    def probs(ix: np.ndarray) -> np.ndarray:
        return platt.predict_proba(clf.decision_function(design(ix)).reshape(-1, 1))[:, 1]

    metrics = {
        "split": {"train": int(len(tr_idx)), "calibration": int(len(ca_idx)), "test": int(len(te_idx)), "seed": seed},
        "test": classification_report(y[te_idx], probs(te_idx)),
        "calibration_split": classification_report(y[ca_idx], probs(ca_idx)),
        "train": {"accuracy": float(accuracy_score(y[tr_idx], (probs(tr_idx) >= 0.5).astype(int)))},
    }
    return model, metrics


def model_fingerprint(meta: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(meta, sort_keys=True, default=str).encode()).hexdigest()[:12]
