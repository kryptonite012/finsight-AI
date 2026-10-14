"""Deterministic allocation constraints. Every adjustment is recorded for auditability."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from app.services.portfolio.gate import CASH


@dataclass(frozen=True)
class ConstraintConfig:
    max_position_weight: float = 0.25
    max_exposure: float = 1.0
    cash_reserve: float = 0.0
    max_turnover: float | None = None  # one-way turnover per rebalance, e.g. 0.5

    def validate(self) -> None:
        if not 0 < self.max_position_weight <= 1:
            raise ValueError("max_position_weight must be in (0, 1]")
        if not 0 < self.max_exposure <= 1:
            raise ValueError("max_exposure must be in (0, 1] (no leverage)")
        if not 0 <= self.cash_reserve < 1:
            raise ValueError("cash_reserve must be in [0, 1)")
        if self.max_turnover is not None and not 0 < self.max_turnover <= 1:
            raise ValueError("max_turnover must be in (0, 1]")


def normalize_with_cash(weights: dict[str, float]) -> dict[str, float]:
    """Return weights over assets + CASH summing to 1, assuming asset weights are valid."""
    assets = {k: float(v) for k, v in weights.items() if k != CASH}
    s = sum(assets.values())
    out = dict(assets)
    out[CASH] = max(0.0, 1.0 - s)
    return out


def turnover(prev: dict[str, float], new: dict[str, float]) -> float:
    """One-way turnover: 0.5 * sum |w_new - w_prev| over assets and cash."""
    keys = set(prev) | set(new)
    return 0.5 * sum(abs(new.get(k, 0.0) - prev.get(k, 0.0)) for k in keys)


def apply_constraints(
    proposed: dict[str, float], prev: dict[str, float], cfg: ConstraintConfig
) -> tuple[dict[str, float], list[dict[str, Any]]]:
    """Map a proposed allocation to an executable one. Returns (weights incl. CASH, applied constraints)."""
    cfg.validate()
    applied: list[dict[str, Any]] = []
    w: dict[str, float] = {}
    for k, v in proposed.items():
        if k == CASH:
            continue
        x = float(v)
        if math.isnan(x) or math.isinf(x):
            applied.append({"constraint": "invalid_value", "asset": k, "from": str(v), "to": 0.0})
            x = 0.0
        if x < 0:
            applied.append({"constraint": "long_only", "asset": k, "from": x, "to": 0.0})
            x = 0.0
        w[k] = x

    total = sum(w.values())
    if total > 1.0 + 1e-9:
        applied.append({"constraint": "no_leverage", "from": total, "to": 1.0})
        w = {k: v / total for k, v in w.items()}

    for k, v in list(w.items()):
        if v > cfg.max_position_weight + 1e-12:
            applied.append({"constraint": "max_position_weight", "asset": k, "from": v, "to": cfg.max_position_weight})
            w[k] = cfg.max_position_weight

    cap = min(cfg.max_exposure, 1.0 - cfg.cash_reserve)
    total = sum(w.values())
    if total > cap + 1e-12:
        applied.append({"constraint": "max_exposure_or_cash_reserve", "from": total, "to": cap})
        w = {k: v * cap / total for k, v in w.items()}

    full = normalize_with_cash(w)
    if cfg.max_turnover is not None and prev:
        prev_full = normalize_with_cash({k: v for k, v in prev.items() if k != CASH})
        to = turnover(prev_full, full)
        if to > cfg.max_turnover + 1e-12:
            k_frac = cfg.max_turnover / to
            keys = set(prev_full) | set(full)
            blended = {k: prev_full.get(k, 0.0) + k_frac * (full.get(k, 0.0) - prev_full.get(k, 0.0)) for k in keys}
            assets = {k: max(0.0, v) for k, v in blended.items() if k != CASH}
            # convex blend of two feasible points stays feasible except where prev drifted above caps
            for k, v in assets.items():
                if v > cfg.max_position_weight:
                    assets[k] = cfg.max_position_weight
            applied.append({"constraint": "max_turnover", "from": to, "to": cfg.max_turnover})
            full = normalize_with_cash(assets)

    full = {k: (0.0 if abs(v) < 1e-12 else v) for k, v in full.items()}
    return full, applied
