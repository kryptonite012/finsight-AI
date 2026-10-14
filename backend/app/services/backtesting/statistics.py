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


def ledoit_wolf_sharpe_test(r_a: np.ndarray, r_b: np.ndarray, *, rf_annual: float = 0.0) -> dict[str, Any]:
    """Ledoit & Wolf (2008) HAC test of H0: SR_a = SR_b for two strategies on the same dates (paper H1).

    Delta method on (mu_a, mu_b, E[r_a^2], E[r_b^2]) with a Newey-West (Bartlett) covariance and the
    automatic lag floor(4 (T/100)^(2/9)); robust to heavy tails and autocorrelation. Sharpe values are daily.
    """
    a, b = np.asarray(r_a, dtype=float), np.asarray(r_b, dtype=float)
    rf = (1 + rf_annual) ** (1 / TRADING_DAYS) - 1
    a, b = a - rf, b - rf
    T = len(a)
    if len(b) != T or T < 30:
        return {"available": False, "reason": "need at least 30 aligned daily observations"}
    mu_a, mu_b, g_a, g_b = a.mean(), b.mean(), (a**2).mean(), (b**2).mean()
    va, vb = g_a - mu_a**2, g_b - mu_b**2
    if va <= 0 or vb <= 0:
        return {"available": False, "reason": "zero variance"}
    diff = mu_a / math.sqrt(va) - mu_b / math.sqrt(vb)
    grad = np.array([g_a / va**1.5, -g_b / vb**1.5, -mu_a / (2 * va**1.5), mu_b / (2 * vb**1.5)])
    y = np.column_stack([a - mu_a, b - mu_b, a**2 - g_a, b**2 - g_b])
    lags = int(math.floor(4 * (T / 100) ** (2 / 9)))
    psi = y.T @ y / T
    for lag in range(1, lags + 1):
        w = 1 - lag / (lags + 1)
        g = y[lag:].T @ y[:-lag] / T
        psi += w * (g + g.T)
    se = math.sqrt(max(float(grad @ psi @ grad) / T, 1e-18))
    z = diff / se
    return {"available": True, "method": "Ledoit-Wolf (2008) HAC delta method, Bartlett kernel", "lags": lags,
            "sharpe_diff_daily": float(diff), "sharpe_diff_annualised": float(diff * math.sqrt(TRADING_DAYS)),
            "se_daily": float(se), "z": float(z), "p_value_two_sided": float(2 * (1 - stats.norm.cdf(abs(z))))}


def event_study(dates: list, gated: np.ndarray, ungated: np.ndarray, events: list[dict[str, Any]],
                pre: int = 5, post: int = 20) -> dict[str, Any]:
    """Paper 3.9.7 (RQ5): for each documented misinformation episode, compare cumulative net return and drawdown of
    the gated (A6) and ungated (A5) strategies from ``pre`` sessions before the first false item to ``post`` sessions
    after the correction. Returns per-event rows and paired summaries."""
    from datetime import date as _date

    idx = {d.isoformat() if isinstance(d, _date) else str(d): i for i, d in enumerate(dates)}
    keys = sorted(idx)
    va, vb = np.asarray(gated, dtype=float), np.asarray(ungated, dtype=float)

    def pos(day: str) -> int | None:
        if day in idx:
            return idx[day]
        nxt = next((k for k in keys if k >= day), None)
        return idx[nxt] if nxt else None

    rows = []
    for ev in events:
        s, c = pos(ev["first_false"]), pos(ev["correction"])
        if s is None or c is None:
            continue
        lo, hi = max(0, s - pre), min(len(dates) - 1, c + post)
        if hi - lo < 5:
            continue

        def stats_for(v: np.ndarray, lo: int = lo, hi: int = hi) -> tuple[float, float]:
            seg = v[lo: hi + 1]
            return float(seg[-1] / seg[0] - 1), float(np.min(seg / np.maximum.accumulate(seg)) - 1)

        (ra, da), (rb, db) = stats_for(va), stats_for(vb)
        rows.append({**ev, "window": [str(dates[lo]), str(dates[hi])], "gated_return": ra, "ungated_return": rb,
                     "gated_max_drawdown": da, "ungated_max_drawdown": db, "return_diff": ra - rb, "drawdown_diff": da - db})
    out: dict[str, Any] = {"n_events": len(rows), "window": {"pre_sessions": pre, "post_sessions_after_correction": post}, "events": rows}
    if rows:
        dd = np.array([r["drawdown_diff"] for r in rows])
        rd = np.array([r["return_diff"] for r in rows])
        out["mean_drawdown_reduction"] = float(dd.mean())  # > 0: the gate made drawdowns shallower
        out["mean_return_diff"] = float(rd.mean())
        out["share_events_gate_reduced_drawdown"] = float((dd > 0).mean())
        if len(rows) >= 6:
            w = stats.wilcoxon(dd, alternative="greater", zero_method="zsplit")
            out["wilcoxon_drawdown_p_one_sided"] = float(w.pvalue)
    return out
