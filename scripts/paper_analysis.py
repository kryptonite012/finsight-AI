#!/usr/bin/env python
"""Reproduce the analytical results of the research paper (Section 4) from the platform's own code.

    python scripts/paper_analysis.py                 # 300 paths x 1,500 days, as in the paper
    python scripts/paper_analysis.py --paths 50      # quicker check

Writes to ml/evaluation/results/paper/:
    results.json                         Table 11, Figure 5 data, Proposition 1, Table 12, Figure 7 data
    table11_costs.csv, table12_sharpe.csv
    figure5_cost_drag.svg, figure6_gating.svg, figure7_cost_sensitivity.svg

The simulation is the stylised model of Section 4.2 (fixed seed); its numbers are not market results.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.research.paper_analysis import figures, run_all  # noqa: E402

OUT = ROOT / "ml" / "evaluation" / "results" / "paper"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--paths", type=int, default=300)
    ap.add_argument("--days", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=20251014)
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args()
    res = run_all(a.paths, a.days, a.seed)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "results.json").write_text(json.dumps(asdict(res), indent=2), encoding="utf-8")
    with (a.out / "table11_costs.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["charge", "buy_rs", "sell_rs"])
        for r in res.cost_table["rows"]:
            w.writerow([r["charge"], r["buy"], r["sell"]])
        w.writerow(["Total", res.cost_table["buy_total"], res.cost_table["sell_total"]])
        w.writerow(["Round trip", res.cost_table["round_trip"], f'{res.cost_table["round_trip_pct"]}%'])
    g = res.gating
    with (a.out / "table12_sharpe.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["filter", *[f"f={f:.2f}" for f in g["f_values"]]])
        for name, by_f in g["net_sharpe"].items():
            w.writerow([name, *[f'{by_f[f"{f:.2f}"]["mean"]:.2f} ± {by_f[f"{f:.2f}"]["ci95_half_width"]:.2f}' for f in g["f_values"]]])
    for name, svg in figures(res).items():
        (a.out / name).write_text(svg, encoding="utf-8")
    ct = res.cost_table
    print(f"Table 11: round trip Rs {ct['round_trip']} ({ct['round_trip_pct']}%), buy {ct['kappa_buy_pct']}%, sell {ct['kappa_sell_pct']}%")
    print("Table 12 (net Sharpe, mean):")
    for name, by_f in g["net_sharpe"].items():
        print(f"  {name:28s}", "  ".join(f'{by_f[k]["mean"]:5.2f}' for k in ("0.00", "0.10", "0.20", "0.30")))
    print(f"Results written to {a.out}")


if __name__ == "__main__":
    main()
