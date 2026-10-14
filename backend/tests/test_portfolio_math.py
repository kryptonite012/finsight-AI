"""Unit tests: transaction costs, exposure gate, constraints, simulator, reward and metrics."""

from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pytest

from app.services.backtesting.metrics import compute_metrics, drawdown_series, max_drawdown, sharpe, sortino
from app.services.portfolio.constraints import ConstraintConfig, apply_constraints, turnover
from app.services.portfolio.costs import compute_charges, resolve_version
from app.services.portfolio.gate import CASH, GateConfig, apply_gate, gate_multiplier, portfolio_credibility
from app.services.portfolio.simulator import ExecutionSimulator, PricePanel


# ------------------------------------------------------------------ costs
def test_cost_version_selected_by_trade_date():
    assert resolve_version("in_equity_delivery", date(2023, 5, 1)).version == "in-eq-delivery-2020-07"
    assert resolve_version("in_equity_delivery", date(2025, 1, 2)).version == "in-eq-delivery-2024-10"


def test_buy_and_sell_charge_breakdown():
    v = 1_000_000.0
    buy = compute_charges("BUY", v, date(2025, 1, 2))
    sell = compute_charges("SELL", v, date(2025, 1, 2))
    assert buy.stt == pytest.approx(1000.0)  # 0.1% STT on delivery buy
    assert sell.stt == pytest.approx(1000.0)
    assert buy.stamp_duty == pytest.approx(150.0)  # 0.015% stamp duty on buy only
    assert sell.stamp_duty == 0.0
    assert buy.exchange_txn == pytest.approx(29.7)
    assert buy.sebi_fee == pytest.approx(1.0)
    assert buy.gst == pytest.approx(0.18 * (29.7 + 1.0))
    assert buy.total == pytest.approx(1000 + 150 + 29.7 + 1.0 + 0.18 * 30.7, abs=0.01)


def test_cost_multiplier_and_validation():
    base = compute_charges("BUY", 100000, date(2024, 12, 2))
    double = compute_charges("BUY", 100000, date(2024, 12, 2), multiplier=2.0)
    assert double.total == pytest.approx(2 * base.total, abs=0.02)
    assert compute_charges("BUY", 0, date(2024, 12, 2)).total == 0
    with pytest.raises(ValueError):
        compute_charges("SHORT", 100, date(2024, 1, 1))
    with pytest.raises(ValueError):
        compute_charges("BUY", -1, date(2024, 1, 1))
    with pytest.raises(ValueError):
        compute_charges("BUY", 1, date(2024, 1, 1), "no_such_schedule")


# ------------------------------------------------------------------ gate
def test_gate_formula_and_clipping():
    cfg = GateConfig(True, 0.4, 0.8, 0.2)
    assert gate_multiplier(0.8, cfg) == 1.0
    assert gate_multiplier(0.95, cfg) == 1.0
    assert gate_multiplier(0.6, cfg) == pytest.approx(0.5)
    assert gate_multiplier(0.4, cfg) == pytest.approx(0.2)  # floor at g_min
    assert gate_multiplier(0.0, cfg) == pytest.approx(0.2)
    assert gate_multiplier(0.1, GateConfig(False, 0.4, 0.8, 0.2)) == 1.0


def test_gate_shrinks_toward_cash_and_preserves_simplex():
    w = {"A": 0.5, "B": 0.3, CASH: 0.2}
    out, res = apply_gate(w, 0.6, GateConfig(True, 0.4, 0.8, 0.2))
    assert sum(out.values()) == pytest.approx(1.0)
    assert out["A"] == pytest.approx(0.25)
    assert out["B"] == pytest.approx(0.15)
    assert out[CASH] == pytest.approx(0.6)
    assert res.shifted_to_cash == pytest.approx(0.4)
    assert all(v >= 0 for v in out.values())


def test_gate_validation_errors():
    with pytest.raises(ValueError):
        GateConfig(True, 0.8, 0.4, 0.2).validate()
    with pytest.raises(ValueError):
        apply_gate({"A": 0.7, CASH: 0.2}, 0.5, GateConfig())
    with pytest.raises(ValueError):
        apply_gate({"A": 1.2, CASH: -0.2}, 0.5, GateConfig())
    with pytest.raises(ValueError):
        gate_multiplier(float("nan"), GateConfig())


def test_missing_news_is_not_a_misinformation_signal():
    # no confidence for any held asset -> c_no_news, which defaults to c_high => no shrinkage
    cbar = portfolio_credibility({"A": 0.5, "B": 0.5, CASH: 0.0}, {"A": None, "B": None}, c_no_news=0.75)
    assert cbar == 0.75
    assert gate_multiplier(cbar, GateConfig(True, 0.35, 0.75, 0.25)) == 1.0
    mixed = portfolio_credibility({"A": 0.5, "B": 0.5}, {"A": 0.15, "B": None}, c_no_news=0.75)
    assert mixed == pytest.approx(0.45)


# ------------------------------------------------------------------ constraints
def test_constraints_long_only_no_leverage_caps():
    out, applied = apply_constraints({"A": -0.2, "B": 0.9, "C": 0.6}, {}, ConstraintConfig(max_position_weight=0.5))
    names = {a["constraint"] for a in applied}
    assert {"long_only", "no_leverage", "max_position_weight"} <= names
    assert out["A"] == 0
    assert out["B"] <= 0.5 + 1e-12
    assert sum(out.values()) == pytest.approx(1.0)
    assert out[CASH] >= 0


def test_cash_reserve_and_exposure():
    out, applied = apply_constraints({"A": 0.5, "B": 0.5}, {}, ConstraintConfig(max_position_weight=1.0, cash_reserve=0.1))
    assert out[CASH] == pytest.approx(0.1)
    assert any(a["constraint"] == "max_exposure_or_cash_reserve" for a in applied)


def test_turnover_cap():
    prev = {"A": 1.0, CASH: 0.0}
    out, applied = apply_constraints({"B": 1.0}, prev, ConstraintConfig(max_position_weight=1.0, max_turnover=0.5))
    assert turnover({"A": 1.0, "B": 0.0, CASH: 0.0}, out) == pytest.approx(0.5, abs=1e-9)
    assert any(a["constraint"] == "max_turnover" for a in applied)


def test_nan_weights_rejected():
    out, applied = apply_constraints({"A": float("nan"), "B": 0.4}, {}, ConstraintConfig(max_position_weight=1.0))
    assert out["A"] == 0 and any(a["constraint"] == "invalid_value" for a in applied)


# ------------------------------------------------------------------ simulator
def _panel(n: int = 30, tickers=("A", "B")) -> PricePanel:
    dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(n)]
    close = np.vstack([np.linspace(100, 130, n), np.linspace(50, 40, n)]).T
    open_ = close * 0.99
    return PricePanel(dates, list(tickers), open_, close * 1.01, close * 0.98, close, np.full((n, 2), 1e5))


def test_execution_happens_at_next_open_with_costs():
    p = _panel()
    sim = ExecutionSimulator(p, 100_000, "in_equity_delivery", slippage_bps=10)
    res = sim.rebalance(0, np.array([0.5, 0.0]))
    t = res.trades[0]
    assert t.execution_date == p.dates[1]
    assert t.reference_price == pytest.approx(p.open[1, 0])  # next open, not today's close
    assert t.price == pytest.approx(p.open[1, 0] * 1.001, rel=1e-6)
    assert isinstance(t.quantity, int)
    assert sim.cash >= 0
    assert res.total_costs > 0
    v, _ = sim.value_at_close(1)
    assert v < 100_000 * 1.0 + sim.shares[0] * (p.close[1, 0] - t.price) + 1e-6


def test_no_negative_cash_and_sells_first():
    p = _panel()
    sim = ExecutionSimulator(p, 100_000, slippage_bps=0)
    sim.rebalance(0, np.array([0.99, 0.0]))
    assert sim.cash >= 0
    sim.rebalance(2, np.array([0.0, 0.99]))  # requires selling A to fund B
    assert sim.shares[0] == 0 and sim.shares[1] > 0 and sim.cash >= 0


def test_missing_open_is_not_filled():
    p = _panel()
    p.open[1, 1] = np.nan
    sim = ExecutionSimulator(p, 100_000)
    res = sim.rebalance(0, np.array([0.3, 0.3]))
    assert sim.shares[1] == 0
    assert any(s.get("ticker") == "B" for s in res.skipped)


def test_invalid_targets_raise():
    sim = ExecutionSimulator(_panel(), 1000)
    with pytest.raises(ValueError):
        sim.rebalance(0, np.array([0.8, 0.8]))
    with pytest.raises(ValueError):
        sim.rebalance(0, np.array([-0.1, 0.2]))


# ------------------------------------------------------------------ reward
def test_reward_matches_documented_formula():
    pytest.importorskip("gymnasium")
    from app.services.reinforcement_learning.env import EnvSpec, PortfolioEnv, obs_size

    p = _panel(40)
    feats = np.zeros((40, 2, 8))
    spec = EnvSpec(panel=p, feats_scaled=feats, feats_raw=feats, sentiment=np.zeros((40, 2)), confidence=np.full((40, 2), np.nan),
                   news_count=np.zeros((40, 2)), start=0, end=40, rebalance_every=5, initial_capital=100_000, gamma_dd=0.5,
                   random_start=False, constraints=ConstraintConfig(max_position_weight=1.0))
    env = PortfolioEnv(spec, discrete=True)
    obs, _ = env.reset(seed=1)
    assert obs.shape == (obs_size(2),)
    v0, _ = env.sim.value_at_close(env.t)
    peak0 = env.sim.peak_value
    obs, r, term, trunc, info = env.step(1)  # equal weight
    v1 = info["value"]
    dd0, dd1 = 1 - v0 / peak0, 1 - v1 / env.sim.peak_value
    expected = math.log(v1 / v0) - 0.5 * max(0.0, dd1 - dd0)
    assert r == pytest.approx(float(np.clip(expected, -1, 1)))
    assert info["costs"] > 0  # costs are inside the reward


# ------------------------------------------------------------------ metrics
def test_metrics_basic_and_edge_cases():
    v = np.array([100, 110, 99, 120, 108.0])
    dd = drawdown_series(v)
    assert dd.min() == pytest.approx(-0.1)
    assert max_drawdown(v) == pytest.approx(-0.1)
    assert sharpe(np.array([0.01] * 5)) is None  # insufficient observations
    assert sharpe(np.zeros(40)) is None  # zero volatility
    r = np.tile([0.01, -0.005], 20)
    s = sharpe(r)
    expected = r.mean() / r.std(ddof=1) * math.sqrt(252)
    assert s == pytest.approx(expected)
    assert sortino(r) is not None
    m = compute_metrics(np.cumprod(np.r_[1, 1 + r]) * 100, benchmark_values=np.linspace(100, 101, 41))
    assert m["n_days"] == 40 and m["tracking_error"] is not None and m["calmar"] is not None
    short = compute_metrics(np.array([100, 101.0]))
    assert short["sharpe"] is None and short["notes"]


def test_risk_free_rate_lowers_sharpe():
    r = np.random.default_rng(0).normal(0.001, 0.01, 300)
    assert sharpe(r, 0.065) < sharpe(r, 0.0)
