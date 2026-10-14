"""Backtest job execution and persistence."""

from __future__ import annotations

import subprocess
from datetime import date, datetime
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import BACKEND_ROOT, get_settings
from app.core.timeutil import decision_cutoff
from app.db.base import utcnow
from app.models import (
    Backtest,
    BacktestMetric,
    BacktestSeries,
    BacktestTrade,
    Experiment,
    PortfolioDecision,
    Symbol,
)
from app.services.backtesting.data import explain_sentiment, load_research_data
from app.services.backtesting.engine import merge_config, run_walk_forward
from app.services.sentiment.aggregation import AggregationParams

RECORD_DECISIONS_FOR = {"rule_based", "ppo_credibility", "dqn_credibility", "ppo_no_gate", "ppo_unfiltered"}
METRIC_KEYS = ["cumulative_return", "annualized_return", "annualized_volatility", "sharpe", "sortino", "max_drawdown", "calmar",
               "win_rate", "total_turnover", "annualized_turnover", "n_trades", "total_costs", "costs_pct_of_avg_value",
               "excess_return", "tracking_error", "information_ratio", "avg_exposure", "avg_cash_weight", "max_drawdown_duration_days",
               "final_value"]


def code_version() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=BACKEND_ROOT, capture_output=True, text=True, timeout=3)  # noqa: S603,S607
        sha = out.stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=BACKEND_ROOT, capture_output=True, text=True, timeout=3).stdout.strip()  # noqa: S603,S607
        return f"{sha}{'-dirty' if dirty else ''}" if sha else get_settings().app_version
    except (OSError, subprocess.SubprocessError):
        return get_settings().app_version


def resolve_universe(db: Session, user_id: int, universe: dict[str, Any]) -> tuple[list[Symbol], Symbol | None, str]:
    mode = universe.get("mode", "demo")
    tickers = universe.get("tickers") or []
    if mode == "demo":
        q = select(Symbol).where(Symbol.is_demo.is_(True), Symbol.asset_type == "equity")
        syms = list(db.scalars(q.order_by(Symbol.ticker)))
        if tickers:
            syms = [s for s in syms if s.ticker in tickers]
        bench = db.scalar(select(Symbol).where(Symbol.is_demo.is_(True), Symbol.asset_type == "index"))
    elif mode == "real":
        syms = list(db.scalars(select(Symbol).where(Symbol.exchange == "NSE", Symbol.asset_type == "equity", Symbol.ticker.in_(tickers))))
        bench = db.scalar(select(Symbol).where(Symbol.exchange == "NSE", Symbol.asset_type == "index"))
    elif mode == "user":
        q = select(Symbol).where(Symbol.exchange == f"USER-{user_id}")
        if tickers:
            q = q.where(Symbol.ticker.in_(tickers))
        syms = list(db.scalars(q))
        bench = None
    else:
        raise ValueError("universe.mode must be demo, real or user")
    if len(syms) < 2:
        raise ValueError(f"Universe needs at least 2 symbols with data (found {len(syms)} for mode '{mode}')")
    if len(syms) > 30:
        raise ValueError("Universe limited to 30 symbols for tractable RL action spaces")
    return syms, bench, mode


def run_backtest(db: Session, bt: Backtest, progress: Any = None, should_cancel: Any = None) -> None:
    cfg = merge_config(bt.config)
    syms, bench, mode = resolve_universe(db, bt.user_id, cfg.get("universe", {"mode": "demo"}))
    start = date.fromisoformat(cfg.get("start_date") or "2000-01-01")
    end = date.fromisoformat(cfg.get("end_date") or date.today().isoformat())
    agg = AggregationParams(**{k: v for k, v in cfg["aggregation"].items() if k in AggregationParams.__dataclass_fields__})
    if progress:
        progress(0.02, "loading point-in-time data")
    data = load_research_data(db, syms, bench, start, end, agg)
    prior = 0
    exp = db.get(Experiment, bt.experiment_id) if bt.experiment_id else None
    if exp:
        prior = exp.trial_count
    res = run_walk_forward(data, cfg, progress=progress, should_cancel=should_cancel, prior_trials=prior)
    bt.data_mode = "demo" if data.panel.is_demo else mode
    bt.code_version = code_version()
    bt.folds = res["folds"]
    bt.warnings = res["warnings"]
    bt.statistics = _clean(res["statistics"])
    bench_vals = res["benchmark"]["values"]
    bt.summary = _clean({
        "labels": res["labels"], "metrics": res["metrics"], "benchmark": {"name": res["benchmark"]["name"], "metrics": res["benchmark"]["metrics"]},
        "test_period": res["test_period"], "unavailable": res["unavailable"], "universe": [s.ticker for s in syms],
        "data_classification": "SYNTHETIC DEMO" if data.panel.is_demo else ("USER UPLOAD" if mode == "user" else "REAL (provider data)"),
        "cost_schedule": cfg["costs"]["schedule"], "risk_free_rate": cfg["risk_free_rate"], "config": cfg,
    })
    if exp:
        exp.trial_count = res["statistics"]["n_trials"]
    for key, m in res["metrics"].items():
        ci = m.get("ci", {})
        for mk in METRIC_KEYS:
            v = m.get(mk)
            lo, hi = (ci.get(mk) or (None, None)) if mk in ci else (None, None)
            db.add(BacktestMetric(backtest_id=bt.id, strategy=key, metric=mk, value=_f(v), ci_low=_f(lo), ci_high=_f(hi)))
    for key, rr in res["runs"].items():
        for i, d in enumerate(rr.dates):
            db.add(BacktestSeries(backtest_id=bt.id, strategy=key, trade_date=d, value=float(rr.values[i]), daily_return=float(rr.daily_return[i]),
                                  drawdown=float(rr.drawdown[i]), exposure=float(rr.exposure[i]), cash_weight=float(rr.cash_weight[i]),
                                  turnover=float(rr.turnover[i]), costs=float(rr.costs[i]),
                                  gate=None if np.isnan(rr.gate[i]) else float(rr.gate[i]), weights=rr.weights[i]))
        for tr in rr.trades:
            db.add(BacktestTrade(backtest_id=bt.id, strategy=key, decision_date=tr.decision_date, execution_date=tr.execution_date,
                                 ticker=tr.ticker, side=tr.side, quantity=tr.quantity, price=tr.price, gross_value=tr.gross_value,
                                 charges=tr.charges, total_charges=tr.total_charges))
    for i, d in enumerate(res["runs"][next(iter(res["runs"]))].dates):
        db.add(BacktestSeries(backtest_id=bt.id, strategy="__benchmark__", trade_date=d, value=float(bench_vals[i]), daily_return=0.0,
                              drawdown=0.0, exposure=1.0, cash_weight=0.0, turnover=0.0, costs=0.0, gate=None, weights={}))
    if progress:
        progress(0.99, "persisting decisions")
    if cfg.get("record_decisions", True):
        sym_by_ticker = {s.ticker: s for s in syms}
        for key, rr in res["runs"].items():
            if key not in RECORD_DECISIONS_FOR:
                continue
            for n, dec in enumerate(rr.decisions):
                _persist_decision(db, bt, key, dec, n, sym_by_ticker, data, agg)
    db.flush()


def _persist_decision(db: Session, bt: Backtest, key: str, dec: dict[str, Any], n: int, sym_by_ticker: dict[str, Symbol], data: Any,
                      agg: AggregationParams) -> None:
    d: date = dec["date"]
    held = [k for k, v in sorted(dec["executed"].items(), key=lambda kv: -kv[1]) if k != "CASH"]
    sent_expl = {}
    evidence_ids: list[int] = []
    cut = decision_cutoff(d)
    for tk in held[:3]:
        sym = sym_by_ticker.get(tk)
        if sym is None:
            continue
        ex = explain_sentiment(db, sym, d, agg, "unfiltered" if "unfiltered" in key else "weighted")
        sent_expl[tk] = ex
        evidence_ids += [c["article_id"] for c in ex["contributions"][:4]]
    prev_assets = sum(v for k, v in dec["previous"].items() if k != "CASH")
    new_assets = sum(v for k, v in dec["executed"].items() if k != "CASH")
    parts = [f"Proposed equity exposure {sum(v for k, v in dec['proposed'].items() if k != 'CASH'):.0%}."]
    if dec.get("gate"):
        g = dec["gate"]
        parts.append(f"Credibility gate: c̄={g['c_bar']:.2f} → multiplier g={g['multiplier']:.2f}, moving {g['shifted_to_cash']:.1%} to cash.")
    if dec["constraints"]:
        parts.append("Constraints applied: " + ", ".join(sorted({c["constraint"] for c in dec["constraints"]})) + ".")
    parts.append(f"Equity exposure {prev_assets:.0%} → {new_assets:.0%}; one-way turnover {dec['turnover']:.1%}; modelled costs ₹{dec['costs']:,.0f}.")
    if dec.get("skipped"):
        parts.append(f"{len(dec['skipped'])} order(s) skipped (no valid execution price).")
    db.add(PortfolioDecision(
        user_id=bt.user_id, backtest_id=bt.id, strategy=key, model_name=dec["model_name"], model_version=dec["model_version"],
        decision_at=cut, data_cutoff=cut, execution_date=dec["execution_date"], previous_weights=dec["previous"],
        proposed_weights=dec["proposed"], gated_weights=dec["gated"], executed_weights=dec["executed"], gate=dec.get("gate") or {},
        constraints_applied=_clean(dec["constraints"]), features={tk: dec["features"].get(tk) for tk in dict.fromkeys(held[:5] + list(dec["proposed"])[:5]) if tk in dec["features"]},
        sentiment={"per_asset": dec["asset_sentiment"], "confidence": dec["asset_confidence"], "explanations": sent_expl},
        evidence_article_ids=evidence_ids[:12], estimated_costs=float(dec["costs"]), turnover=float(dec["turnover"]),
        explanation=_clean(dec["explanation"]), rationale=" ".join(parts), is_demo=bt.data_mode == "demo", step_index=n,
    ))


def _f(v: Any) -> float | None:
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if np.isfinite(x) else None


def _clean(o: Any) -> Any:
    """Make results JSON-safe: numpy scalars, NaN/inf -> None, dates -> ISO strings."""
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, list | tuple):
        return [_clean(v) for v in o]
    if isinstance(o, np.ndarray):
        return [_clean(v) for v in o.tolist()]
    if isinstance(o, np.generic):
        o = o.item()
    if isinstance(o, float):
        return o if np.isfinite(o) else None
    if isinstance(o, date | datetime):
        return o.isoformat()
    return o


def mark_started(bt: Backtest) -> None:
    bt.status = "running"
    bt.started_at = utcnow()
