"""Strategy implementations. Each returns *proposed* asset weights; the engine applies gate and constraints."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from app.services.backtesting.data import FEATURE_NAMES

# ``ablation`` = row of the research paper's ablation grid (Table 8); ``rebalance_every`` overrides the run's
# rebalance interval for that strategy (paper baselines 2 and 3 rebalance monthly = 21 sessions).
STRATEGY_CATALOG: dict[str, dict[str, Any]] = {
    "buy_and_hold": {"label": "Buy & hold (equal weight, never rebalanced)", "family": "baseline", "sentiment": "none", "gate": False},
    "equal_weight": {"label": "Equal weight, rebalanced monthly", "family": "baseline", "sentiment": "none", "gate": False,
                     "rebalance_every": 21},
    "min_variance": {"label": "Minimum variance (252-day Ledoit-Wolf covariance), rebalanced monthly", "family": "baseline",
                     "sentiment": "none", "gate": False, "rebalance_every": 21},
    "price_only": {"label": "Price-only momentum (top-k, MA50 filter)", "family": "baseline", "sentiment": "none", "gate": False},
    "rule_based": {"label": "Rule-based: momentum + credibility-weighted sentiment + gate", "family": "rule", "sentiment": "weighted", "gate": True},
    "rule_based_no_gate": {"label": "Rule-based: momentum + credibility-weighted sentiment, gate disabled", "family": "rule",
                           "sentiment": "weighted", "gate": False},
    "ppo_prices": {"label": "A0 · PPO, prices only (no text features)", "family": "rl", "algo": "ppo", "sentiment": "none", "gate": False,
                   "ablation": "A0"},
    "ppo_unfiltered": {"label": "A1 · PPO + raw sentiment (no filter, no gate)", "family": "rl", "algo": "ppo", "sentiment": "unfiltered",
                       "gate": False, "ablation": "A1"},
    "ppo_generic": {"label": "A2 · PPO + generic credibility filter (LIAR/FakeNewsNet model, hard)", "family": "rl", "algo": "ppo",
                    "sentiment": "generic", "gate": False, "ablation": "A2"},
    "ppo_text": {"label": "A3 · PPO + finance filter, text only (hard)", "family": "rl", "algo": "ppo", "sentiment": "text", "gate": False,
                 "ablation": "A3"},
    "ppo_hard": {"label": "A4 · PPO + full filter with filing verification (hard)", "family": "rl", "algo": "ppo", "sentiment": "hard",
                 "gate": False, "ablation": "A4"},
    "ppo_no_gate": {"label": "A5 · PPO + credibility-weighted sentiment, gate disabled", "family": "rl", "algo": "ppo", "sentiment": "weighted",
                    "gate": False, "ablation": "A5"},
    "ppo_credibility": {"label": "A6 · PPO + credibility-weighted sentiment + gate (full pipeline)", "family": "rl", "algo": "ppo",
                        "sentiment": "weighted", "gate": True, "ablation": "A6"},
    "dqn_credibility": {"label": "A8 · DQN (paper's five moves) + weighted sentiment + gate", "family": "rl", "algo": "dqn", "sentiment": "weighted",
                        "gate": True, "ablation": "A8"},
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
        self.rebalance_every: int | None = meta.get("rebalance_every")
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


class MinVariance(Strategy):
    """Paper baseline 3: long-only minimum variance with a 252-day Ledoit-Wolf shrunk covariance (Markowitz)."""

    def __init__(self, lookback: int = 252, max_weight: float | None = None) -> None:
        super().__init__("min_variance")
        self.lookback = lookback
        self.max_weight = max_weight

    def propose(self, t: int, ctx: Any) -> Proposal:
        from scipy.optimize import minimize
        from sklearn.covariance import LedoitWolf

        close = ctx.data.panel.close_ffill[max(0, t - self.lookback): t + 1]
        tradable = ~np.isnan(ctx.data.panel.close[t])
        with np.errstate(invalid="ignore", divide="ignore"):
            rets = close[1:] / close[:-1] - 1
        cols = [j for j in range(rets.shape[1]) if tradable[j] and np.isfinite(rets[:, j]).sum() >= 60]
        w = np.zeros(rets.shape[1])
        if len(cols) < 2:
            if cols:
                w[cols[0]] = 1.0
            return Proposal(w, {"rule": "fewer than two assets with 60+ days of history"})
        R = np.nan_to_num(rets[:, cols], nan=0.0)
        cov = LedoitWolf().fit(R).covariance_
        n = len(cols)
        cap = self.max_weight or 1.0
        res = minimize(lambda x: float(x @ cov @ x), np.full(n, 1 / n), method="SLSQP",
                       bounds=[(0.0, cap)] * n, constraints=[{"type": "eq", "fun": lambda x: x.sum() - 1}])
        x = np.clip(res.x if res.success else np.full(n, 1 / n), 0, None)
        x = x / x.sum()
        w[cols] = x
        return Proposal(w, {"rule": "argmin w'Σw, Σ = Ledoit-Wolf shrinkage of 252-day returns, long-only, fully invested",
                            "optimizer": "SLSQP" if res.success else "fallback equal weight",
                            "annualised_volatility": round(float(np.sqrt(x @ cov @ x * 252)), 4)})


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
            action_set,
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
            acts = action_set(spec.dqn_actions)
            expl["action"] = acts[int(action)][0]
            expl["action_labels"] = [a[0] for a in acts]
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
        expl["shap_groups"] = group_shapley(lambda o: to_w(model.predict(o, deterministic=True)[0]), obs, n, spec.c_no_news,
                                            list(spec.panel.tickers))
        return Proposal(w, expl)


SHAP_GROUPS = ("price_features", "sentiment", "credibility", "previous_weights")


def group_shapley(policy: Any, obs: np.ndarray, n: int, c_no_news: float, tickers: list[str]) -> dict[str, Any]:
    """Exact Shapley values of the policy's proposed weights over the paper's four input groups (Section 3.8):
    price features, sentiment (sentiment + news intensity), credibility, and previous weights (+ drawdown, turnover).
    A group "absent" from a coalition is set to its neutral value: scaled features 0 (training mean), sentiment 0,
    credibility c_no_news, previous allocation all cash. 2^4 = 16 policy evaluations per decision."""
    from itertools import combinations

    k = 11  # per-asset features in the observation (env.N_ASSET_FEATS)
    cols = {"price_features": list(range(8)), "sentiment": [8, 10], "credibility": [9]}

    def masked(present: frozenset[str]) -> np.ndarray:
        o = obs.copy()
        for g, cs in cols.items():
            if g not in present:
                for i in range(n):
                    for c in cs:
                        o[i * k + c] = c_no_news if c == 9 else 0.0
        if "previous_weights" not in present:
            port = n * k
            o[port: port + n] = 0.0
            o[port + n] = 1.0  # all cash
            o[port + n + 1:] = 0.0
        return o

    cache: dict[frozenset[str], np.ndarray] = {}

    def v(sub: frozenset[str]) -> np.ndarray:
        if sub not in cache:
            cache[sub] = np.asarray(policy(masked(sub)), dtype=float)
        return cache[sub]

    groups = list(SHAP_GROUPS)
    m = len(groups)
    phi = {g: np.zeros(n) for g in groups}
    for g in groups:
        others = [x for x in groups if x != g]
        for r in range(m):
            for sub in combinations(others, r):
                wgt = math.factorial(r) * math.factorial(m - r - 1) / math.factorial(m)
                phi[g] += wgt * (v(frozenset(sub) | {g}) - v(frozenset(sub)))
    base = v(frozenset())
    full = v(frozenset(groups))
    return {
        "method": "exact Shapley values over 4 input groups (16 policy evaluations); efficiency: base + sum(phi) = proposal",
        "base_weights": {tk: round(float(x), 4) for tk, x in zip(tickers, base, strict=True) if abs(x) > 1e-4},
        "group_importance": {g: round(float(np.abs(phi[g]).sum()), 4) for g in groups},
        "per_asset": {tk: {g: round(float(phi[g][j]), 4) for g in groups} for j, tk in enumerate(tickers)
                      if abs(full[j]) > 1e-3 or any(abs(phi[g][j]) > 1e-3 for g in groups)},
        "efficiency_gap": round(float(np.abs(base + sum(phi.values()) - full).max()), 8),
    }


def build_strategy(key: str, cfg: dict[str, Any]) -> Strategy:
    base = key.removesuffix(PLACEBO_SUFFIX)
    rp = cfg.get("rule_params", {})
    if base == "buy_and_hold":
        return BuyAndHold()
    if base == "equal_weight":
        return EqualWeight()
    if base == "min_variance":
        return MinVariance(max_weight=cfg.get("constraints", {}).get("max_position_weight"))
    if base == "price_only":
        return PriceOnly(int(rp.get("top_k", 3)))
    if base == "rule_based_no_gate":
        return RuleBased(key, int(rp.get("top_k", 3)), float(rp.get("sentiment_weight", 1.0)), "weighted")
    if base == "rule_based":
        s = RuleBased(key, int(rp.get("top_k", 3)), float(rp.get("sentiment_weight", 1.0)),
                      "shuffled" if key.endswith(PLACEBO_SUFFIX) else "weighted")
        return s
    meta = STRATEGY_CATALOG.get(base)
    if meta and meta["family"] == "rl":
        mode = "shuffled" if key.endswith(PLACEBO_SUFFIX) else meta["sentiment"]
        return RLStrategy(key, meta["algo"], mode, meta["gate"])
    raise ValueError(f"unknown strategy {key}")
