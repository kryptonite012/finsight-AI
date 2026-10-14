"""RL / backtesting layer as specified in the research paper (Sections 3.7, 3.9, 4.1)."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest
from conftest import drain_jobs, register

from app.services.backtesting.engine import select_seed
from app.services.backtesting.statistics import event_study, ledoit_wolf_sharpe_test
from app.services.portfolio.simulator import ExecutionSimulator, PricePanel
from app.services.reinforcement_learning.env import DQN_ACTIONS, EnvSpec, template_weights

API = "/api/v1"


def _panel(n_days: int = 40, n: int = 4) -> PricePanel:
    dates = [date(2025, 1, 1) + timedelta(days=i) for i in range(n_days)]
    px = np.full((n_days, n), 100.0)
    return PricePanel(dates, [f"S{i}" for i in range(n)], px.copy(), px * 1.01, px * 0.99, px.copy(), np.full((n_days, n), 1e5))


def _spec(sent: list[float]) -> EnvSpec:
    p = _panel(n=len(sent))
    T, n = len(p.dates), len(sent)
    return EnvSpec(panel=p, feats_scaled=np.zeros((T, n, 8)), feats_raw=np.zeros((T, n, 8)), sentiment=np.tile(sent, (T, 1)),
                   confidence=np.full((T, n), np.nan), news_count=np.zeros((T, n)), start=0, end=T)


def test_dqn_uses_the_papers_five_moves():
    assert [a[0] for a in DQN_ACTIONS] == ["HOLD", "SHIFT_5PCT_TO_SENTIMENT", "REDUCE_EQUITY_10PCT", "INCREASE_EQUITY_10PCT", "EQUAL_WEIGHT"]
    spec = _spec([-0.8, 0.1, 0.2, 0.9])
    cur = np.array([0.2, 0.2, 0.2, 0.2, 0.2])  # 4 assets + cash
    act = {name: i for i, (name, _) in enumerate(DQN_ACTIONS)}
    assert np.allclose(template_weights(act["HOLD"], spec, 5, cur), cur[:4])
    shift = template_weights(act["SHIFT_5PCT_TO_SENTIMENT"], spec, 5, cur)
    assert shift[0] == pytest.approx(0.15) and shift[3] == pytest.approx(0.25) and shift.sum() == pytest.approx(0.8)
    assert template_weights(act["REDUCE_EQUITY_10PCT"], spec, 5, cur).sum() == pytest.approx(0.7)
    assert template_weights(act["INCREASE_EQUITY_10PCT"], spec, 5, cur).sum() == pytest.approx(0.9)
    assert np.allclose(template_weights(act["EQUAL_WEIGHT"], spec, 5, cur), 0.25)


def test_median_seed_is_reported_never_the_best():
    cands = [(1.5, 7, "m7", None), (0.2, 11, "m11", None), (0.9, 23, "m23", None), (-0.4, 31, "m31", None), (0.5, 47, "m47", None)]
    assert select_seed(cands, "median")[1] == 47  # sorted val Sharpe: -0.4, 0.2, 0.5, 0.9, 1.5
    assert select_seed(cands, "best")[1] == 7
    assert select_seed(cands[:2], "median")[1] == 11  # lower median for an even count


def test_eq17_spread_and_impact_raise_execution_cost():
    p = _panel()
    plain = ExecutionSimulator(p, 1_000_000)
    costly = ExecutionSimulator(p, 1_000_000, spread_bps=20, impact_eta=0.5)
    target = np.array([0.25, 0.25, 0.25, 0.25])
    plain.rebalance(25, target)
    costly.rebalance(25, target)
    v_plain, _ = plain.value_at_close(26)
    v_costly, _ = costly.value_at_close(26)
    assert v_costly < v_plain  # half spread + sqrt(value / ADV) impact are paid on top of statutory charges


def test_ledoit_wolf_test_detects_a_real_difference():
    rng = np.random.default_rng(0)
    common = rng.normal(0, 0.01, 1500)
    a = common + 0.0008 + rng.normal(0, 0.002, 1500)
    b = common + rng.normal(0, 0.002, 1500)
    res = ledoit_wolf_sharpe_test(a, b)
    assert res["available"] and res["sharpe_diff_daily"] > 0 and res["p_value_two_sided"] < 0.01
    c = common + rng.normal(0, 0.002, 1500)  # same distribution as b: no true Sharpe difference
    assert ledoit_wolf_sharpe_test(b, c)["p_value_two_sided"] > 0.05


def test_event_study_compares_gated_and_ungated_windows():
    dates = [date(2025, 1, 1) + timedelta(days=i) for i in range(60)]
    gated = np.linspace(100, 110, 60)
    ungated = gated.copy()
    ungated[20:30] *= np.linspace(1, 0.85, 10)  # the ungated book rides the pump-and-dump
    ungated[30:] *= 0.85
    res = event_study(dates, gated, ungated, [{"ticker": "X", "first_false": "2025-01-21", "correction": "2025-01-26"}])
    assert res["n_events"] == 1 and res["mean_drawdown_reduction"] > 0.1 and res["mean_return_diff"] > 0


def test_paper_baselines_and_event_study_in_a_backtest(client, demo_loaded):
    h = register(client)["headers"]
    cfg = {"strategies": ["equal_weight", "min_variance", "rule_based", "rule_based_no_gate"], "max_folds": 2,
           "no_trade_band": 0.02, "costs": {"spread_bps": 10, "impact_eta": 0.1}}
    r = client.post(f"{API}/backtests", headers=h, json={"name": "paper baselines", "config": cfg})
    assert r.status_code == 202, r.text
    drain_jobs()
    bt = client.get(f"{API}/backtests/{r.json()['resource_id']}", headers=h).json()
    assert bt["status"] == "succeeded", bt.get("summary")
    m = bt["summary"]["metrics"]
    assert {"equal_weight", "min_variance", "rule_based", "rule_based_no_gate"} <= set(m)
    assert "costs_share_of_gross_return" in m["equal_weight"]
    st = bt["statistics"]
    assert "ledoit_wolf" in st["paired"]["rule_based vs rule_based_no_gate"]
    es = st["event_study"]["rule_based vs rule_based_no_gate"]
    assert es["n_events"] > 0 and "mean_drawdown_reduction" in es  # synthetic contradicted announcements are events
    bad = client.post(f"{API}/backtests", headers=h, json={"name": "bad", "config": {"no_trade_band": 0.9}})
    assert bad.status_code == 422


def test_rl_ablation_rows_with_shapley_explanations(client, demo_loaded):
    pytest.importorskip("stable_baselines3")
    h = register(client)["headers"]
    cfg = {"strategies": ["ppo_prices", "ppo_hard", "ppo_generic", "dqn_credibility"], "max_folds": 1, "timesteps": 600, "seeds": [7, 11, 23],
           "analyses": {"bootstrap": False, "placebo": False, "cost_sensitivity": False, "threshold_sensitivity": False}}
    r = client.post(f"{API}/backtests", headers=h, json={"name": "ablation smoke", "config": cfg})
    assert r.status_code == 202, r.text
    drain_jobs()
    bid = r.json()["resource_id"]
    bt = client.get(f"{API}/backtests/{bid}", headers=h).json()
    assert bt["status"] == "succeeded", bt.get("logs")
    assert "ppo_generic" in bt["summary"].get("unavailable", {}) or "ppo_generic" in str(bt["warnings"]) or "ppo_generic" in str(bt["summary"])
    sel = bt["folds"][0]["selected"]["ppo/none"]
    assert len(sel["seeds"]) == 3 and "median" in sel["rule"]
    decs = client.get(f"{API}/decisions", headers=h, params={"backtest_id": bid, "page_size": 50}).json()["items"]
    did = next(d["id"] for d in decs if d["strategy"] == "dqn_credibility")
    full = client.get(f"{API}/decisions/{did}", headers=h).json()
    shap = full["explanation"]["shap_groups"]
    assert set(shap["group_importance"]) == {"price_features", "sentiment", "credibility", "previous_weights"}
    assert shap["efficiency_gap"] < 1e-6
    assert full["explanation"]["action"] in [a[0] for a in DQN_ACTIONS]
