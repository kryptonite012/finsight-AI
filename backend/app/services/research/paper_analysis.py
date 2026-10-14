"""Reproduces the analytical results of the FinSight AI research paper (Section 4), from code.

* Table 11  - itemised charges for a Rs 1,00,000 NSE delivery round trip, computed by the platform's own cost
              engine (``configs/trading_costs*.yaml``), so the paper and the simulator can never disagree.
* Figure 5  - annual cost drag versus turnover.
* Prop. 1   - information coefficient under contamination (Eq. 2) and the filtered fake fraction (Eq. 3).
* Table 12 / Figure 6 - Monte-Carlo study of credibility gating (Section 4.2.1 design, 300 paths per setting).
* Figure 7  - sensitivity of the net Sharpe ratio to round-trip cost at 15% contamination.

These are results of a *stylised* simulation, not market results (as the paper states). Every run records its
seed and parameters so the numbers are exactly reproducible.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

import numpy as np

from app.services.portfolio.costs import compute_charges

TRADING_DAYS = 252


# --------------------------------------------------------------------------------------- Table 11
def cost_table(notional: float = 100_000.0, on: date = date(2025, 6, 2), schedule: str = "in_equity_delivery") -> dict[str, Any]:
    buy = compute_charges("BUY", notional, on, schedule)
    sell = compute_charges("SELL", notional, on, schedule)
    rows = []
    for key, label in (("stt", "Securities Transaction Tax"), ("exchange_txn", "NSE transaction charge"),
                       ("sebi_fee", "SEBI turnover fee"), ("stamp_duty", "Stamp duty"), ("gst", "GST"),
                       ("brokerage", "Brokerage")):
        b, s = getattr(buy, key), getattr(sell, key)
        if b or s:
            rows.append({"charge": label, "buy": round(b, 2), "sell": round(s, 2)})
    round_trip = buy.total + sell.total
    return {"notional": notional, "schedule_version": buy.schedule_version, "rows": rows,
            "buy_total": buy.total, "sell_total": sell.total, "round_trip": round(round_trip, 2),
            "round_trip_pct": round(round_trip / notional * 100, 4),
            "kappa_buy_pct": round(buy.total / notional * 100, 4), "kappa_sell_pct": round(sell.total / notional * 100, 4)}


# --------------------------------------------------------------------------------------- Figure 5
def cost_drag(round_trip_pct: float, spreads_pct: tuple[float, ...] = (0.0, 0.10, 0.50), max_turnover: int = 50) -> dict[str, Any]:
    turnovers = list(range(0, max_turnover + 1))
    names = {0.0: "Statutory charges only", 0.10: "+ large-cap spread", 0.50: "+ mid-cap spread"}
    series = {f"{names.get(s, f'+ {s}% spread')} ({round_trip_pct + s:.3f}%)": [round(t * (round_trip_pct + s), 4) for t in turnovers]
              for s in spreads_pct}
    return {"turnover": turnovers, "annual_drag_pct": series,
            "examples": {"monthly_full_rebalance_12x": round(12 * round_trip_pct, 3),
                         "fortnightly_full_rebalance_25x": round(25 * round_trip_pct, 3),
                         "turnover_20x": round(20 * round_trip_pct, 3)}}


# --------------------------------------------------------------------------------------- Proposition 1
def ic_ratio(f: float, v: float, beta: float = 0.0035, sigma: float = 0.012) -> float:
    """IC(f)/IC(0) from Eq. (2)."""
    def ic(ff: float) -> float:
        return (1 - ff) * beta / math.sqrt((1 - ff + ff * v) * ((1 - ff) * beta**2 + sigma**2))
    return ic(f) / ic(0.0)


def filtered_fake_fraction(f: float, recall: float, fpr: float) -> float:
    """Eq. (3): share of fakes among items that survive a filter with recall R and false-positive rate phi."""
    kept_fake = f * (1 - recall)
    return kept_fake / (kept_fake + (1 - f) * (1 - fpr))


def proposition_1(v: float = 4.08) -> dict[str, Any]:
    f_prime = filtered_fake_fraction(0.2, 0.9, 0.05)
    return {"v": v, "ic_ratio_by_f": {f"{f:.2f}": round(ic_ratio(f, v), 4) for f in (0.0, 0.05, 0.1, 0.2, 0.3, 0.4)},
            "example": {"f": 0.2, "recall": 0.9, "fpr": 0.05, "f_prime": round(f_prime, 4),
                        "ic_ratio_unfiltered": round(ic_ratio(0.2, v), 4), "ic_ratio_filtered": round(ic_ratio(f_prime, v), 4)}}


# --------------------------------------------------------------------------------------- Section 4.2 simulation
@dataclass(frozen=True)
class SimConfig:
    days: int = 1500
    paths: int = 300
    news_prob: float = 0.35
    beta: float = 0.0035
    sigma: float = 0.012
    fake_low: float = 1.5
    fake_high: float = 2.5
    position_scale: float = 0.6
    cost_per_unit: float = 0.0011  # one side; 0.22% round trip as in Table 11
    seed: int = 20251014


@dataclass(frozen=True)
class FilterSpec:
    name: str
    recall: float | None  # None = no filter; "oracle" handled via oracle flag
    fpr: float = 0.0
    soft_weight: float | None = None  # keep flagged items at this weight instead of dropping
    oracle: bool = False


FILTERS = [
    FilterSpec("None", None),
    FilterSpec("Weak", 0.60, 0.15),
    FilterSpec("Strong (hard drop)", 0.90, 0.05),
    FilterSpec("Strong (soft, weight 0.15)", 0.90, 0.05, soft_weight=0.15),
    FilterSpec("Oracle", 1.0, 0.0, oracle=True),
]


def _draw(cfg: SimConfig, f: float, rng: np.random.Generator) -> dict[str, np.ndarray]:
    shape = (cfg.paths, cfg.days)
    has_news = rng.random(shape) < cfg.news_prob
    is_fake = has_news & (rng.random(shape) < f)
    genuine_s = rng.standard_normal(shape)
    fake_u = rng.choice([-1.0, 1.0], size=shape) * rng.uniform(cfg.fake_low, cfg.fake_high, size=shape)
    eps = rng.normal(0.0, cfg.sigma, size=shape)
    signal = np.where(is_fake, fake_u, np.where(has_news, genuine_s, 0.0))
    # Fakes displace genuine items: on a fake day the return carries no genuine information
    y = np.where(has_news & ~is_fake, cfg.beta * genuine_s, 0.0) + eps
    return {"has_news": has_news, "is_fake": is_fake, "signal": signal, "y": y, "u_flag": rng.random(shape)}


def _sharpe_paths(cfg: SimConfig, draw: dict[str, np.ndarray], flt: FilterSpec, cost_per_unit: float) -> np.ndarray:
    sig, fake, news, u = draw["signal"], draw["is_fake"], draw["has_news"], draw["u_flag"]
    if flt.recall is None:
        weight = np.ones_like(sig)
    else:
        flagged = np.where(fake, u < flt.recall, news & (u < flt.fpr))
        weight = np.where(flagged, 0.0 if flt.soft_weight is None else flt.soft_weight, 1.0)
    o = sig * weight
    pos = np.clip(cfg.position_scale * o, -1.0, 1.0)
    turn = np.abs(np.diff(pos, axis=1, prepend=0.0))
    net = pos * draw["y"] - cost_per_unit * turn
    sd = net.std(axis=1, ddof=1)
    return np.sqrt(TRADING_DAYS) * net.mean(axis=1) / np.where(sd > 0, sd, np.nan)


def _summ(x: np.ndarray) -> dict[str, float]:
    x = x[np.isfinite(x)]
    return {"mean": round(float(x.mean()), 4), "ci95_half_width": round(float(1.96 * x.std(ddof=1) / math.sqrt(len(x))), 4)}


def gating_simulation(cfg: SimConfig | None = None, f_values: tuple[float, ...] = (0.0, 0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35, 0.4)) -> dict[str, Any]:
    cfg = cfg or SimConfig()
    rng = np.random.default_rng(cfg.seed)
    table: dict[str, dict[str, dict[str, float]]] = {flt.name: {} for flt in FILTERS}
    for f in f_values:
        draw = _draw(cfg, f, rng)  # common random numbers across filters at each f
        for flt in FILTERS:
            table[flt.name][f"{f:.2f}"] = _summ(_sharpe_paths(cfg, draw, flt, cfg.cost_per_unit))
    return {"config": asdict(cfg), "filters": [asdict(x) for x in FILTERS], "f_values": list(f_values), "net_sharpe": table,
            "note": "Stylised single-asset model (paper Section 4.2). Not a market result."}


def cost_sensitivity(cfg: SimConfig | None = None, f: float = 0.15,
                     round_trip_pct: tuple[float, ...] = (0.0, 0.1, 0.2, 0.222, 0.3, 0.35, 0.4, 0.5, 0.6)) -> dict[str, Any]:
    cfg = cfg or SimConfig()
    rng = np.random.default_rng(cfg.seed + 7)
    draw = _draw(cfg, f, rng)
    out: dict[str, dict[str, dict[str, float]]] = {"None": {}, "Strong (hard drop)": {}}
    for rt in round_trip_pct:
        for flt in (FILTERS[0], FILTERS[2]):
            out[flt.name][f"{rt:.3f}"] = _summ(_sharpe_paths(cfg, draw, flt, rt / 100 / 2))
    return {"f": f, "round_trip_pct": list(round_trip_pct), "net_sharpe": out}


# --------------------------------------------------------------------------------------- all + SVG
@dataclass
class PaperResults:
    cost_table: dict[str, Any] = field(default_factory=dict)
    cost_drag: dict[str, Any] = field(default_factory=dict)
    proposition_1: dict[str, Any] = field(default_factory=dict)
    gating: dict[str, Any] = field(default_factory=dict)
    cost_sensitivity: dict[str, Any] = field(default_factory=dict)


def run_all(paths: int = 300, days: int = 1500, seed: int = 20251014) -> PaperResults:
    cfg = SimConfig(paths=paths, days=days, seed=seed)
    ct = cost_table()
    return PaperResults(ct, cost_drag(ct["round_trip_pct"]), proposition_1(), gating_simulation(cfg), cost_sensitivity(cfg))


PALETTE = ["#2a78d6", "#eb6834", "#1baf7a", "#6250d6", "#8b93a7"]


def svg_lines(title: str, xs: list[float], series: dict[str, list[float]], x_label: str, y_label: str,
              errors: dict[str, list[float]] | None = None, w: int = 720, h: int = 420) -> str:
    """Dependency-free SVG line chart (axes, gridlines, legend, optional 95% error bars)."""
    ml, mr, mt, mb = 70, 20, 40, 90
    all_y = [v for s in series.values() for v in s if v is not None and math.isfinite(v)]
    lo, hi = min(all_y + [0.0]), max(all_y)
    pad = (hi - lo) * 0.08 or 1
    lo, hi = lo - pad, hi + pad
    x0, x1 = min(xs), max(xs)

    def px(x: float) -> float:
        return ml + (x - x0) / ((x1 - x0) or 1) * (w - ml - mr)

    def py(y: float) -> float:
        return mt + (hi - y) / (hi - lo) * (h - mt - mb)

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" font-family="sans-serif" font-size="12">',
             '<rect width="100%" height="100%" fill="white"/>', f'<text x="{w / 2}" y="22" text-anchor="middle" font-size="14">{title}</text>']
    for i in range(6):
        yv = lo + (hi - lo) * i / 5
        parts.append(f'<line x1="{ml}" x2="{w - mr}" y1="{py(yv):.1f}" y2="{py(yv):.1f}" stroke="#e5e7eb"/>'
                     f'<text x="{ml - 8}" y="{py(yv) + 4:.1f}" text-anchor="end" fill="#555">{yv:.2f}</text>')
    for xv in xs[:: max(1, len(xs) // 10)]:
        parts.append(f'<text x="{px(xv):.1f}" y="{h - mb + 18}" text-anchor="middle" fill="#555">{xv:g}</text>')
    parts.append(f'<line x1="{ml}" x2="{w - mr}" y1="{py(0):.1f}" y2="{py(0):.1f}" stroke="#9ca3af" stroke-dasharray="4 3"/>')
    for i, (name, ys) in enumerate(series.items()):
        c = PALETTE[i % len(PALETTE)]
        pts = " ".join(f"{px(x):.1f},{py(y):.1f}" for x, y in zip(xs, ys, strict=False))
        parts.append(f'<polyline fill="none" stroke="{c}" stroke-width="2" points="{pts}"/>')
        for j, (x, y) in enumerate(zip(xs, ys, strict=False)):
            parts.append(f'<circle cx="{px(x):.1f}" cy="{py(y):.1f}" r="3" fill="{c}"/>')
            if errors and name in errors:
                e = errors[name][j]
                parts.append(f'<line x1="{px(x):.1f}" x2="{px(x):.1f}" y1="{py(y - e):.1f}" y2="{py(y + e):.1f}" stroke="{c}"/>')
        lx, ly = ml + (i % 3) * 210, h - 38 + (i // 3) * 16
        parts.append(f'<rect x="{lx}" y="{ly - 9}" width="12" height="3" fill="{c}"/><text x="{lx + 18}" y="{ly - 4}">{name}</text>')
    parts.append(f'<text x="{(ml + w - mr) / 2}" y="{h - mb + 36}" text-anchor="middle">{x_label}</text>')
    parts.append(f'<text transform="translate(16 {(mt + h - mb) / 2}) rotate(-90)" text-anchor="middle">{y_label}</text></svg>')
    return "".join(parts)


def figures(res: PaperResults) -> dict[str, str]:
    g = res.gating
    fs = [float(f) for f in g["f_values"]]
    keep = ["None", "Weak", "Strong (hard drop)", "Oracle"]
    fig6 = svg_lines("Figure 6: net Sharpe vs share of fabricated news (300 paths, 95% CI)", fs,
                     {k: [g["net_sharpe"][k][f"{f:.2f}"]["mean"] for f in fs] for k in keep},
                     "Share of news items that are fabricated, f", "Net annualised Sharpe",
                     {k: [g["net_sharpe"][k][f"{f:.2f}"]["ci95_half_width"] for f in fs] for k in keep})
    cs = res.cost_sensitivity
    rts = cs["round_trip_pct"]
    fig7 = svg_lines("Figure 7: net Sharpe vs round-trip cost at 15% contamination", rts,
                     {k: [cs["net_sharpe"][k][f"{r:.3f}"]["mean"] for r in rts] for k in cs["net_sharpe"]},
                     "Round-trip cost (%)", "Net annualised Sharpe")
    cd = res.cost_drag
    fig5 = svg_lines("Figure 5: annual cost drag vs turnover", cd["turnover"], cd["annual_drag_pct"],
                     "Annual turnover (round trips per year)", "Annual cost drag (%)")
    return {"figure5_cost_drag.svg": fig5, "figure6_gating.svg": fig6, "figure7_cost_sensitivity.svg": fig7}
