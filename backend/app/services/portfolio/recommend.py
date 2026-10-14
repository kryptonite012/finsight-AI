"""Simulated research recommendations for a paper portfolio (AI Decisions page).

A recommendation is a *proposal* recorded as a PortfolioDecision. It is applied to the paper portfolio only when
the user explicitly confirms, and then only as simulated orders.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.timeutil import decision_cutoff
from app.db.base import utcnow
from app.models import MarketPrice, ModelVersion, Portfolio, PortfolioDecision, Symbol
from app.services.backtesting.data import FeatureScaler, explain_sentiment, load_research_data
from app.services.backtesting.service import _clean
from app.services.backtesting.strategies import RuleBased
from app.services.portfolio.constraints import ConstraintConfig, apply_constraints
from app.services.portfolio.gate import CASH, GateConfig, apply_gate, portfolio_credibility
from app.services.portfolio.paper import valuation
from app.services.sentiment.aggregation import AggregationParams


class _Ctx:
    def __init__(self, data: Any, t: int, full_w: np.ndarray):
        self.data = data
        self.t = t
        self._full = full_w
        self.last_turnover = 0.0

    def sentiment(self, mode: str) -> np.ndarray:
        return self.data.sentiment["weighted" if mode == "shuffled" else mode]

    def current_full_weights(self) -> np.ndarray:
        return self._full

    def current_drawdown(self) -> float:
        return 0.0


def generate(db: Session, portfolio: Portfolio, prefs: dict[str, Any], model_version_id: int | None = None) -> PortfolioDecision:
    demo = portfolio.data_mode == "demo"
    q = select(Symbol).where(Symbol.is_demo.is_(demo), Symbol.asset_type == "equity")
    if not demo:
        q = q.where(Symbol.exchange == "NSE")
    syms = [s for s in db.scalars(q.order_by(Symbol.ticker)) if db.scalar(select(MarketPrice.id).where(MarketPrice.symbol_id == s.id).limit(1))]
    mv = None
    if model_version_id:
        mv = db.get(ModelVersion, model_version_id)
        if mv is None or mv.family not in ("rl_ppo", "rl_dqn"):
            raise ValueError("model not found or not an RL policy")
        if mv.lifecycle != "approved":
            raise ValueError("model must be approved for simulation before it can generate decisions")
        tickers = mv.config.get("tickers", [])
        by_ticker = {s.ticker: s for s in syms}
        missing = [tk for tk in tickers if tk not in by_ticker]
        if missing or not tickers:
            raise ValueError(f"model universe is not available in this portfolio's data mode (missing: {missing[:5]})")
        syms = [by_ticker[tk] for tk in tickers]  # same asset order as in training
    if len(syms) < 2:
        raise ValueError("No tradable symbols with price data for this portfolio's data mode")
    last = db.scalar(select(MarketPrice.trade_date).where(MarketPrice.symbol_id == syms[0].id).order_by(MarketPrice.trade_date.desc()).limit(1))
    if last is None:
        raise ValueError("No price history available")
    bench = db.scalar(select(Symbol).where(Symbol.is_demo.is_(demo), Symbol.asset_type == "index"))
    agg = AggregationParams(half_life_days=float(prefs.get("half_life_days", 3.0)))
    data = load_research_data(db, syms, bench, last - timedelta(days=500), last, agg)
    t = len(data.panel.dates) - 1
    d = data.panel.dates[t]
    v = valuation(db, portfolio)
    total = v["total_value"]
    held = {h["ticker"]: (h["market_value"] or 0) / total for h in v["holdings"]} if total > 0 else {}
    full = np.array([held.get(tk, 0.0) for tk in data.panel.tickers] + [v["cash_weight"]])
    if mv is None:
        strat = RuleBased()
        prop = strat.propose(t, _Ctx(data, t, full))
        if prop.weights is None:
            raise ValueError("rule-based policy produced no allocation")
        weights, expl, mname, mver = prop.weights, prop.explanation, "rule_based", "rule-v1"
    else:
        from stable_baselines3 import DQN, PPO

        from app.services.reinforcement_learning.agents import policy_diagnostics
        from app.services.reinforcement_learning.env import (
            EnvSpec,
            build_obs,
            softmax_weights,
            template_weights,
        )

        art = Path(mv.artifact_path or "")
        sc = json.loads((art.parent / "scaler.json").read_text())
        scaler = FeatureScaler()
        scaler.mean, scaler.std = np.array(sc["mean"]), np.array(sc["std"])
        algo = mv.family.removeprefix("rl_")
        model = (DQN if algo == "dqn" else PPO).load(str(art), device="cpu")
        mode = mv.config.get("sentiment_mode", "weighted")
        spec = EnvSpec(panel=data.panel, feats_scaled=scaler.transform(data.features), feats_raw=data.features,
                       sentiment=data.sentiment["weighted" if mode == "none" else mode], confidence=data.confidence["weighted" if mode == "none" else mode],
                       news_count=data.news_count, start=0, end=t + 1,
                       # models trained before the paper's action set was introduced used the template set
                       dqn_actions=str(mv.config.get("dqn_actions", "templates")))
        obs = build_obs(spec, t, full, 0.0, 0.0)
        a, _ = model.predict(obs, deterministic=True)
        weights = template_weights(int(a), spec, t, full) if algo == "dqn" else softmax_weights(np.asarray(a))[:-1]
        expl = {"policy": f"{algo.upper()} model {mv.version}", "diagnostics": policy_diagnostics(model, obs, algo)}
        mname, mver = mv.name, mv.version
    proposed = {tk: float(x) for tk, x in zip(data.panel.tickers, weights, strict=True)}
    proposed[CASH] = max(0.0, 1 - sum(proposed.values()))
    gcfg = GateConfig(bool(prefs.get("gate_enabled", True)), float(prefs.get("c_low", 0.4)), float(prefs.get("c_high", 0.8)),
                      float(prefs.get("g_min", 0.3)))
    conf = {tk: (None if np.isnan(data.confidence["weighted"][t, j]) else float(data.confidence["weighted"][t, j])) for j, tk in enumerate(data.panel.tickers)}
    cbar = portfolio_credibility(proposed, conf, float(prefs.get("c_no_news", gcfg.c_high)))
    gated, gr = apply_gate(proposed, cbar, gcfg) if gcfg.enabled else (proposed, None)
    prev = {tk: float(x) for tk, x in zip(data.panel.tickers, full[:-1], strict=True)}
    prev[CASH] = float(full[-1])
    ccfg = ConstraintConfig(max_position_weight=portfolio.max_position_weight, cash_reserve=portfolio.cash_reserve)
    executed, applied = apply_constraints({k: x for k, x in gated.items() if k != CASH}, prev, ccfg)
    sym_by = {s.ticker: s for s in syms}
    top = [k for k, x in sorted(executed.items(), key=lambda kv: -kv[1]) if k != CASH and x > 0][:3]
    sent_expl = {tk: explain_sentiment(db, sym_by[tk], d, agg) for tk in top}
    rationale = (f"Research proposal using data available at {decision_cutoff(d).isoformat()} "
                 f"({'synthetic DEMO data' if demo else 'delayed end-of-day data'}). Proposed equity "
                 f"{1 - proposed[CASH]:.0%}; " + (f"gate c̄={gr.c_bar:.2f}, g={gr.multiplier:.2f}; " if gr else "gate disabled; ")
                 + f"executable equity {sum(x for k, x in executed.items() if k != CASH):.0%}. Not investment advice; applies only to the paper portfolio if you confirm.")
    dec = PortfolioDecision(
        user_id=portfolio.user_id, portfolio_id=portfolio.id, strategy=mname, model_name=mname, model_version=mver, decision_at=utcnow(),
        data_cutoff=decision_cutoff(d), execution_date=None, previous_weights={k: round(x, 5) for k, x in prev.items() if x > 1e-5},
        proposed_weights={k: round(x, 5) for k, x in proposed.items() if x > 1e-5}, gated_weights={k: round(x, 5) for k, x in gated.items() if x > 1e-5},
        executed_weights={k: round(x, 5) for k, x in executed.items() if x > 1e-5}, gate=gr.as_dict() if gr else {"enabled": False},
        constraints_applied=_clean(applied),
        features={tk: {n: (None if not np.isfinite(x) else round(float(x), 5)) for n, x in zip(
            ["ret_1d", "ret_5d", "ret_20d", "vol_20d", "mom_60d", "ma50_gap", "volume_z20", "dd_60d"], data.features[t, j], strict=True)}
            for j, tk in enumerate(data.panel.tickers)},
        sentiment={"per_asset": {tk: round(float(data.sentiment["weighted"][t, j]), 4) for j, tk in enumerate(data.panel.tickers)},
                   "confidence": conf, "explanations": _clean(sent_expl)},
        evidence_article_ids=[c["article_id"] for e in sent_expl.values() for c in e["contributions"][:4]][:12],
        estimated_costs=0.0, turnover=float(0.5 * sum(abs(executed.get(k, 0) - prev.get(k, 0)) for k in set(executed) | set(prev))),
        explanation=_clean(expl), rationale=rationale, is_demo=demo, step_index=0,
    )
    db.add(dec)
    db.flush()
    return dec
