#!/usr/bin/env python
"""Reproducible evaluation runner (writes JSON results to ml/evaluation/results/).

    # credibility classifier on a labelled CSV (title, body, label[, publisher, url])
    python scripts/run_evaluation.py credibility --csv path/to/labelled.csv --registry-key fakenewsnet --seed 42

    # walk-forward backtest from a JSON config (see backend/app/services/backtesting/engine.py DEFAULT_CONFIG)
    python scripts/run_evaluation.py backtest --config ml/evaluation/configs/demo_baselines.json

Results record the dataset hash, seed, configuration and code version. Synthetic data is labelled as such.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

OUT = ROOT / "ml" / "evaluation" / "results"


def credibility(a: argparse.Namespace) -> dict:
    from app.services.cleaning.engine import apply_mapping
    from app.services.credibility.classifier import engineered_features, train_credibility_model
    from app.services.credibility.pipeline import reputation_for
    from app.services.credibility.training import map_label

    raw = Path(a.csv).read_bytes()
    df = apply_mapping(pd.read_csv(Path(a.csv), dtype=str, keep_default_na=False), None)
    labels = df["label"].map(map_label)
    df = df[labels.notna()]
    y = labels[labels.notna()].astype(int).to_numpy()
    body = df["body"] if "body" in df else pd.Series([""] * len(df), index=df.index)
    texts = [f"{t}. {b}" for t, b in zip(df["title"], body, strict=True)]
    feats = np.vstack([engineered_features(t, b, has_url=bool(df.get("url", pd.Series([""] * len(df))).iloc[i]),
                                           source_reputation=reputation_for(str(df.get("publisher", pd.Series([""] * len(df))).iloc[i])))
                       for i, (t, b) in enumerate(zip(df["title"], body, strict=True))])
    _, metrics = train_credibility_model(texts, feats, y, name="credibility-logreg", version="eval", trained_on=a.csv, seed=a.seed)
    return {"task": "credibility", "dataset": a.csv, "sha256": hashlib.sha256(raw).hexdigest(), "registry_key": a.registry_key,
            "excluded_ambiguous": int(labels.isna().sum()), "metrics": metrics}


def backtest(a: argparse.Namespace) -> dict:
    from sqlalchemy import select

    from app.db.session import session_scope
    from app.models import Symbol
    from app.services.backtesting.data import load_research_data
    from app.services.backtesting.engine import merge_config, run_walk_forward
    from app.services.backtesting.service import _clean, code_version
    from app.services.sentiment.aggregation import AggregationParams

    cfg = merge_config(json.loads(Path(a.config).read_text()))
    with session_scope() as db:
        uni = cfg.get("universe", {"mode": "demo"})
        if uni.get("mode", "demo") == "demo":
            syms = list(db.scalars(select(Symbol).where(Symbol.is_demo.is_(True), Symbol.asset_type == "equity").order_by(Symbol.ticker)))
            bench = db.scalar(select(Symbol).where(Symbol.is_demo.is_(True), Symbol.asset_type == "index"))
        else:
            syms = list(db.scalars(select(Symbol).where(Symbol.exchange == "NSE", Symbol.ticker.in_(uni.get("tickers", [])))))
            bench = db.scalar(select(Symbol).where(Symbol.exchange == "NSE", Symbol.asset_type == "index"))
        data = load_research_data(db, syms, bench, date.fromisoformat(cfg.get("start_date") or "2000-01-01"),
                                  date.fromisoformat(cfg.get("end_date") or date.today().isoformat()), AggregationParams())
        res = run_walk_forward(data, cfg, progress=lambda f, m: print(f"{f:5.0%} {m}"))
    return {"task": "backtest", "config": cfg, "code_version": code_version(), "data_is_synthetic": data.panel.is_demo,
            "test_period": res["test_period"], "metrics": _clean(res["metrics"]), "statistics": _clean(res["statistics"]),
            "folds": res["folds"], "warnings": res["warnings"], "unavailable": res["unavailable"]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("credibility")
    c.add_argument("--csv", required=True)
    c.add_argument("--registry-key", default=None)
    c.add_argument("--seed", type=int, default=42)
    b = sub.add_parser("backtest")
    b.add_argument("--config", required=True)
    a = ap.parse_args()
    result = credibility(a) if a.cmd == "credibility" else backtest(a)
    result["generated_at"] = datetime.now(UTC).isoformat()
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{a.cmd}_{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}.json"
    path.write_text(json.dumps(result, indent=2, default=str))
    print(f"Wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
