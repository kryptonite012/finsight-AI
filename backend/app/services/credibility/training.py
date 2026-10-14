"""Credibility-classifier training from labelled datasets.

Label mapping (documented, configurable):
  credible (1): 1, true, real, credible, mostly-true, verified
  not credible (0): 0, false, fake, fabricated, misleading, pants-fire, barely-true, not_credible
  excluded: half-true, unsure, anything else (counted and reported)

Scope warning: political-claim datasets (LIAR) and general fake-news corpora (FakeNewsNet) are NOT financial
misinformation datasets; models trained on them are reported with that scope and never as finance-validated.
"""

from __future__ import annotations

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import utcnow
from app.models import Dataset, ModelVersion, TrainingRun
from app.services.backtesting.service import _clean
from app.services.cleaning.engine import apply_mapping
from app.services.cleaning.service import load_dataset_frame
from app.services.credibility.classifier import engineered_features, train_credibility_model
from app.services.credibility.pipeline import clear_model_cache, reputation_for

POSITIVE = {"1", "true", "real", "credible", "mostly-true", "verified", "yes"}
NEGATIVE = {"0", "false", "fake", "fabricated", "misleading", "pants-fire", "barely-true", "not_credible", "not credible", "no"}


def map_label(v: object) -> int | None:
    s = str(v).strip().lower()
    if s in POSITIVE:
        return 1
    if s in NEGATIVE:
        return 0
    return None


def run_credibility_training(db: Session, run: TrainingRun, progress) -> ModelVersion:  # type: ignore[no-untyped-def]
    ds_id = run.config.get("dataset_id")
    ds = db.get(Dataset, ds_id) if ds_id else None
    if ds is None:
        raise ValueError("dataset_id of a labelled news dataset is required")
    if ds.user_id not in (None, run.user_id):
        raise PermissionError("dataset belongs to another user")
    progress(0.05, "loading labelled dataset")
    df = apply_mapping(load_dataset_frame(ds), ds.column_mapping or run.config.get("column_mapping"))
    if "title" not in df.columns or "label" not in df.columns:
        raise ValueError("labelled dataset needs 'title' and 'label' columns (map them in the Data Quality Center)")
    df["body"] = df["body"] if "body" in df.columns else ""
    df["publisher"] = df["publisher"] if "publisher" in df.columns else ""
    df["url"] = df["url"] if "url" in df.columns else ""
    labels = df["label"].map(map_label)
    excluded = int(labels.isna().sum())
    df = df[labels.notna()].copy()
    y = labels[labels.notna()].astype(int).to_numpy()
    texts = [f"{t}. {b}" for t, b in zip(df["title"].fillna(""), df["body"].fillna(""), strict=True)]
    feats = np.vstack([engineered_features(t, b, has_url=bool(str(u).strip()), source_reputation=reputation_for(str(p)))
                       for t, b, u, p in zip(df["title"].fillna(""), df["body"].fillna(""), df["url"].fillna(""), df["publisher"].fillna(""), strict=True)])
    version = f"logreg-{utcnow().strftime('%Y%m%d%H%M%S')}-s{run.seed}"
    trained_on = f"dataset #{ds.id} '{ds.name}' ({'SYNTHETIC' if ds.is_demo else ds.origin})"
    run.started_at = utcnow()
    model, metrics = train_credibility_model(texts, feats, y, name="credibility-logreg", version=version, trained_on=trained_on,
                                             seed=run.seed, C=float(run.config.get("C", 1.0)), progress=progress)
    metrics["excluded_ambiguous_labels"] = excluded
    metrics["registry_key"] = run.config.get("registry_key")
    metrics["label_distribution"] = {"credible": int(y.sum()), "not_credible": int(len(y) - y.sum())}
    metrics["scope_note"] = run.config.get("scope_note") or (
        "Synthetic demo labels: validates pipeline mechanics only, not real-world misinformation detection." if ds.is_demo
        else "Evaluated on a held-out split of the supplied dataset only; generalisation to other sources is not established.")
    path = get_settings().artifact_dir / "credibility" / f"{version}.joblib"
    sha = model.save(path)
    run.metrics = _clean(metrics)
    run.curves = {"reliability": metrics["test"]["reliability"]}
    mv = ModelVersion(user_id=run.user_id, name="credibility-logreg", family="credibility", version=version, provenance="trained_by_project",
                      lifecycle="evaluated", artifact_path=str(path), artifact_sha256=sha, training_data=trained_on,
                      training_data_is_synthetic=ds.is_demo, config=_clean(run.config), metrics=run.metrics, training_run_id=run.id,
                      notes=metrics["scope_note"])
    db.add(mv)
    db.flush()
    run.model_version_id = mv.id
    return mv


def activate_credibility_model(db: Session, mv: ModelVersion) -> None:
    for other in db.scalars(select(ModelVersion).where(ModelVersion.family == "credibility", ModelVersion.is_active.is_(True))):
        other.is_active = False
    mv.is_active = True
    mv.lifecycle = "approved"
    clear_model_cache()
