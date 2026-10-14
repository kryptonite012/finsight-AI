"""Strategy implementations. Each returns *proposed* asset weights; the engine applies gate and constraints."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from app.services.backtesting.data import FEATURE_NAMES

STRATEGY_CATALOG: dict[str, dict[str, Any]] = {
    "buy_and_hold": {"label": "Buy & hold (equal weight, never rebalanced)", "family": "baseline", "sentiment": "none", "gate": False},
    "equal_weight": {"label": "Equal-weight (periodic rebalance)", "family": "baseline", "sentiment": "none", "gate": False},
    "price_only": {"label": "Price-only momentum (top-k, MA50 filter)", "family": "baseline", "sentiment": "none", "gate": False},
    "rule_based": {"label": "Rule-based: momentum + credibility-weighted sentiment + gate", "family": "rule", "sentiment": "weighted", "gate": True},
    "ppo_unfiltered": {"label": "PPO with unfiltered sentiment (no gate)", "family": "rl", "algo": "ppo", "sentiment": "unfiltered", "gate": False},
    "ppo_credibility": {"label": "PPO + credibility-weighted sentiment + gate (full pipeline)", "family": "rl", "algo": "ppo", "sentiment": "weighted", "gate": True},
    "ppo_no_gate": {"label": "PPO + credibility-weighted sentiment, gate disabled", "family": "rl", "algo": "ppo", "sentiment": "weighted", "gate": False},
    "dqn_credibility": {"label": "Double-DQN-style DQN (discrete templates) + weighted sentiment + gate", "family": "rl", "algo": "dqn", "sentiment": "weighted", "gate": True},
}
PLACEBO_SUFFIX = "_placebo"


@dataclass
class Proposal:
    weights: np.ndarray | None  # None = no rebalance
    explanation: dict[str, Any] = field(default_factory=dict)


class Strategy:
    key: str
    sentiment_mode: str = "none"
    uses_gate: bool = False

    def __init__(self, key: str, sentiment_mode: str | None = None, uses_gate: bool | None = None):
        meta = STRATEGY_CATALOG.get(key.removesuffix(PLACEBO_SUFFIX), {})
        self.key = key
        self.sentiment_mode = sentiment_mode or meta.get("sentiment", "none")
        self.uses_gate = meta.get("gate", False) if uses_gate is None else uses_gate
        self.model_name = key
        self.model_version = "rule-v1"

    def start_fold(self, fold: int) -> None:  # noqa: B027 - optional hook
        pass

    def propose(self, t: int, ctx: Any) -> Proposal:
        raise NotImplementedError


class BuyAndHold(Strategy):
    def __init__(self) -> None:
        super().__init__("buy_and_hold")
        self.done = False

    def propose(self, t: int, ctx: Any) -> Proposal:
        if self.done:
            return Proposal(None)
        self.done = True
        tradable = ~np.isnan(ctx.data.panel.close[t])
        w = np.where(tradable, 1.0 / max(tradable.sum(), 1), 0.0)
        return Proposal(w, {"rule": "Initial equal-weight allocation, then held without rebalancing"})


class EqualWeight(Strategy):
    def __init__(self) -> None:
        super().__init__("equal_weight")

    def propose(self, t: int, ctx: Any) -> Proposal:
        tradable = ~np.isnan(ctx.data.panel.close[t])
        w = np.where(tradable, 1.0 / max(tradable.sum(), 1), 0.0)
        return Proposal(w, {"rule": "1/N across tradable assets"})


class PriceOnly(Strategy):
    def __init__(self, top_k: int = 3) -> None:
        super().__init__("price_only")
        self.top_k = top_k

    def propose(self, t: int, ctx: Any) -> Proposal:
        f = ctx.data.features[t]
        mom, gap = f[:, FEATURE_NAMES.index("mom_60d")], f[:, FEATURE_NAMES.index("ma50_gap")]
        ok = np.isfinite(mom) & np.isfinite(gap) & (gap > 0) & ~np.isnan(ctx.data.panel.close[t])
        score = np.where(ok, mom, -np.inf)
        top = [i for i in np.argsort(-score)[: self.top_k] if np.isfinite(score[i]) and score[i] > 0]
        w = np.zeros(len(score))
        for i in top:
            w[i] = 1.0 / self.top_k
        return Proposal(w, {"rule": f"Top-{self.top_k} 60d momentum with price above 50d MA",
                            "scores": {ctx.data.panel.tickers[i]: round(float(mom[i]), 4) for i in range(len(mom)) if np.isfinite(mom[i])},
                            "selected": [ctx.data.panel.tickers[i] for i in top]})


class RuleBased(Strategy):
    """score_i = z_cs(mom_60d)_i + beta * 3 * S(i,t); hold top-k with positive score, equal weight."""

    def __init__(self, key: str = "rule_based", top_k: int = 3, beta: float = 1.0, sentiment_mode: str = "weighted") -> None:
        super().__init__(key, sentiment_mode=sentiment_mode)
        self.top_k = top_k
        self.beta = beta

    def propose(self, t: int, ctx: Any) -> Proposal:
        f = ctx.data.features[t]
        mom = f[:, FEATURE_NAMES.index("mom_60d")]
        valid = np.isfinite(mom) & ~np.isnan(ctx.data.panel.close[t])
        z = np.zeros_like(mom)
        if valid.sum() >= 2:
            m, s = np.nanmean(mom[valid]), np.nanstd(mom[valid]) + 1e-9
            z[valid] = (mom[valid] - m) / s
        sent = ctx.sentiment(self.sentiment_mode)[t]
        score = np.where(valid, z + self.beta * 3.0 * sent, -np.inf)
        top = [i for i in np.argsort(-score)[: self.top_k] if np.isfinite(score[i]) and score[i] > 0]
        w = np.zeros(len(score))
        for i in top:
            w[i] = 1.0 / self.top_k
        tk = ctx.data.panel.tickers
        return Proposal(w, {
            "rule": f"score = z(mom_60d) + {self.beta}*3*S; top-{self.top_k} with score > 0, equal weight; rest cash",
            "components": [{"ticker": tk[i], "momentum_z": round(float(z[i]), 4), "sentiment": round(float(sent[i]), 4),
                            "score": round(float(score[i]), 4) if np.isfinite(score[i]) else None, "selected": i in top}
                           for i in range(len(tk))],
        })


class RLStrategy(Strategy):
    def __init__(self, key: str, algo: str, sentiment_mode: str, uses_gate: bool) -> None:
        super().__init__(key, sentiment_mode=sentiment_mode, uses_gate=uses_gate)
        self.algo = algo
        self.models: dict[int, Any] = {}
        self.specs: dict[int, Any] = {}
        self.fold = 0
        self.model_name = f"{algo}-{sentiment_mode}"

    def start_fold(self, fold: int) -> None:
        self.fold = fold
        self.model_version = getattr(self.models.get(fold), "_finsight_version", f"fold{fold}")

    def propose(self, t: int, ctx: Any) -> Proposal:
        from app.services.reinforcement_learning.agents import policy_diagnostics
        from app.services.reinforcement_learning.env import (
            DQN_ACTIONS,
            build_obs,
            softmax_weights,
            template_weights,
        )

        model = self.models.get(self.fold)
        if model is None:
            raise RuntimeError(f"no trained {self.algo} model for fold {self.fold}")
        spec = self.specs[self.fold]
        full = ctx.current_full_weights()
        obs = build_obs(spec, t, full, ctx.current_drawdown(), ctx.last_turnover)
        action, _ = model.predict(obs, deterministic=True)

        def to_w(a: Any) -> np.ndarray:
            return template_weights(int(a), spec, t, full) if self.algo == "dqn" else softmax_weights(np.asarray(a))[:-1]

        w = to_w(action)
        expl: dict[str, Any] = {"policy": f"{self.algo.upper()} ({self.sentiment_mode} sentiment features)",
                                "diagnostics": policy_diagnostics(model, obs, self.algo)}
        if self.algo == "dqn":
            expl["action"] = DQN_ACTIONS[int(action)][0]
            expl["action_labels"] = [a[0] for a in DQN_ACTIONS]
        # perturbation sensitivity: reset each feature group to its training mean (0 after scaling)
        n = spec.feats_scaled.shape[1]
        groups = {"price_momentum": [0, 1, 2, 4, 5], "volatility_drawdown": [3, 7], "volume": [6], "sentiment": [8],
                  "credibility_confidence": [9], "news_intensity": [10]}
        sens = {}
        base = obs.copy()
        for g, cols in groups.items():
            o = base.copy()
            for i in range(n):
                for c in cols:
                    o[i * 11 + c] = 0.0 if c != 9 else spec.c_no_news
            a2, _ = model.predict(o, deterministic=True)
            sens[g] = round(float(np.abs(to_w(a2) - w).sum()), 4)
        expl["perturbation_sensitivity"] = {
            "method": "L1 change in proposed weights when a feature group is replaced by its neutral value (descriptive, not causal)",
            "values": sens,
        }
        return Proposal(w, expl)


def build_strategy(key: str, cfg: dict[str, Any]) -> Strategy:
    base = key.removesuffix(PLACEBO_SUFFIX)
    rp = cfg.get("rule_params", {})
    if base == "buy_and_hold":
        return BuyAndHold()
    if base == "equal_weight":
        return EqualWeight()
    if base == "price_only":
        return PriceOnly(int(rp.get("top_k", 3)))
    if base == "rule_based":
        s = RuleBased(key, int(rp.get("top_k", 3)), float(rp.get("sentiment_weight", 1.0)),
                      "shuffled" if key.endswith(PLACEBO_SUFFIX) else "weighted")
        return s
    meta = STRATEGY_CATALOG.get(base)
    if meta and meta["family"] == "rl":
        mode = "shuffled" if key.endswith(PLACEBO_SUFFIX) else meta["sentiment"]
        return RLStrategy(key, meta["algo"], mode, meta["gate"])
    raise ValueError(f"unknown strategy {key}")
