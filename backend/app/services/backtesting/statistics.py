"""Statistical validity tools.

* Stationary bootstrap (Politis & Romano, 1994) confidence intervals that respect serial dependence.
* Paired comparison of two strategies on the same days (bootstrap of the Sharpe difference).
* Deflated Sharpe Ratio (Bailey & Lopez de Prado, 2014), accounting for the number of trials tried.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

import numpy as np
from scipy import stats

from app.services.backtesting.metrics import TRADING_DAYS, sharpe

EULER_GAMMA = 0.5772156649015329


def stationary_bootstrap_indices(n: int, n_boot: int, mean_block: float, rng: np.random.Generator) -> np.ndarray:
    p = 1.0 / mean_block
    idx = np.empty((n_boot, n), dtype=np.int64)
    starts = rng.integers(0, n, size=(n_boot, n))
    new_block = rng.random((n_boot, n)) < p
    idx[:, 0] = starts[:, 0]
    for t in range(1, n):
        idx[:, t] = np.where(new_block[:, t], starts[:, t], (idx[:, t - 1] + 1) % n)
    return idx


def bootstrap_ci(
    returns: np.ndarray, stat: Callable[[np.ndarray], float | None], *, n_boot: int = 1000, mean_block: float = 5.0,
    alpha: float = 0.05, seed: int = 0,
) -> tuple[float | None, float | None]:
    r = np.asarray(returns, dtype=float)
    if len(r) < 30:
        return None, None
    rng = np.random.default_rng(seed)
    idx = stationary_bootstrap_indices(len(r), n_boot, mean_block, rng)
    vals = [stat(r[row]) for row in idx]
    vals = np.array([v for v in vals if v is not None and np.isfinite(v)])
    if len(vals) < n_boot * 0.5:
        return None, None
    return float(np.quantile(vals, alpha / 2)), float(np.quantile(vals, 1 - alpha / 2))


def ann_return_from_returns(r: np.ndarray) -> float | None:
    if len(r) < 20:
        return None
    g = np.prod(1 + r)
    return float(g ** (TRADING_DAYS / len(r)) - 1) if g > 0 else None


def paired_sharpe_test(r_a: np.ndarray, r_b: np.ndarray, *, rf_annual: float = 0.0, n_boot: int = 1000, seed: int = 0) -> dict[str, Any]:
    a, b = np.asarray(r_a, dtype=float), np.asarray(r_b, dtype=float)
    if len(a) != len(b) or len(a) < 30:
        return {"available": False, "reason": "need at least 30 aligned daily observations"}
    sa, sb = sharpe(a, rf_annual), sharpe(b, rf_annual)
    if sa is None or sb is None:
        return {"available": False, "reason": "Sharpe undefined (zero volatility)"}
    rng = np.random.default_rng(seed)
    idx = stationary_bootstrap_indices(len(a), n_boot, 5.0, rng)
    diffs = []
    for row in idx:
        x, y = sharpe(a[row], rf_annual), sharpe(b[row], rf_annual)
        if x is not None and y is not None:
            diffs.append(x - y)
    d = np.array(diffs)
    t_stat, p_t = stats.ttest_rel(a, b)
    return {
        "available": True,
        "sharpe_a": sa,
        "sharpe_b": sb,
        "sharpe_diff": sa - sb,
        "ci_low": float(np.quantile(d, 0.025)),
        "ci_high": float(np.quantile(d, 0.975)),
        "p_value_bootstrap_one_sided": float(np.mean(d <= 0)),
        "mean_daily_diff": float(np.mean(a - b)),
        "t_stat_daily": float(t_stat),
        "p_value_t_two_sided": float(p_t),
    }


def deflated_sharpe_ratio(returns: np.ndarray, trial_sharpes: list[float], n_trials: int | None = None) -> dict[str, Any]:
    """DSR = P(true SR > SR*) where SR* is the expected max Sharpe of N unskilled trials.

    Sharpe values here are *per-period* (daily, non-annualised), as in the original formulation.
    """
    r = np.asarray(returns, dtype=float)
    T = len(r)
    if T < 30 or r.std(ddof=1) < 1e-12:
        return {"available": False, "reason": "insufficient observations or zero volatility"}
    sr = r.mean() / r.std(ddof=1)
    n = max(int(n_trials or len(trial_sharpes) or 1), 1)
    daily_trials = np.asarray(trial_sharpes, dtype=float) / math.sqrt(TRADING_DAYS) if trial_sharpes else np.array([sr])
    var_sr = float(np.var(daily_trials, ddof=1)) if len(daily_trials) > 1 else 0.0
    if n > 1 and var_sr > 0:
        sr0 = math.sqrt(var_sr) * ((1 - EULER_GAMMA) * stats.norm.ppf(1 - 1 / n) + EULER_GAMMA * stats.norm.ppf(1 - 1 / (n * math.e)))
    else:
        sr0 = 0.0
    skew = float(stats.skew(r))
    kurt = float(stats.kurtosis(r, fisher=False))
    denom = math.sqrt(max(1e-12, 1 - skew * sr + (kurt - 1) / 4 * sr * sr))
    z = (sr - sr0) * math.sqrt(T - 1) / denom
    return {
        "available": True,
        "dsr": float(stats.norm.cdf(z)),
        "observed_sharpe_annualized": float(sr * math.sqrt(TRADING_DAYS)),
        "benchmark_sharpe_annualized": float(sr0 * math.sqrt(TRADING_DAYS)),
        "n_trials": n,
        "skewness": skew,
        "kurtosis": kurt,
        "n_obs": T,
        "interpretation": "Probability that the true Sharpe exceeds the best Sharpe expected from the given number of unskilled trials.",
    }
