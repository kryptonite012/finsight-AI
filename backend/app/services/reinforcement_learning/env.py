"""Gymnasium portfolio environment.

State (per asset, all from information available at the decision cutoff of day t):
  8 scaled price/volume features (see backtesting.data.FEATURE_NAMES) + sentiment S(i,t) + credibility
  confidence cbar(i,t) (c_no_news when no eligible news) + news intensity log1p(n)/2
Portfolio state: current weights (assets + cash), current drawdown, last turnover.

Actions:
  * PPO (continuous): a in R^(N+1) -> softmax -> weights over assets + cash, then constraints.
  * DQN (discrete): one of the research paper's five portfolio moves (Section 3.7, ``DQN_ACTIONS``) applied to
    the current weights, then constraints. The older template set (``DQN_TEMPLATE_ACTIONS``) remains selectable
    with ``dqn_actions="templates"``.

Reward (per rebalance interval of h trading days, net of all modelled trading costs):
  rho_t = log(V_{t+h} / V_t) - gamma_dd * max(0, DD_{t+h} - DD_t),   DD = 1 - V / running_peak
  V includes cash after charges, so costs reduce reward exactly as in reported results. The log is only
  evaluated when both values are positive; a non-positive value terminates the episode with reward -10.
  Per-step rewards are clipped to [-1, 1] for numerical stability.

The credibility exposure gate is *not* applied inside training: the policy proposes, the external gate
shrinks at execution time. This keeps the gate auditable and allows a clean "gate disabled" ablation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from app.services.portfolio.constraints import ConstraintConfig, apply_constraints
from app.services.portfolio.gate import CASH
from app.services.portfolio.simulator import ExecutionSimulator, PricePanel

try:
    import gymnasium as gym
    from gymnasium import spaces

    GYM_AVAILABLE = True
except ImportError:  # pragma: no cover
    GYM_AVAILABLE = False
    gym = None  # type: ignore[assignment]

# Research paper Section 3.7: "a small set of portfolio moves"
DQN_ACTIONS = [
    ("HOLD", "Hold: keep current weights (no trade)"),
    ("SHIFT_5PCT_TO_SENTIMENT", "Shift 5% of value from the lowest- to the highest-sentiment decile of assets"),
    ("REDUCE_EQUITY_10PCT", "Reduce equity exposure by 10% of value (move to cash)"),
    ("INCREASE_EQUITY_10PCT", "Increase equity exposure by 10% of value (from cash, pro rata)"),
    ("EQUAL_WEIGHT", "Rebalance to equal weight across tradable assets"),
]
DQN_TEMPLATE_ACTIONS = [
    ("ALL_CASH", "Move entirely to cash"),
    ("EQUAL_WEIGHT", "Equal weight across all assets"),
    ("MOMENTUM_TOP3", "Equal weight the 3 assets with highest 60-day momentum"),
    ("SENTIMENT_TOP3", "Equal weight up to 3 assets with the most positive sentiment (>0); cash otherwise"),
    ("HALF_EQUAL", "50% equal weight, 50% cash"),
    ("LOW_VOL_TOP3", "Equal weight the 3 lowest-volatility assets"),
    ("HOLD", "Keep current weights (no trade)"),
]
ACTION_SETS = {"paper": DQN_ACTIONS, "templates": DQN_TEMPLATE_ACTIONS}


def action_set(name: str) -> list[tuple[str, str]]:
    return ACTION_SETS.get(name, DQN_ACTIONS)


N_ASSET_FEATS = 11


@dataclass
class EnvSpec:
    panel: PricePanel
    feats_scaled: np.ndarray  # [T, N, 8]
    feats_raw: np.ndarray  # [T, N, 8]
    sentiment: np.ndarray  # [T, N]
    confidence: np.ndarray  # [T, N] nan = no news
    news_count: np.ndarray  # [T, N]
    start: int
    end: int  # exclusive
    rebalance_every: int = 5
    initial_capital: float = 1_000_000.0
    cost_schedule: str = "in_equity_delivery"
    slippage_bps: float = 5.0
    gamma_dd: float = 0.5
    c_no_news: float = 0.75
    constraints: ConstraintConfig = ConstraintConfig()
    random_start: bool = True
    dqn_actions: str = "paper"
    spread_bps: float = 0.0
    impact_eta: float = 0.0


def build_obs(spec: EnvSpec, t: int, weights: np.ndarray, drawdown: float, last_turnover: float) -> np.ndarray:
    n = spec.feats_scaled.shape[1]
    conf = np.where(np.isnan(spec.confidence[t]), spec.c_no_news, spec.confidence[t])
    asset = np.concatenate([
        spec.feats_scaled[t],
        np.clip(spec.sentiment[t], -1, 1)[:, None],
        conf[:, None],
        (np.log1p(spec.news_count[t]) / 2.0)[:, None],
    ], axis=1)
    assert asset.shape == (n, N_ASSET_FEATS)
    port = np.concatenate([weights, [drawdown, last_turnover]])
    return np.concatenate([asset.ravel(), port]).astype(np.float32)


def obs_size(n_assets: int) -> int:
    return n_assets * N_ASSET_FEATS + (n_assets + 1) + 2


def softmax_weights(action: np.ndarray) -> np.ndarray:
    a = np.asarray(action, dtype=float)
    a = a - a.max()
    e = np.exp(np.clip(a, -20, 20))
    return e / e.sum()


def template_weights(k: int, spec: EnvSpec, t: int, current: np.ndarray) -> np.ndarray:
    """Asset weights (without cash) after DQN action ``k`` of the spec's action set."""
    n = spec.feats_raw.shape[1]
    w = np.zeros(n)
    name = action_set(spec.dqn_actions)[k][0]
    tradable = ~np.isnan(spec.panel.close[t])
    held = np.where(tradable, current[:n], 0.0)
    if name == "HOLD":
        return current[:n].copy()
    if name == "EQUAL_WEIGHT":
        w[tradable] = 1.0 / max(tradable.sum(), 1)
        return w
    if name == "SHIFT_5PCT_TO_SENTIMENT":
        sent = np.where(tradable, spec.sentiment[t], np.nan)
        if np.all(np.isnan(sent)):
            return held
        k_dec = max(1, int(round(0.1 * tradable.sum())))
        order = np.argsort(np.nan_to_num(sent, nan=np.inf))
        low = [i for i in order[:k_dec] if tradable[i] and held[i] > 0]
        high = [i for i in np.argsort(-np.nan_to_num(sent, nan=-np.inf))[:k_dec] if tradable[i]]
        w = held.copy()
        if not high:
            return w
        src = sum(held[i] for i in low)
        move = min(0.05, src) if low else min(0.05, max(0.0, 1 - held.sum()))  # from low-decile holdings, else cash
        if low and src > 0:
            for i in low:
                w[i] -= move * held[i] / src
        for i in high:
            w[i] += move / len(high)
        return np.clip(w, 0.0, 1.0)
    if name == "REDUCE_EQUITY_10PCT":
        eq = held.sum()
        return held * (max(0.0, eq - 0.10) / eq) if eq > 0 else held
    if name == "INCREASE_EQUITY_10PCT":
        eq = held.sum()
        add = min(0.10, max(0.0, 1 - eq))
        if eq > 0:
            return held * ((eq + add) / eq)
        w[tradable] = add / max(tradable.sum(), 1)
        return w
    if name == "ALL_CASH":
        return w
    if name == "HALF_EQUAL":
        w[tradable] = 0.5 / max(tradable.sum(), 1)
        return w
    if name == "MOMENTUM_TOP3":
        score = np.nan_to_num(spec.feats_raw[t, :, 4], nan=-np.inf)
    elif name == "LOW_VOL_TOP3":
        score = -np.nan_to_num(spec.feats_raw[t, :, 3], nan=np.inf)
    else:  # SENTIMENT_TOP3
        score = np.where(spec.sentiment[t] > 0, spec.sentiment[t], -np.inf)
    score = np.where(tradable, score, -np.inf)
    for i in [i for i in np.argsort(-score)[:3] if np.isfinite(score[i])]:
        w[i] = 1.0 / 3.0
    return w


def to_constrained(asset_w: np.ndarray, prev_full: np.ndarray, tickers: list[str], cfg: ConstraintConfig) -> tuple[np.ndarray, list[dict]]:
    proposed = {tk: float(x) for tk, x in zip(tickers, asset_w, strict=True)}
    prev = {tk: float(x) for tk, x in zip(tickers, prev_full[:-1], strict=True)}
    prev[CASH] = float(prev_full[-1])
    out, applied = apply_constraints(proposed, prev, cfg)
    return np.array([out.get(tk, 0.0) for tk in tickers]), applied


if GYM_AVAILABLE:

    class PortfolioEnv(gym.Env):  # type: ignore[misc,name-defined]
        metadata = {"render_modes": []}

        def __init__(self, spec: EnvSpec, discrete: bool = False, seed: int | None = None):
            super().__init__()
            self.spec_ = spec
            self.discrete = discrete
            self.n = spec.feats_scaled.shape[1]
            self.observation_space = spaces.Box(-10, 10, shape=(obs_size(self.n),), dtype=np.float32)
            self.action_space = spaces.Discrete(len(action_set(spec.dqn_actions))) if discrete else spaces.Box(-3, 3, shape=(self.n + 1,), dtype=np.float32)
            self.sim = ExecutionSimulator(spec.panel, spec.initial_capital, spec.cost_schedule, spec.slippage_bps, record_trades=False,
                                          spread_bps=spec.spread_bps, impact_eta=spec.impact_eta)
            self._rng = np.random.default_rng(seed)
            self.t = spec.start

        def _full_weights(self) -> np.ndarray:
            w = self.sim.weights_at_close(self.t)
            return np.concatenate([w, [max(0.0, 1 - w.sum())]])

        def _obs(self) -> np.ndarray:
            v, _ = self.sim.value_at_close(self.t)
            dd = 1 - v / self.sim.peak_value if self.sim.peak_value > 0 else 0.0
            return build_obs(self.spec_, self.t, self._full_weights(), dd, self.last_turnover)

        def reset(self, *, seed: int | None = None, options: dict | None = None) -> tuple[np.ndarray, dict]:
            super().reset(seed=seed)
            if seed is not None:
                self._rng = np.random.default_rng(seed)
            s = self.spec_
            span = s.end - s.start
            offset = int(self._rng.integers(0, max(1, span // 5))) if s.random_start else 0
            self.t = s.start + offset
            self.sim.reset()
            self.last_turnover = 0.0
            return self._obs(), {}

        def step(self, action: Any) -> tuple[np.ndarray, float, bool, bool, dict]:
            s = self.spec_
            prev_full = self._full_weights()
            if self.discrete:
                asset_w = template_weights(int(action), s, self.t, prev_full)
            else:
                asset_w = softmax_weights(np.asarray(action))[:-1]
            target, _ = to_constrained(asset_w, prev_full, s.panel.tickers, s.constraints)
            v0, _ = self.sim.value_at_close(self.t)
            dd0 = 1 - v0 / self.sim.peak_value
            res = self.sim.rebalance(self.t, target)
            self.last_turnover = res.turnover
            h = min(s.rebalance_every, s.end - 1 - self.t)
            for k in range(1, h + 1):
                v, _ = self.sim.value_at_close(self.t + k)
                self.sim.peak_value = max(self.sim.peak_value, v)
            self.t += max(h, 1)
            v1, _ = self.sim.value_at_close(self.t)
            if v0 <= 0 or v1 <= 0:
                return self._obs(), -10.0, True, False, {"bankrupt": True}
            dd1 = 1 - v1 / self.sim.peak_value
            reward = math.log(v1 / v0) - s.gamma_dd * max(0.0, dd1 - dd0)
            reward = float(np.clip(reward, -1.0, 1.0))
            terminated = self.t >= s.end - 1 - 1
            return self._obs(), reward, terminated, False, {"value": v1, "costs": res.total_costs, "turnover": res.turnover}
