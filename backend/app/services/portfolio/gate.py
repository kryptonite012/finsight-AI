"""Credibility-driven exposure gate (external to the policy, auditable, independently tested).

    g_t = clip((c_bar_t - c_low) / (c_high - c_low), g_min, 1)
    w_exec = g_t * w_policy + (1 - g_t) * w_cash

where ``w_cash`` is the all-cash allocation (1 on cash, 0 on every asset). Because ``w_policy``
and ``w_cash`` are both on the simplex, the convex combination is a valid long-only allocation.

``c_bar_t`` is the portfolio-relevant aggregate credibility confidence. When there is *no news*
for the relevant assets, callers pass ``c_no_news`` (default: ``c_high``) so that absence of news
is never treated as a misinformation signal.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

CASH = "CASH"


@dataclass(frozen=True)
class GateConfig:
    enabled: bool = True
    c_low: float = 0.4  # research paper Table 6: (c_lo, c_hi, g_min) = (0.4, 0.8, 0.3)
    c_high: float = 0.8
    g_min: float = 0.3

    def validate(self) -> None:
        for name in ("c_low", "c_high", "g_min"):
            v = getattr(self, name)
            if not (0.0 <= v <= 1.0) or math.isnan(v):
                raise ValueError(f"{name} must be within [0, 1]")
        if self.c_high <= self.c_low:
            raise ValueError("c_high must be strictly greater than c_low")


@dataclass(frozen=True)
class GateResult:
    enabled: bool
    c_bar: float
    multiplier: float
    c_low: float
    c_high: float
    g_min: float
    shifted_to_cash: float  # weight moved from assets to cash by the gate

    def as_dict(self) -> dict[str, float | bool]:
        return asdict(self)


def gate_multiplier(c_bar: float, cfg: GateConfig) -> float:
    cfg.validate()
    if not cfg.enabled:
        return 1.0
    if c_bar is None or math.isnan(c_bar):
        raise ValueError("c_bar must be a number; pass c_no_news explicitly when there is no news")
    raw = (c_bar - cfg.c_low) / (cfg.c_high - cfg.c_low)
    return float(min(1.0, max(cfg.g_min, raw)))


def apply_gate(policy_weights: dict[str, float], c_bar: float, cfg: GateConfig) -> tuple[dict[str, float], GateResult]:
    """Shrink a policy allocation toward cash. ``policy_weights`` must include ``CASH`` and sum to 1."""
    total = sum(policy_weights.values())
    if abs(total - 1.0) > 1e-6:
        raise ValueError(f"policy weights must sum to 1 (got {total:.6f})")
    if any(w < -1e-12 for w in policy_weights.values()):
        raise ValueError("policy weights must be non-negative (long-only)")
    g = gate_multiplier(c_bar, cfg)
    out: dict[str, float] = {}
    for k, w in policy_weights.items():
        cash_target = 1.0 if k == CASH else 0.0
        out[k] = g * w + (1.0 - g) * cash_target
    if CASH not in out:
        out[CASH] = 1.0 - g
    asset_before = sum(w for k, w in policy_weights.items() if k != CASH)
    asset_after = sum(w for k, w in out.items() if k != CASH)
    return out, GateResult(
        enabled=cfg.enabled,
        c_bar=float(c_bar),
        multiplier=g,
        c_low=cfg.c_low,
        c_high=cfg.c_high,
        g_min=cfg.g_min,
        shifted_to_cash=float(asset_before - asset_after),
    )


def portfolio_credibility(
    weights: dict[str, float], asset_confidence: dict[str, float | None], c_no_news: float
) -> float:
    """Exposure-weighted aggregate credibility confidence over assets in the proposed allocation.

    Assets with no eligible news contribute ``c_no_news`` (missing evidence is *not* a false-news signal).
    If the policy proposes no asset exposure, ``c_no_news`` is returned (the gate has nothing to shrink).
    """
    num = 0.0
    den = 0.0
    for k, w in weights.items():
        if k == CASH or w <= 0:
            continue
        c = asset_confidence.get(k)
        num += w * (c_no_news if c is None else float(c))
        den += w
    return c_no_news if den <= 0 else num / den
