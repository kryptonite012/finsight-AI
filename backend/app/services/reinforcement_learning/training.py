"""Standalone RL training runs (Model Training page) with validation evaluation and model registration."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

import numpy as np
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import utcnow
from app.models import ModelVersion, TrainingRun
from app.services.backtesting.data import FeatureScaler, load_research_data
from app.services.backtesting.engine import _eval_policy, merge_config
from app.services.backtesting.service import _clean, resolve_universe
from app.services.portfolio.constraints import ConstraintConfig
from app.services.reinforcement_learning.agents import hardware_info, rl_available, train_agent
from app.services.reinforcement_learning.env import EnvSpec, PortfolioEnv
from app.services.sentiment.aggregation import AggregationParams


def run_rl_training(db: Session, run: TrainingRun, progress: Any, should_cancel: Any) -> ModelVersion:
    ok, why = rl_available()
    if not ok:
        raise RuntimeError(why)
    s = get_settings()
    cfg = merge_config(run.config)
    algo = run.algorithm
    if algo not in ("ppo", "dqn"):
        raise ValueError("algorithm must be ppo or dqn")
    timesteps = int(cfg.get("timesteps", 15000))
    if timesteps > s.max_training_timesteps:
        raise ValueError(f"timesteps exceeds the configured resource limit ({s.max_training_timesteps})")
    mode = cfg.get("sentiment_mode", "weighted")
    syms, bench, _ = resolve_universe(db, run.user_id, cfg.get("universe", {"mode": "demo"}))
    agg = AggregationParams(**{k: v for k, v in cfg["aggregation"].items() if k in AggregationParams.__dataclass_fields__})
    progress(0.02, "loading point-in-time data")
    data = load_research_data(db, syms, bench, date.fromisoformat(cfg.get("start_date") or "2000-01-01"),
                              date.fromisoformat(cfg.get("end_date") or date.today().isoformat()), agg)
    dates = data.panel.dates
    train_end = date.fromisoformat(cfg["train_end"]) if cfg.get("train_end") else dates[int(len(dates) * 0.7)]
    t_end = max(i for i, d in enumerate(dates) if d <= train_end) + 1
    em = int(cfg["embargo_days"])
    v0, v1 = t_end + em, min(len(dates) - 1, t_end + em + int(cfg["val_days"]))
    if t_end - 60 < 120 or v1 - v0 < 20:
        raise ValueError("Not enough history: need >=120 training days after a 60-day warm-up and >=20 validation days")
    scaler = FeatureScaler().fit(data.features[60:t_end])
    scaled = scaler.transform(data.features)
    ccfg = ConstraintConfig(**{k: v for k, v in cfg["constraints"].items() if k in ConstraintConfig.__dataclass_fields__})
    common = dict(panel=data.panel, feats_scaled=scaled, feats_raw=data.features, sentiment=data.sentiment[mode] if mode != "none" else np.zeros_like(data.sentiment["weighted"]),
                  confidence=np.full_like(data.confidence["weighted"], np.nan) if mode == "none" else data.confidence[mode], news_count=data.news_count,
                  rebalance_every=int(cfg["rebalance_every"]), initial_capital=float(cfg["initial_capital"]), cost_schedule=cfg["costs"]["schedule"],
                  slippage_bps=float(cfg["costs"]["slippage_bps"]), gamma_dd=float(cfg["gamma_dd"]), c_no_news=float(cfg["gate"].get("c_no_news", 0.75)),
                  constraints=ccfg, dqn_actions=str(cfg.get("dqn_actions", "paper")),
                  spread_bps=float(cfg["costs"].get("spread_bps", 0.0)), impact_eta=float(cfg["costs"].get("impact_eta", 0.0)))
    env = PortfolioEnv(EnvSpec(start=60, end=t_end, random_start=True, **common), discrete=algo == "dqn", seed=run.seed)
    run.hardware = hardware_info()
    run.started_at = utcnow()
    run.status = "running"
    db.commit()
    model, meta = train_agent(algo, env, timesteps=timesteps, seed=run.seed, hyperparams=cfg.get("hyperparams"),
                              progress=lambda f, m: progress(0.05 + 0.85 * f, m), should_cancel=should_cancel)
    progress(0.92, "evaluating on validation window")
    spec_eval = EnvSpec(start=v0, end=v1, random_start=False, **common)
    val_sharpe_gated = _eval_policy(model, algo, spec_eval, data, (v0, v1), cfg, True, common["confidence"])
    val_sharpe_raw = _eval_policy(model, algo, spec_eval, data, (v0, v1), cfg, False, common["confidence"])
    version = f"{algo}-{mode}-{utcnow().strftime('%Y%m%d%H%M%S')}-s{run.seed}"
    out = s.artifact_dir / "rl" / version
    out.mkdir(parents=True, exist_ok=True)
    model.save(str(out / "model.zip"))
    (out / "scaler.json").write_text(json.dumps(scaler.state()))
    (out / "config.json").write_text(json.dumps(_clean(cfg | {"tickers": [x.ticker for x in syms], "train_end": str(dates[t_end - 1])}), indent=2))
    sha = hashlib.sha256((out / "model.zip").read_bytes()).hexdigest()
    run.curves = _clean(meta["curves"])
    run.metrics = _clean({"validation_sharpe_with_gate": val_sharpe_gated, "validation_sharpe_without_gate": val_sharpe_raw,
                          "train_seconds": meta["train_seconds"], "episodes": meta["episodes"],
                          "train_window": [str(dates[60]), str(dates[t_end - 1])], "validation_window": [str(dates[v0]), str(dates[v1 - 1])],
                          "data_classification": "SYNTHETIC DEMO" if data.panel.is_demo else "real/user"})
    run.logs = [*run.logs, f"trained {timesteps} steps in {meta['train_seconds']}s", f"saved artifact {out.name}"]
    mv = ModelVersion(user_id=run.user_id, name=f"portfolio-{algo}", family=f"rl_{algo}", version=version, provenance="trained_by_project",
                      lifecycle="evaluated", artifact_path=str(out / "model.zip"), artifact_sha256=sha,
                      training_data=f"{'demo' if data.panel.is_demo else 'market'} universe {[x.ticker for x in syms]}",
                      training_data_is_synthetic=data.panel.is_demo, config=_clean(cfg | {"tickers": [x.ticker for x in syms]}),
                      metrics=run.metrics, training_run_id=run.id,
                      notes="Trained by FinSight AI. Validation metrics are in-sample to model selection; use walk-forward backtests for out-of-sample evaluation.")
    db.add(mv)
    db.flush()
    run.model_version_id = mv.id
    return mv
