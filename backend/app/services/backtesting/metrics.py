"""Performance metrics computed from realised daily portfolio values.

Conventions (documented in docs/EVALUATION.md):
  * 252 trading days per year.
  * Sharpe/Sortino use a daily risk-free rate r_f = (1 + rf_annual)^(1/252) - 1.
  * Metrics that need more observations than available return ``None`` with a reason.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

TRADING_DAYS = 252
MIN_OBS = 20


def _daily_rf(rf_annual: float) -> float:
    return (1.0 + rf_annual) ** (1.0 / TRADING_DAYS) - 1.0


def returns_from_values(values: np.ndarray) -> np.ndarray:
    v = np.asarray(values, dtype=float)
    if len(v) < 2:
        return np.array([])
    return v[1:] / v[:-1] - 1.0


def drawdown_series(values: np.ndarray) -> np.ndarray:
    v = np.asarray(values, dtype=float)
    if len(v) == 0:
        return v
    peak = np.maximum.accumulate(v)
    return v / peak - 1.0


def max_drawdown(values: np.ndarray) -> float | None:
    dd = drawdown_series(values)
    return None if len(dd) == 0 else float(dd.min())


def max_drawdown_duration(values: np.ndarray) -> int | None:
    """Longest number of consecutive days spent below a previous peak."""
    dd = drawdown_series(values)
    if len(dd) == 0:
        return None
    longest = cur = 0
    for x in dd:
        cur = cur + 1 if x < -1e-12 else 0
        longest = max(longest, cur)
    return longest


def sharpe(returns: np.ndarray, rf_annual: float = 0.0) -> float | None:
    r = np.asarray(returns, dtype=float)
    if len(r) < MIN_OBS:
        return None
    ex = r - _daily_rf(rf_annual)
    sd = ex.std(ddof=1)
    if sd < 1e-12 or not np.isfinite(sd):
        return None
    return float(ex.mean() / sd * math.sqrt(TRADING_DAYS))


def sortino(returns: np.ndarray, rf_annual: float = 0.0) -> float | None:
    r = np.asarray(returns, dtype=float)
    if len(r) < MIN_OBS:
        return None
    ex = r - _daily_rf(rf_annual)
    downside = np.minimum(ex, 0.0)
    dd = math.sqrt(float(np.mean(downside**2)))
    if dd < 1e-12:
        return None
    return float(ex.mean() / dd * math.sqrt(TRADING_DAYS))


def annualized_return(values: np.ndarray) -> float | None:
    v = np.asarray(values, dtype=float)
    n = len(v) - 1
    if n < MIN_OBS or v[0] <= 0 or v[-1] <= 0:
        return None
    return float((v[-1] / v[0]) ** (TRADING_DAYS / n) - 1.0)


def annualized_vol(returns: np.ndarray) -> float | None:
    r = np.asarray(returns, dtype=float)
    if len(r) < MIN_OBS:
        return None
    return float(r.std(ddof=1) * math.sqrt(TRADING_DAYS))


def compute_metrics(
    values: np.ndarray,
    *,
    rf_annual: float = 0.0,
    benchmark_values: np.ndarray | None = None,
    turnover: np.ndarray | None = None,
    costs: np.ndarray | None = None,
    exposure: np.ndarray | None = None,
    cash_weight: np.ndarray | None = None,
    n_trades: int = 0,
    n_rebalances: int = 0,
) -> dict[str, Any]:
    v = np.asarray(values, dtype=float)
    r = returns_from_values(v)
    notes: list[str] = []
    if len(r) < MIN_OBS:
        notes.append(f"Only {len(r)} daily observations; ratio metrics require at least {MIN_OBS}.")
    out: dict[str, Any] = {
        "n_days": int(len(r)),
        "cumulative_return": float(v[-1] / v[0] - 1.0) if len(v) >= 2 and v[0] > 0 else None,
        "annualized_return": annualized_return(v),
        "annualized_volatility": annualized_vol(r),
        "sharpe": sharpe(r, rf_annual),
        "sortino": sortino(r, rf_annual),
        "max_drawdown": max_drawdown(v),
        "max_drawdown_duration_days": max_drawdown_duration(v),
        "win_rate": float(np.mean(r > 0)) if len(r) >= MIN_OBS else None,
        "n_trades": int(n_trades),
        "n_rebalances": int(n_rebalances),
        "final_value": float(v[-1]) if len(v) else None,
    }
    ar, mdd = out["annualized_return"], out["max_drawdown"]
    out["calmar"] = float(ar / abs(mdd)) if ar is not None and mdd is not None and mdd < -1e-9 else None
    if turnover is not None and len(turnover):
        t = np.asarray(turnover, dtype=float)
        out["total_turnover"] = float(t.sum())
        out["annualized_turnover"] = float(t.sum() / max(len(r), 1) * TRADING_DAYS)
    if costs is not None and len(costs):
        c = np.asarray(costs, dtype=float)
        out["total_costs"] = float(c.sum())
        out["costs_pct_of_avg_value"] = float(c.sum() / np.mean(v)) if np.mean(v) > 0 else None
        # paper 3.9.4: total costs paid as a share of gross (pre-cost) return; undefined when gross P&L <= 0
        gross = float(v[-1] - v[0] + c.sum()) if len(v) >= 2 else 0.0
        out["costs_share_of_gross_return"] = float(c.sum() / gross) if gross > 0 else None
    if exposure is not None and len(exposure):
        out["avg_exposure"] = float(np.mean(exposure))
    if cash_weight is not None and len(cash_weight):
        out["avg_cash_weight"] = float(np.mean(cash_weight))
    if benchmark_values is not None and len(benchmark_values) == len(v):
        b = np.asarray(benchmark_values, dtype=float)
        rb = returns_from_values(b)
        out["benchmark_cumulative_return"] = float(b[-1] / b[0] - 1.0) if b[0] > 0 else None
        if out["cumulative_return"] is not None and out["benchmark_cumulative_return"] is not None:
            out["excess_return"] = out["cumulative_return"] - out["benchmark_cumulative_return"]
        if len(r) >= MIN_OBS:
            active = r - rb
            te = active.std(ddof=1) * math.sqrt(TRADING_DAYS)
            out["tracking_error"] = float(te)
            out["information_ratio"] = float(active.mean() * TRADING_DAYS / te) if te > 1e-12 else None
    out["notes"] = notes
    return out
