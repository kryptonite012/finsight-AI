from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.api.deps import DB, CurrentUser, Page, owned, require_role
from app.core.config import get_settings
from app.core.errors import AppError, NotFound
from app.core.events import audit
from app.models import (
    Backtest,
    BacktestMetric,
    BacktestSeries,
    BacktestTrade,
    CleaningJob,
    Dataset,
    DatasetRegistryEntry,
    Experiment,
    Job,
    ModelVersion,
    Report,
    TrainingRun,
    User,
)
from app.schemas.common import JobRef
from app.security.safety import csv_safe, resolve_inside
from app.services.backtesting.engine import DEFAULT_CONFIG, merge_config
from app.services.backtesting.strategies import STRATEGY_CATALOG
from app.services.credibility.training import activate_credibility_model
from app.services.reinforcement_learning.agents import hardware_info, rl_available
from app.services.reinforcement_learning.env import DQN_ACTIONS
from app.services.reporting.reports import build_report, metrics_csv, render_pdf, research_targets
from app.workers.queue import enqueue

router = APIRouter(tags=["research"])

# Research paper Section 3.9.3 baselines 1-3 (4-6 are A0/A1/A2 below) and the ablation grid of Table 8
PAPER_BASELINES = ["buy_and_hold", "equal_weight", "min_variance"]
ABLATION_GRID = ["ppo_prices", "ppo_unfiltered", "ppo_generic", "ppo_text", "ppo_hard", "ppo_no_gate", "ppo_credibility", "dqn_credibility"]
ABLATION_NOTES = {
    "A7": "A6 with generic cleaning: run the same configuration on a dataset cleaned with the 'generic' rule preset "
          "(mean imputation + z-score clipping) in the Data Quality Center, then compare the two backtests.",
    "A2": "Needs a credibility model trained on LIAR or FakeNewsNet (registry key 'liar' / 'fakenewsnet'); otherwise reported as unavailable.",
}

PRESETS = {
    "quick_demo": {"label": "Quick demo (baselines only, ~10 s)", "config": {"strategies": ["buy_and_hold", "equal_weight", "price_only", "rule_based"],
                                                                              "max_folds": 3}},
    "rl_small": {"label": "RL small (PPO + DQN ablations, ~2-4 min on CPU)", "config": {
        "strategies": ["buy_and_hold", "equal_weight", "price_only", "rule_based", "ppo_unfiltered", "ppo_credibility", "ppo_no_gate", "dqn_credibility"],
        "timesteps": 6000, "seeds": [7], "max_folds": 2}},
    "rl_research": {"label": "RL research (3 seeds, 30k steps; long-running)", "config": {
        "strategies": ["buy_and_hold", "equal_weight", "price_only", "rule_based", "ppo_unfiltered", "ppo_credibility", "ppo_no_gate", "dqn_credibility"],
        "timesteps": 30000, "seeds": [7, 11, 23], "max_folds": 4}},
    "paper_baselines": {"label": "Paper baselines + gate event study (no RL, ~20 s)", "config": {
        "strategies": ["buy_and_hold", "equal_weight", "min_variance", "price_only", "rule_based", "rule_based_no_gate"], "max_folds": 3}},
    "ablation_grid_quick": {"label": "Ablation grid A0-A8, 1 seed (paper Table 8; ~10-15 min on CPU)", "config": {
        "strategies": [*PAPER_BASELINES, *ABLATION_GRID], "timesteps": 6000, "seeds": [7], "max_folds": 2}},
    "ablation_grid": {"label": "Ablation grid A0-A8, 5 seeds, median seed reported (long-running)", "config": {
        "strategies": [*PAPER_BASELINES, *ABLATION_GRID], "timesteps": 20000, "seeds": [7, 11, 23, 31, 47], "max_folds": 4}},
    "paper_protocol": {"label": "Full paper protocol: 4y/1y/1y folds x6, 5 seeds, Table 6 hyper-parameters (needs ~10 years of real data)",
                       "config": {
        "strategies": [*PAPER_BASELINES, *ABLATION_GRID], "train_days": 1008, "val_days": 252, "test_days": 252, "embargo_days": 5,
        "max_folds": 6, "seeds": [7, 11, 23, 31, 47], "timesteps": 100000, "no_trade_band": 0.02, "gamma_dd": 0.5,
        "gate": {"c_low": 0.4, "c_high": 0.8, "g_min": 0.3}, "aggregation": {"theta": 0.5},
        "costs": {"spread_bps": 10.0, "impact_eta": 0.1},
        "hyperparams": {"net_arch": [256, 256],  # paper Table 6
                        "ppo": {"learning_rate": 3e-4, "n_steps": 2048, "batch_size": 64, "clip_range": 0.2, "gamma": 0.99},
                        "dqn": {"learning_rate": 1e-4, "buffer_size": 100000, "batch_size": 64, "gamma": 0.99,
                                "target_update_interval": 1000}}}},
}


# ------------------------------------------------------------------------------- RL catalog
@router.get("/rl/algorithms")
def algorithms(_: CurrentUser) -> dict:
    ok, why = rl_available()
    return {
        "rl_available": ok, "rl_status": why, "hardware": hardware_info(),
        "strategies": [{"key": k, **v} for k, v in STRATEGY_CATALOG.items()],
        "action_spaces": {
            "ppo": "Continuous Box(-3, 3)^(N+1) -> softmax -> weights over N assets + cash, then constraints",
            "dqn": "Discrete templates (documented below) -> weights, then constraints",
        },
        "dqn_actions": [{"index": i, "name": n, "description": d} for i, (n, d) in enumerate(DQN_ACTIONS)],
        "ablation_grid": {STRATEGY_CATALOG[k]["ablation"]: {"strategy": k, "label": STRATEGY_CATALOG[k]["label"]} for k in ABLATION_GRID}
        | {"A7": {"strategy": "ppo_credibility", "label": "A7 · A6 with generic cleaning", "note": ABLATION_NOTES["A7"]}},
        "ablation_notes": ABLATION_NOTES,
        "state": "per asset: 8 scaled price/volume features + sentiment + credibility confidence + news intensity; plus weights, drawdown, last turnover",
        "reward": "rho_t = log(V_{t+h}/V_t) - gamma_dd * max(0, DD_{t+h} - DD_t); net of modelled costs; clipped to [-1, 1]",
        "gate": "g = clip((c_bar - c_low)/(c_high - c_low), g_min, 1); applied outside the policy at execution time",
    }


@router.get("/rl/configurations")
def configurations(_: CurrentUser) -> dict:
    return {"default": DEFAULT_CONFIG, "presets": PRESETS}


# ------------------------------------------------------------------------------- training
class TrainingIn(BaseModel):
    family: Literal["rl", "credibility"]
    algorithm: Literal["ppo", "dqn", "logreg"]
    seed: int = Field(42, ge=0, le=2**31 - 1)
    config: dict[str, Any] = Field(default_factory=dict)


def run_out(r: TrainingRun, job: Job | None = None) -> dict:
    return {"id": r.id, "family": r.family, "algorithm": r.algorithm, "status": r.status, "seed": r.seed, "config": r.config,
            "metrics": r.metrics, "curves": r.curves, "logs": r.logs[-50:], "hardware": r.hardware, "error": r.error,
            "started_at": r.started_at.isoformat() if r.started_at else None, "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            "created_at": r.created_at.isoformat(), "model_version_id": r.model_version_id, "job_id": r.job_id,
            "progress": job.progress if job else None, "stage": job.stage if job else None}


@router.post("/rl/training-jobs", response_model=JobRef, status_code=202)
def start_training(body: TrainingIn, db: DB, user: CurrentUser) -> JobRef:
    if body.family == "rl":
        if body.algorithm not in ("ppo", "dqn"):
            raise AppError("RL training supports ppo or dqn", status_code=422, code="validation_error")
        ok, why = rl_available()
        if not ok:
            raise AppError(why, status_code=503, code="rl_unavailable")
        steps = int(body.config.get("timesteps", 15000))
        if not 500 <= steps <= get_settings().max_training_timesteps:
            raise AppError(f"timesteps must be between 500 and {get_settings().max_training_timesteps}", status_code=422, code="validation_error")
    else:
        if body.algorithm != "logreg":
            raise AppError("Credibility training supports algorithm=logreg", status_code=422, code="validation_error")
        did = body.config.get("dataset_id")
        d = db.get(Dataset, int(did)) if did else None
        if d is None or (d.user_id is not None and d.user_id != user.id):
            raise AppError("config.dataset_id must reference a labelled dataset you can access", status_code=422, code="validation_error")
    active = db.scalar(select(func.count(Job.id)).where(Job.user_id == user.id, Job.job_type == "training", Job.status.in_(["queued", "running"])))
    if (active or 0) >= 2:
        raise AppError("At most 2 concurrent training jobs per user (resource limit)", status_code=429, code="resource_limit")
    run = TrainingRun(user_id=user.id, family=body.family, algorithm=body.algorithm, seed=body.seed, config=body.config, status="queued",
                      logs=["queued"])
    db.add(run)
    db.flush()
    job = enqueue(db, "training", {"training_run_id": run.id}, user_id=user.id, title=f"Train {body.algorithm.upper()} ({body.family})",
                  resource_ref=f"training:{run.id}")
    run.job_id = job.id
    audit(db, "training.start", user_id=user.id, resource_type="training_run", resource_id=run.id, details={"algorithm": body.algorithm})
    db.commit()
    return JobRef(job_id=job.id, status=job.status, resource_id=run.id)


@router.get("/rl/training-jobs")
def list_training(db: DB, user: CurrentUser, page: Page = Depends()) -> dict:
    stmt = select(TrainingRun).where(TrainingRun.user_id == user.id).order_by(TrainingRun.id.desc())
    res = page.apply(db, stmt, lambda r: r)
    res["items"] = [run_out(r, db.get(Job, r.job_id) if r.job_id else None) | {"curves": None} for r in res["items"]]
    return res


@router.get("/rl/training-jobs/{rid}")
def get_training(rid: int, db: DB, user: CurrentUser) -> dict:
    r = owned(db.get(TrainingRun, rid), user, "training run")
    return run_out(r, db.get(Job, r.job_id) if r.job_id else None)


def model_out(m: ModelVersion) -> dict:
    return {"id": m.id, "name": m.name, "family": m.family, "version": m.version, "provenance": m.provenance, "lifecycle": m.lifecycle,
            "is_active": m.is_active, "artifact_sha256": m.artifact_sha256, "training_data": m.training_data,
            "synthetic_training_data": m.training_data_is_synthetic, "metrics": m.metrics, "notes": m.notes, "config": m.config,
            "training_run_id": m.training_run_id, "created_at": m.created_at.isoformat(), "owned": m.user_id is not None}


@router.get("/rl/models")
def models(db: DB, user: CurrentUser, family: str | None = Query(None, max_length=30)) -> list[dict]:
    q = select(ModelVersion).where(or_(ModelVersion.user_id == user.id, ModelVersion.user_id.is_(None)))
    if family:
        q = q.where(ModelVersion.family == family)
    return [model_out(m) for m in db.scalars(q.order_by(ModelVersion.created_at.desc()))]


class LifecycleIn(BaseModel):
    action: Literal["approve", "retire", "activate", "deactivate"]


@router.post("/rl/models/{mid}/lifecycle")
def lifecycle(mid: int, body: LifecycleIn, db: DB, user: CurrentUser) -> dict:
    m = db.get(ModelVersion, mid)
    if m is None or (m.user_id is not None and m.user_id != user.id):
        raise NotFound("model not found")
    if m.user_id is None and user.role != "admin":
        raise AppError("Only admins can change shared models", status_code=403, code="forbidden")
    if body.action == "approve":
        if m.lifecycle not in ("evaluated", "approved"):
            raise AppError("Only evaluated models can be approved", status_code=409, code="invalid_state")
        m.lifecycle = "approved"
    elif body.action == "retire":
        m.lifecycle = "retired"
        m.is_active = False
    elif body.action == "activate":
        if m.family != "credibility":
            raise AppError("Only credibility models are activated globally; RL models are chosen per decision", status_code=409, code="invalid_state")
        if user.role not in ("admin", "analyst"):
            raise AppError("Activating the shared credibility model requires analyst or admin role", status_code=403, code="forbidden")
        if m.lifecycle not in ("evaluated", "approved"):
            raise AppError("Model must be evaluated first", status_code=409, code="invalid_state")
        activate_credibility_model(db, m)
        enqueue(db, "reprocess_news", {}, user_id=user.id, title="Re-assess news with newly activated credibility model")
    elif body.action == "deactivate":
        m.is_active = False
        from app.services.credibility.pipeline import clear_model_cache

        clear_model_cache()
        if m.family == "credibility":
            enqueue(db, "reprocess_news", {}, user_id=user.id, title="Re-assess news after rollback to baseline")
    audit(db, f"model.{body.action}", user_id=user.id, resource_type="model", resource_id=mid, details={"version": m.version})
    db.commit()
    return model_out(m)


# ------------------------------------------------------------------------------- backtests
class BacktestIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    experiment_id: int | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    seed: int = Field(7, ge=0, le=2**31 - 1)


def bt_out(b: Backtest, job: Job | None = None, full: bool = False) -> dict:
    out = {"id": b.id, "name": b.name, "status": b.status, "data_mode": b.data_mode, "seed": b.seed, "experiment_id": b.experiment_id,
           "created_at": b.created_at.isoformat(), "started_at": b.started_at.isoformat() if b.started_at else None,
           "finished_at": b.finished_at.isoformat() if b.finished_at else None, "error": b.error, "job_id": b.job_id,
           "progress": job.progress if job else None, "stage": job.stage if job else None, "code_version": b.code_version,
           "strategies": b.config.get("strategies"), "headline": {k: {"sharpe": v.get("sharpe"), "cumulative_return": v.get("cumulative_return")}
                                                                  for k, v in (b.summary.get("metrics") or {}).items()}}
    if full:
        out |= {"config": b.config, "summary": b.summary, "statistics": b.statistics, "folds": b.folds, "warnings": b.warnings, "logs": b.logs[-20:]}
    return out


@router.post("/backtests", response_model=JobRef, status_code=202)
def create_backtest(body: BacktestIn, db: DB, user: CurrentUser) -> JobRef:
    cfg = merge_config(body.config)
    unknown = [s for s in cfg["strategies"] if s not in STRATEGY_CATALOG]
    if unknown or not cfg["strategies"]:
        raise AppError(f"Unknown or empty strategies: {unknown}", status_code=422, code="validation_error")
    for k, lo, hi in (("train_days", 60, 2000), ("val_days", 20, 500), ("test_days", 20, 1000), ("embargo_days", 0, 60),
                      ("rebalance_every", 1, 60), ("max_folds", 1, 12), ("timesteps", 500, get_settings().max_training_timesteps)):
        if not lo <= int(cfg[k]) <= hi:
            raise AppError(f"{k} must be between {lo} and {hi}", status_code=422, code="validation_error")
    for name, val, lo, hi in (("no_trade_band", cfg.get("no_trade_band", 0.0), 0.0, 0.5),
                              ("costs.spread_bps", cfg["costs"].get("spread_bps", 0.0), 0.0, 200.0),
                              ("costs.impact_eta", cfg["costs"].get("impact_eta", 0.0), 0.0, 2.0),
                              ("aggregation.theta", cfg["aggregation"].get("theta", 0.5), 0.0, 1.0)):
        if not lo <= float(val) <= hi:
            raise AppError(f"{name} must be between {lo} and {hi}", status_code=422, code="validation_error")
    if cfg.get("seed_selection", "median") not in ("median", "best") or cfg.get("dqn_actions", "paper") not in ("paper", "templates"):
        raise AppError("seed_selection must be median|best and dqn_actions paper|templates", status_code=422, code="validation_error")
    if not cfg["seeds"] or len(cfg["seeds"]) > 5:
        raise AppError("Provide 1 to 5 seeds", status_code=422, code="validation_error")
    g = cfg["gate"]
    if not (0 <= g["c_low"] < g["c_high"] <= 1 and 0 <= g["g_min"] <= 1):
        raise AppError("Gate thresholds must satisfy 0 <= c_low < c_high <= 1 and 0 <= g_min <= 1", status_code=422, code="validation_error")
    if body.experiment_id:
        owned(db.get(Experiment, body.experiment_id), user, "experiment")
    bt = Backtest(user_id=user.id, name=body.name, config=cfg, seed=body.seed, experiment_id=body.experiment_id, status="queued",
                  data_mode=(cfg.get("universe") or {}).get("mode", "demo"))
    db.add(bt)
    db.flush()
    job = enqueue(db, "backtest", {"backtest_id": bt.id}, user_id=user.id, title=f"Backtest: {body.name}", resource_ref=f"backtest:{bt.id}")
    bt.job_id = job.id
    audit(db, "backtest.start", user_id=user.id, resource_type="backtest", resource_id=bt.id, details={"strategies": cfg["strategies"]})
    db.commit()
    return JobRef(job_id=job.id, status=job.status, resource_id=bt.id)


@router.get("/backtests")
def list_backtests(db: DB, user: CurrentUser, page: Page = Depends(), experiment_id: int | None = None) -> dict:
    stmt = select(Backtest).where(Backtest.user_id == user.id)
    if experiment_id:
        stmt = stmt.where(Backtest.experiment_id == experiment_id)
    res = page.apply(db, stmt.order_by(Backtest.id.desc()), lambda r: r)
    res["items"] = [bt_out(b, db.get(Job, b.job_id) if b.job_id else None) for b in res["items"]]
    return res


@router.get("/backtests/{bid}")
def get_backtest(bid: int, db: DB, user: CurrentUser) -> dict:
    b = owned(db.get(Backtest, bid), user, "backtest")
    return bt_out(b, db.get(Job, b.job_id) if b.job_id else None, full=True)


@router.delete("/backtests/{bid}", status_code=204)
def delete_backtest(bid: int, db: DB, user: CurrentUser) -> None:
    b = owned(db.get(Backtest, bid), user, "backtest")
    if b.status in ("queued", "running"):
        raise AppError("Cancel the backtest before deleting it", status_code=409, code="running")
    db.delete(b)
    audit(db, "backtest.delete", user_id=user.id, resource_type="backtest", resource_id=bid)
    db.commit()


@router.get("/backtests/{bid}/metrics")
def bt_metrics(bid: int, db: DB, user: CurrentUser) -> dict:
    b = owned(db.get(Backtest, bid), user, "backtest")
    rows = db.scalars(select(BacktestMetric).where(BacktestMetric.backtest_id == bid)).all()
    table: dict[str, dict[str, Any]] = defaultdict(dict)
    for r in rows:
        table[r.strategy][r.metric] = {"value": r.value, "ci_low": r.ci_low, "ci_high": r.ci_high}
    return {"labels": b.summary.get("labels", {}), "metrics": table, "benchmark": b.summary.get("benchmark"),
            "risk_free_rate": b.summary.get("risk_free_rate"), "data_classification": b.summary.get("data_classification")}


@router.get("/backtests/{bid}/series")
def bt_series(bid: int, db: DB, user: CurrentUser, strategies: str | None = Query(None, max_length=500), max_points: int = Query(600, ge=50, le=5000)) -> dict:
    owned(db.get(Backtest, bid), user, "backtest")
    q = select(BacktestSeries).where(BacktestSeries.backtest_id == bid)
    if strategies:
        q = q.where(BacktestSeries.strategy.in_([*strategies.split(","), "__benchmark__"]))
    rows = db.scalars(q.order_by(BacktestSeries.strategy, BacktestSeries.trade_date)).all()
    by: dict[str, list[BacktestSeries]] = defaultdict(list)
    for r in rows:
        by[r.strategy].append(r)
    out: dict[str, Any] = {"series": {}, "monthly_returns": {}, "allocations": {}}
    for k, lst in by.items():
        step = max(1, len(lst) // max_points)
        pts = lst[::step] + ([lst[-1]] if (len(lst) - 1) % step else [])
        out["series"][k] = [{"date": r.trade_date.isoformat(), "value": round(r.value, 2), "drawdown": round(r.drawdown, 5),
                             "exposure": round(r.exposure, 4), "cash": round(r.cash_weight, 4), "turnover": round(r.turnover, 5),
                             "costs": round(r.costs, 2), "gate": r.gate} for r in pts]
        months: dict[str, list[float]] = {}
        for r in lst:
            key = r.trade_date.strftime("%Y-%m")
            months.setdefault(key, []).append(r.value)
        mr = {}
        prev_end = None
        for m in sorted(months):
            vals = months[m]
            start = prev_end if prev_end is not None else vals[0]
            mr[m] = round(vals[-1] / start - 1, 5) if start else None
            prev_end = vals[-1]
        out["monthly_returns"][k] = mr
        if k != "__benchmark__":
            out["allocations"][k] = [{"date": r.trade_date.isoformat(), **{t: w for t, w in (r.weights or {}).items()}, "CASH": round(r.cash_weight, 4)}
                                     for r in lst[:: max(1, len(lst) // 120)]]
    return out


@router.get("/backtests/{bid}/trades")
def bt_trades(bid: int, db: DB, user: CurrentUser, page: Page = Depends(), strategy: str | None = Query(None, max_length=60),
              ticker: str | None = Query(None, max_length=40)) -> dict:
    owned(db.get(Backtest, bid), user, "backtest")
    q = select(BacktestTrade).where(BacktestTrade.backtest_id == bid)
    if strategy:
        q = q.where(BacktestTrade.strategy == strategy)
    if ticker:
        q = q.where(BacktestTrade.ticker == ticker)
    return page.apply(db, q.order_by(BacktestTrade.execution_date, BacktestTrade.id), lambda t: {
        "id": t.id, "strategy": t.strategy, "decision_date": t.decision_date.isoformat(), "execution_date": t.execution_date.isoformat(),
        "ticker": t.ticker, "side": t.side, "quantity": t.quantity, "price": t.price, "gross_value": t.gross_value, "charges": t.charges,
        "total_charges": t.total_charges})


@router.get("/backtests/{bid}/export")
def bt_export(bid: int, db: DB, user: CurrentUser, fmt: Literal["json", "csv", "trades_csv"] = Query("json", alias="format")) -> Response:
    b = owned(db.get(Backtest, bid), user, "backtest")
    if b.status != "succeeded":
        raise AppError("Export is available after the backtest succeeds", status_code=409, code="not_ready")
    audit(db, "backtest.export", user_id=user.id, resource_type="backtest", resource_id=bid, details={"format": fmt})
    db.commit()
    if fmt == "json":
        payload = bt_out(b, full=True) | {"series": bt_series(bid, db, user, None, 5000)["series"]}
        return Response(json.dumps(payload, default=str, indent=1), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="backtest_{bid}.json"'})
    buf = io.StringIO()
    w = csv.writer(buf)
    if fmt == "csv":
        w.writerow(["strategy", "date", "value", "daily_return", "drawdown", "exposure", "cash_weight", "turnover", "costs", "gate"])
        for r in db.scalars(select(BacktestSeries).where(BacktestSeries.backtest_id == bid).order_by(BacktestSeries.strategy, BacktestSeries.trade_date)):
            w.writerow([r.strategy, r.trade_date, r.value, r.daily_return, r.drawdown, r.exposure, r.cash_weight, r.turnover, r.costs, r.gate])
    else:
        w.writerow(["strategy", "decision_date", "execution_date", "ticker", "side", "quantity", "price", "gross_value", "total_charges", "charges_json"])
        for t in db.scalars(select(BacktestTrade).where(BacktestTrade.backtest_id == bid).order_by(BacktestTrade.id)):
            w.writerow([t.strategy, t.decision_date, t.execution_date, csv_safe(t.ticker), t.side, t.quantity, t.price, t.gross_value,
                        t.total_charges, json.dumps(t.charges)])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="backtest_{bid}_{fmt}.csv"'})


# ------------------------------------------------------------------------------- experiments
class ExperimentIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)
    hypothesis: str = Field(default="", max_length=5000)
    tags: list[str] = Field(default_factory=list, max_length=20)
    notes: str = Field(default="", max_length=10000)
    status: Literal["active", "archived"] = "active"


def exp_out(db: DB, e: Experiment) -> dict:
    bts = db.scalars(select(Backtest).where(Backtest.experiment_id == e.id).order_by(Backtest.id.desc())).all()
    return {"id": e.id, "name": e.name, "description": e.description, "hypothesis": e.hypothesis, "tags": e.tags, "notes": e.notes,
            "status": e.status, "trial_count": e.trial_count, "created_at": e.created_at.isoformat(), "updated_at": e.updated_at.isoformat(),
            "backtests": [bt_out(b) for b in bts]}


@router.get("/experiments")
def list_experiments(db: DB, user: CurrentUser) -> list[dict]:
    return [exp_out(db, e) for e in db.scalars(select(Experiment).where(Experiment.user_id == user.id).order_by(Experiment.id.desc()))]


@router.post("/experiments", status_code=201)
def create_experiment(body: ExperimentIn, db: DB, user: CurrentUser) -> dict:
    e = Experiment(user_id=user.id, **body.model_dump())
    db.add(e)
    db.flush()
    audit(db, "experiment.create", user_id=user.id, resource_type="experiment", resource_id=e.id)
    db.commit()
    return exp_out(db, e)


@router.get("/experiments/{eid}")
def get_experiment(eid: int, db: DB, user: CurrentUser) -> dict:
    return exp_out(db, owned(db.get(Experiment, eid), user, "experiment"))


@router.put("/experiments/{eid}")
def update_experiment(eid: int, body: ExperimentIn, db: DB, user: CurrentUser) -> dict:
    e = owned(db.get(Experiment, eid), user, "experiment")
    for k, v in body.model_dump().items():
        setattr(e, k, v)
    db.commit()
    return exp_out(db, e)


@router.delete("/experiments/{eid}", status_code=204)
def delete_experiment(eid: int, db: DB, user: CurrentUser) -> None:
    e = owned(db.get(Experiment, eid), user, "experiment")
    db.delete(e)
    db.commit()


# ------------------------------------------------------------------------------- reports
class ReportIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    backtest_id: int | None = None
    cleaning_job_id: int | None = None


def rep_out(r: Report, full: bool = False) -> dict:
    out = {"id": r.id, "title": r.title, "kind": r.kind, "status": r.status, "data_classification": r.data_classification,
           "source_ids": r.source_ids, "created_at": r.created_at.isoformat(), "has_pdf": bool(r.pdf_path)}
    if full:
        out["content"] = r.content
    return out


@router.post("/reports", status_code=201)
def create_report(body: ReportIn, db: DB, user: CurrentUser) -> dict:
    if body.backtest_id:
        b = owned(db.get(Backtest, body.backtest_id), user, "backtest")
        if b.status != "succeeded":
            raise AppError("Backtest has not succeeded", status_code=409, code="not_ready")
    if body.cleaning_job_id:
        c = db.get(CleaningJob, body.cleaning_job_id)
        if c is None or c.user_id != user.id:
            raise NotFound("cleaning job not found")
    content = build_report(db, user.id, body.title, body.backtest_id, body.cleaning_job_id)
    r = Report(user_id=user.id, title=body.title, kind="research", status="ready", content=json.loads(json.dumps(content, default=str)),
               source_ids={"backtest_id": body.backtest_id, "cleaning_job_id": body.cleaning_job_id},
               data_classification=content["data_classification"])
    db.add(r)
    db.flush()
    try:
        r.pdf_path = str(render_pdf(r, get_settings().outputs_dir / "reports" / f"report_{r.id}.pdf"))
    except Exception as e:  # PDF is optional; JSON/CSV remain available
        r.content = {**r.content, "pdf_error": f"{type(e).__name__}: {e}"}
    audit(db, "report.create", user_id=user.id, resource_type="report", resource_id=r.id)
    db.commit()
    return rep_out(r, full=True)


@router.get("/reports")
def list_reports(db: DB, user: CurrentUser, page: Page = Depends()) -> dict:
    return page.apply(db, select(Report).where(Report.user_id == user.id).order_by(Report.id.desc()), rep_out)


@router.get("/reports/{rid}")
def get_report(rid: int, db: DB, user: CurrentUser) -> dict:
    return rep_out(owned(db.get(Report, rid), user, "report"), full=True)


@router.get("/reports/{rid}/download")
def download_report(rid: int, db: DB, user: CurrentUser, fmt: Literal["pdf", "json", "csv"] = Query("pdf", alias="format")) -> Response:
    r = owned(db.get(Report, rid), user, "report")
    audit(db, "report.download", user_id=user.id, resource_type="report", resource_id=rid, details={"format": fmt})
    db.commit()
    if fmt == "json":
        return Response(json.dumps(r.content, indent=1, default=str), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="finsight_report_{rid}.json"'})
    if fmt == "csv":
        return Response(metrics_csv(r), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="finsight_report_{rid}.csv"'})
    if not r.pdf_path:
        raise AppError("PDF not available for this report", status_code=404, code="not_found")
    p = resolve_inside(get_settings().outputs_dir, Path(r.pdf_path))
    return FileResponse(p, media_type="application/pdf", filename=f"finsight_report_{rid}.pdf")


@router.delete("/reports/{rid}", status_code=204)
def delete_report(rid: int, db: DB, user: CurrentUser) -> None:
    r = owned(db.get(Report, rid), user, "report")
    if r.pdf_path:
        Path(r.pdf_path).unlink(missing_ok=True)
    db.delete(r)
    db.commit()


# ------------------------------------------------------------------------------- dataset registry & targets
@router.get("/research/datasets")
def registry(db: DB, _: CurrentUser) -> list[dict]:
    return [{"key": e.key, "name": e.name, "task": e.task, "source_url": e.source_url, "license_terms": e.license_terms, "scope_note": e.scope_note,
             "status": e.status, "time_coverage": e.time_coverage, "schema": e.schema_info, "labeling_method": e.labeling_method,
             "is_synthetic": e.is_synthetic, "research_target": e.research_target, "evaluation": e.evaluation}
            for e in db.scalars(select(DatasetRegistryEntry).order_by(DatasetRegistryEntry.is_synthetic, DatasetRegistryEntry.name))]


class RegistryPatch(BaseModel):
    status: Literal["not_downloaded", "downloaded", "uploaded", "evaluated", "unavailable"] | None = None
    evaluation: dict[str, Any] | None = None
    time_coverage: str | None = Field(None, max_length=100)


@router.patch("/research/datasets/{key}")
def patch_registry(key: str, body: RegistryPatch, db: DB, user: User = Depends(require_role("admin"))) -> dict:
    e = db.scalar(select(DatasetRegistryEntry).where(DatasetRegistryEntry.key == key))
    if e is None:
        raise NotFound("registry entry not found")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(e, k, v)
    audit(db, "registry.update", user_id=user.id, resource_type="dataset_registry", resource_id=key)
    db.commit()
    return {"key": e.key, "status": e.status}


@router.get("/research/paper-analysis")
def paper_analysis(_: CurrentUser, paths: int = Query(300, ge=20, le=1000)) -> dict:
    """Section 4 of the research paper reproduced live: cost table, cost drag, Proposition 1, gating simulation."""
    from dataclasses import asdict

    from app.services.research.paper_analysis import run_all

    return asdict(run_all(paths=paths)) | {"label": "Stylised simulation (paper Section 4.2), not a market result"}


@router.get("/research/targets")
def targets(db: DB, _: CurrentUser) -> list[dict]:
    return research_targets(db)


# ------------------------------------------------------------------------------- jobs
def job_out(j: Job) -> dict:
    return {"id": j.id, "type": j.job_type, "title": j.title, "status": j.status, "progress": j.progress, "stage": j.stage, "error": j.error,
            "result": j.result, "resource_ref": j.resource_ref, "cancel_requested": j.cancel_requested, "created_at": j.created_at.isoformat(),
            "started_at": j.started_at.isoformat() if j.started_at else None, "finished_at": j.finished_at.isoformat() if j.finished_at else None}


@router.get("/jobs")
def list_jobs(db: DB, user: CurrentUser, page: Page = Depends(), active: bool = False) -> dict:
    q = select(Job).where(Job.user_id == user.id)
    if active:
        q = q.where(Job.status.in_(["queued", "running"]))
    return page.apply(db, q.order_by(Job.id.desc()), job_out)


@router.get("/jobs/{jid}")
def get_job(jid: int, db: DB, user: CurrentUser) -> dict:
    return job_out(owned(db.get(Job, jid), user, "job"))


@router.post("/jobs/{jid}/cancel")
def cancel_job(jid: int, db: DB, user: CurrentUser) -> dict:
    j = owned(db.get(Job, jid), user, "job")
    if j.status == "queued":
        from app.db.base import utcnow

        j.status = "cancelled"
        j.finished_at = utcnow()
        j.error = "Cancelled before start"
        if j.resource_ref.startswith("backtest:"):
            b = db.get(Backtest, int(j.resource_ref.split(":")[1]))
            if b:
                b.status = "cancelled"
        if j.resource_ref.startswith("training:"):
            r = db.get(TrainingRun, int(j.resource_ref.split(":")[1]))
            if r:
                r.status = "cancelled"
    elif j.status == "running":
        if j.job_type not in ("backtest", "training", "reprocess_news"):
            raise AppError(f"{j.job_type} jobs cannot be cancelled safely once running", status_code=409, code="not_cancellable")
        j.cancel_requested = True
    else:
        raise AppError("Job already finished", status_code=409, code="finished")
    audit(db, "job.cancel", user_id=user.id, resource_type="job", resource_id=jid)
    db.commit()
    return job_out(j)
