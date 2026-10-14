"""The research paper's Section 4 results are reproduced by the platform's own code (cost engine + simulation)."""

from __future__ import annotations

import pytest

from app.services.research.paper_analysis import (
    SimConfig,
    cost_table,
    figures,
    filtered_fake_fraction,
    gating_simulation,
    ic_ratio,
    run_all,
)


def test_table11_matches_paper():
    t = cost_table()
    assert t["buy_total"] == pytest.approx(118.62, abs=0.01)
    assert t["sell_total"] == pytest.approx(103.62, abs=0.01)
    assert t["round_trip"] == pytest.approx(222.24, abs=0.01)
    assert t["kappa_buy_pct"] == pytest.approx(0.1186, abs=1e-4) and t["kappa_sell_pct"] == pytest.approx(0.1036, abs=1e-4)


def test_proposition_1_and_eq3():
    assert ic_ratio(0.2, 4.0) == pytest.approx(0.63, abs=0.01)  # "falls to about 63% of its clean value"
    fp = filtered_fake_fraction(0.2, 0.9, 0.05)
    assert fp == pytest.approx(0.026, abs=0.001)
    assert ic_ratio(fp, 4.08) == pytest.approx(0.94, abs=0.01)
    vals = [ic_ratio(f, 4.08) for f in (0.0, 0.1, 0.2, 0.3)]
    assert vals == sorted(vals, reverse=True)  # strictly decreasing in f


def test_gating_simulation_reproduces_table12_shape():
    g = gating_simulation(SimConfig(paths=120, days=1500), f_values=(0.0, 0.2))["net_sharpe"]
    none0, none20 = g["None"]["0.00"]["mean"], g["None"]["0.20"]["mean"]
    strong20, oracle20 = g["Strong (hard drop)"]["0.20"]["mean"], g["Oracle"]["0.20"]["mean"]
    assert none0 == pytest.approx(1.35, abs=0.12)
    assert none20 == pytest.approx(0.47, abs=0.12)
    assert strong20 == pytest.approx(1.05, abs=0.12)
    assert none20 < strong20 < oracle20  # findings 1 and 5
    assert g["Weak"]["0.00"]["mean"] < none0  # finding 2: a filter is not free on clean data
    assert g["Strong (soft, weight 0.15)"]["0.20"]["mean"] < strong20  # finding 4: hard drop beats down-weighting


def test_run_all_and_figures_small():
    res = run_all(paths=20, days=300)
    figs = figures(res)
    assert set(figs) == {"figure5_cost_drag.svg", "figure6_gating.svg", "figure7_cost_sensitivity.svg"}
    assert all(v.startswith("<svg") and v.endswith("</svg>") for v in figs.values())


def test_paper_analysis_endpoint(client):
    from conftest import register

    h = register(client)["headers"]
    r = client.get("/api/v1/research/paper-analysis", headers=h, params={"paths": 20})
    assert r.status_code == 200
    body = r.json()
    assert body["cost_table"]["round_trip"] == pytest.approx(222.24, abs=0.01) and "Stylised" in body["label"]
