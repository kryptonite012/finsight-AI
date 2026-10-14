"""Walk-forward backtesting engine.

Folds (chronological, no overlap of information):
  [warmup][ train ][embargo][ val ][embargo][ test ] -> next fold shifts by ``test_days``
* Feature scaling is fitted on the fold's training rows only.
* RL policies are trained on train rows; among seeds the policy with the best *validation* Sharpe is used on
  the test window (selection rule disclosed; every seed's test result is also reported).
* Test windows of consecutive folds are concatenated into one continuous out-of-sample simulation with a
  single portfolio carried across folds; all strategies share the same days, capital and cost model.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from app.services.backtesting.data import FeatureScaler, ResearchData
from app.services.backtesting.metrics import compute_metrics, drawdown_series, max_drawdown, sharpe
from app.services.backtesting.statistics import (
    ann_return_from_returns,
    bootstrap_ci,
    deflated_sharpe_ratio,
    event_study,
    ledoit_wolf_sharpe_test,
    paired_sharpe_test,
)
from app.services.backtesting.strategies import (
    PLACEBO_SUFFIX,
    STRATEGY_CATALOG,
    RLStrategy,
    Strategy,
    build_strategy,
)
from app.services.portfolio.constraints import ConstraintConfig, apply_constraints
from app.services.portfolio.gate import CASH, GateConfig, apply_gate, portfolio_credibility
from app.services.portfolio.simulator import ExecutionSimulator

log = logging.getLogger(__name__)
WARMUP = 60

DEFAULT_CONFIG: dict[str, Any] = {
    "initial_capital": 1_000_000.0,
    "strategies": ["buy_and_hold", "equal_weight", "price_only", "rule_based"],
    "rebalance_every": 5,
    "train_days": 252,
    "val_days": 63,
    "test_days": 126,
    "embargo_days": 5,
    "max_folds": 4,
    "seeds": [7],
    "seed_selection": "median",  # paper 3.7: report the median seed (by validation Sharpe), never the best
    "dqn_actions": "paper",  # paper 3.7 five portfolio moves ("templates" = earlier action set)
    "timesteps": 15000,
    "gamma_dd": 0.5,
    "risk_free_rate": 0.065,
    "gate": {"enabled": True, "c_low": 0.4, "c_high": 0.8, "g_min": 0.3, "c_no_news": 0.75},  # paper Table 6
    "constraints": {"max_position_weight": 0.35, "max_exposure": 1.0, "cash_reserve": 0.0, "max_turnover": None},
    "costs": {"schedule": "in_equity_delivery", "slippage_bps": 5.0, "spread_bps": 0.0, "impact_eta": 0.0},
    "no_trade_band": 0.0,  # paper Algorithm 3: skip a rebalance when ||w - w_prev||_1 < delta
    "aggregation": {"half_life_days": 3.0, "window_days": 10.0, "theta": 0.5},
    "analyses": {"bootstrap": True, "placebo": True, "cost_sensitivity": True, "threshold_sensitivity": True},
    "rule_params": {"top_k": 3, "sentiment_weight": 1.0},
    "record_decisions": True,
}


def _friction(cfg: dict[str, Any]) -> dict[str, float]:
    c = cfg.get("costs", {})
    return {"spread_bps": float(c.get("spread_bps", 0.0)), "impact_eta": float(c.get("impact_eta", 0.0))}


def merge_config(user: dict[str, Any]) -> dict[str, Any]:
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULT_CONFIG.items()}
    for k, v in (user or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        elif v is not None:
            out[k] = v
    return out


@dataclass
class Fold:
    index: int
    train: tuple[int, int]
    val: tuple[int, int]
    test: tuple[int, int]


def make_folds(T: int, cfg: dict[str, Any], dates: list) -> list[Fold]:
    tr, va, te, em = int(cfg["train_days"]), int(cfg["val_days"]), int(cfg["test_days"]), int(cfg["embargo_days"])
    folds: list[Fold] = []
    s = WARMUP
    while len(folds) < int(cfg["max_folds"]):
        train = (s, s + tr)
        val = (train[1] + em, train[1] + em + va)
        test = (val[1] + em, min(val[1] + em + te, T - 1))
        if test[1] - test[0] < 20:
            break
        folds.append(Fold(len(folds), train, val, test))
        s += te
    return folds


@dataclass
class RunResult:
    key: str
    dates: list
    values: np.ndarray
    daily_return: np.ndarray
    drawdown: np.ndarray
    exposure: np.ndarray
    cash_weight: np.ndarray
    turnover: np.ndarray
    costs: np.ndarray
    gate: np.ndarray
    weights: list[dict[str, float]]
    trades: list[Any] = field(default_factory=list)
    decisions: list[dict[str, Any]] = field(default_factory=list)
    n_rebalances: int = 0
    n_trades: int = 0


class _Ctx:
    def __init__(self, data: ResearchData, sim: ExecutionSimulator, sentiments: dict[str, np.ndarray]):
        self.data = data
        self.sim = sim
        self._sent = sentiments
        self.t = 0
        self.last_turnover = 0.0
        self.peak = sim.initial_capital

    def sentiment(self, mode: str) -> np.ndarray:
        return self._sent[mode]

    def current_full_weights(self) -> np.ndarray:
        w = self.sim.weights_at_close(self.t)
        return np.concatenate([w, [max(0.0, 1 - w.sum())]])

    def current_drawdown(self) -> float:
        v, _ = self.sim.value_at_close(self.t)
        return 1 - v / self.peak if self.peak > 0 else 0.0


def simulate(
    strategy: Strategy, data: ResearchData, folds: list[Fold], cfg: dict[str, Any], sentiments: dict[str, np.ndarray],
    confidences: dict[str, np.ndarray], *, cost_multiplier: float = 1.0, gate_override: GateConfig | None = None,
    record: bool = False, should_cancel: Callable[[], bool] | None = None,
) -> RunResult:
    panel = data.panel
    tickers = panel.tickers
    gcfg_d = cfg["gate"]
    gcfg = gate_override or GateConfig(bool(gcfg_d["enabled"]), float(gcfg_d["c_low"]), float(gcfg_d["c_high"]), float(gcfg_d["g_min"]))
    ccfg = ConstraintConfig(**{k: v for k, v in cfg["constraints"].items() if k in ConstraintConfig.__dataclass_fields__})
    sim = ExecutionSimulator(panel, float(cfg["initial_capital"]), cfg["costs"]["schedule"], float(cfg["costs"]["slippage_bps"]),
                             cost_multiplier=cost_multiplier, record_trades=record, **_friction(cfg))
    ctx = _Ctx(data, sim, sentiments)
    conf = confidences.get(strategy.sentiment_mode if strategy.sentiment_mode in confidences else "weighted")
    c_no_news = float(gcfg_d.get("c_no_news", gcfg.c_high))
    every = int(strategy.rebalance_every or cfg["rebalance_every"])
    dates, vals, exp_, cashw, turn, costs, gates, wts = [], [], [], [], [], [], [], []
    decisions: list[dict[str, Any]] = []
    k = 0
    n_reb = 0
    pending_cost = pending_to = 0.0
    for fold in folds:
        strategy.start_fold(fold.index)
        for t in range(fold.test[0], fold.test[1]):
            if should_cancel and k % 50 == 0 and should_cancel():
                raise InterruptedError("cancelled")
            ctx.t = t
            v, _ = sim.value_at_close(t)
            ctx.peak = max(ctx.peak, v)
            w_now = sim.weights_at_close(t)
            dates.append(panel.dates[t])
            vals.append(v)
            exp_.append(float(w_now.sum()))
            cashw.append(float(max(0.0, 1 - w_now.sum())))
            costs.append(pending_cost)
            turn.append(pending_to)
            pending_cost = pending_to = 0.0
            wts.append({tk: round(float(x), 4) for tk, x in zip(tickers, w_now, strict=True) if x > 1e-4})
            g_val = None
            if k % every == 0 and t + 1 < len(panel.dates):
                prop = strategy.propose(t, ctx)
                if prop.weights is not None:
                    proposed = {tk: float(x) for tk, x in zip(tickers, prop.weights, strict=True)}
                    proposed[CASH] = max(0.0, 1.0 - sum(proposed.values()))
                    total = sum(proposed.values())
                    proposed = {kk: vv / total for kk, vv in proposed.items()}
                    asset_conf = {tk: (None if np.isnan(conf[t, j]) else float(conf[t, j])) for j, tk in enumerate(tickers)}
                    gate_info = None
                    gated = proposed
                    if strategy.uses_gate and gcfg.enabled:
                        cbar = portfolio_credibility(proposed, asset_conf, c_no_news)
                        gated, gr = apply_gate(proposed, cbar, gcfg)
                        gate_info = gr.as_dict()
                        g_val = gr.multiplier
                    prev = {tk: float(x) for tk, x in zip(tickers, w_now, strict=True)}
                    prev[CASH] = float(max(0.0, 1 - w_now.sum()))
                    executed, applied = apply_constraints({kk: vv for kk, vv in gated.items() if kk != CASH}, prev, ccfg)
                    target = np.array([executed.get(tk, 0.0) for tk in tickers])
                    band = float(cfg.get("no_trade_band", 0.0))
                    if band > 0 and float(np.abs(target - w_now).sum()) < band:
                        # Algorithm 3: skip trades too small to pay their own cost
                        applied = [*applied, {"constraint": "no_trade_band", "from": round(float(np.abs(target - w_now).sum()), 5), "to": band,
                                               "detail": "||w - w_prev||_1 below the no-trade band: rebalance skipped (Algorithm 3)"}]
                        target = w_now.copy()
                    res = sim.rebalance(t, target)
                    ctx.last_turnover = res.turnover
                    pending_cost, pending_to = res.total_costs, res.turnover
                    n_reb += 1
                    if record:
                        decisions.append({
                            "t": t, "date": panel.dates[t], "execution_date": panel.dates[t + 1], "fold": fold.index,
                            "previous": {kk: round(vv, 5) for kk, vv in prev.items() if vv > 1e-5},
                            "proposed": {kk: round(vv, 5) for kk, vv in proposed.items() if vv > 1e-5},
                            "gated": {kk: round(vv, 5) for kk, vv in gated.items() if vv > 1e-5},
                            "executed": {kk: round(vv, 5) for kk, vv in executed.items() if vv > 1e-5},
                            "gate": gate_info, "constraints": applied, "costs": res.total_costs, "turnover": res.turnover,
                            "skipped": res.skipped, "explanation": prop.explanation,
                            "asset_confidence": {kk: (None if vv is None else round(vv, 4)) for kk, vv in asset_conf.items()},
                            "asset_sentiment": {tk: round(float(ctx.sentiment(strategy.sentiment_mode if strategy.sentiment_mode != 'none' else 'weighted')[t, j]), 4)
                                                for j, tk in enumerate(tickers)},
                            "features": {tk: {n: (None if not np.isfinite(x) else round(float(x), 5)) for n, x in zip(
                                ["ret_1d", "ret_5d", "ret_20d", "vol_20d", "mom_60d", "ma50_gap", "volume_z20", "dd_60d"], data.features[t, j], strict=True)}
                                for j, tk in enumerate(tickers)},
                            "model_name": strategy.model_name, "model_version": strategy.model_version,
                        })
            gates.append(g_val)
            k += 1
    v = np.asarray(vals, dtype=float)
    r = np.concatenate([[0.0], v[1:] / v[:-1] - 1]) if len(v) else np.array([])
    return RunResult(strategy.key, dates, v, r, drawdown_series(v), np.asarray(exp_), np.asarray(cashw), np.asarray(turn),
                     np.asarray(costs), np.asarray([np.nan if g is None else g for g in gates], dtype=float), wts,
                     list(sim.trade_log), decisions, n_reb, sim.n_trades)


def select_seed(candidates: list[tuple[float, int, Any, Any]], rule: str) -> tuple[float, int, Any, Any]:
    """Pick the policy reported for a fold. ``median`` (paper default) takes the seed whose validation Sharpe is the
    (lower) median, so results are never the luckiest seed; ``best`` keeps the highest validation Sharpe."""
    ranked = sorted(candidates, key=lambda c: c[0])
    if rule == "best":
        return ranked[-1]
    return ranked[(len(ranked) - 1) // 2]


def _shuffle_sentiment(S: np.ndarray, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    out = S.copy()
    for j in range(S.shape[1]):
        out[:, j] = S[rng.permutation(S.shape[0]), j]
    return out


def run_walk_forward(
    data: ResearchData, cfg: dict[str, Any], *, progress: Callable[[float, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None, prior_trials: int = 0,
) -> dict[str, Any]:
    from app.services.reinforcement_learning.agents import rl_available

    p = progress or (lambda *_: None)
    T = len(data.panel.dates)
    folds = make_folds(T, cfg, data.panel.dates)
    if not folds:
        need = WARMUP + cfg["train_days"] + cfg["val_days"] + cfg["test_days"] + 2 * cfg["embargo_days"]
        raise ValueError(f"Date range too short for walk-forward evaluation: {T} trading days available, at least ~{need} required "
                         f"(warmup {WARMUP} + train + val + test + embargoes). Reduce window sizes or extend the range.")
    warnings: list[str] = list(data.warnings)
    seed0 = int(cfg["seeds"][0]) if cfg["seeds"] else 7
    sentiments = {**{m: data.sentiment[m] for m in data.sentiment},
                  "shuffled": _shuffle_sentiment(data.sentiment["weighted"], seed0 + 999), "none": np.zeros_like(data.sentiment["weighted"])}
    confidences = {**{m: data.confidence[m] for m in data.confidence},
                   "shuffled": _shuffle_sentiment(np.nan_to_num(data.confidence["weighted"], nan=-1), seed0 + 999),
                   "none": np.full_like(data.confidence["weighted"], np.nan)}  # A0: prices only, no credibility input
    confidences["shuffled"] = np.where(confidences["shuffled"] < 0, np.nan, confidences["shuffled"])

    requested = list(dict.fromkeys(cfg["strategies"]))
    unavailable: dict[str, str] = {}
    unknown = [s for s in requested if s not in STRATEGY_CATALOG]
    if unknown:
        raise ValueError(f"Unknown strategies: {unknown}")
    for s_key in list(requested):
        mode = STRATEGY_CATALOG[s_key].get("sentiment")
        if mode == "generic" and "generic" not in data.sentiment:
            unavailable[s_key] = ("needs a credibility model trained on LIAR or FakeNewsNet (registry key 'liar' or 'fakenewsnet'); "
                                  "train one in Model Training to run ablation A2")
            requested.remove(s_key)
    rl_needed = [s for s in requested if STRATEGY_CATALOG[s]["family"] == "rl"]
    ok_rl, why_rl = rl_available()
    if rl_needed and not ok_rl:
        for s in rl_needed:
            unavailable[s] = why_rl
        requested = [s for s in requested if s not in rl_needed]
        warnings.append(f"RL strategies not run: {why_rl}")
    analyses = cfg.get("analyses", {})
    if analyses.get("placebo"):
        if "rule_based" in requested:
            requested.append("rule_based" + PLACEBO_SUFFIX)
        if "ppo_credibility" in requested:
            requested.append("ppo_credibility" + PLACEBO_SUFFIX)

    strategies = {k: build_strategy(k, cfg) for k in requested}
    fold_info: list[dict[str, Any]] = []
    seed_results: list[dict[str, Any]] = []
    trial_sharpes: list[float] = []

    # ------------------------------------------------------------------ RL training per fold
    rl_strats = [s for s in strategies.values() if isinstance(s, RLStrategy)]
    policy_keys = sorted({(s.algo, "weighted" if s.sentiment_mode == "shuffled" else s.sentiment_mode) for s in rl_strats})
    total_jobs = max(1, len(folds) * len(policy_keys) * len(cfg["seeds"]))
    done = 0
    for fold in folds:
        scaler = FeatureScaler().fit(data.features[fold.train[0]: fold.train[1]])
        scaled = scaler.transform(data.features)
        fi = {"fold": fold.index, "train": [str(data.panel.dates[fold.train[0]]), str(data.panel.dates[fold.train[1] - 1])],
              "val": [str(data.panel.dates[fold.val[0]]), str(data.panel.dates[fold.val[1] - 1])],
              "test": [str(data.panel.dates[fold.test[0]]), str(data.panel.dates[fold.test[1] - 1])],
              "embargo_days": cfg["embargo_days"], "scaler": "fitted on train rows only", "selected": {}}
        for algo, mode in policy_keys:
            best = None
            candidates: list[tuple[float, int, Any, Any]] = []
            for seed in cfg["seeds"]:
                if should_cancel and should_cancel():
                    raise InterruptedError("cancelled")
                model, meta, val_sharpe, test_sharpe, spec_test = _train_and_score(
                    algo, mode, data, scaled, fold, cfg, int(seed), sentiments, confidences, should_cancel,
                    lambda frac, msg, _d=done, _f=fold.index: p(0.05 + 0.6 * (_d + frac) / total_jobs, f"fold {_f}: {msg}"))
                done += 1
                seed_results.append({"fold": fold.index, "algo": algo, "sentiment": mode, "seed": int(seed), "val_sharpe": val_sharpe,
                                     "test_sharpe_standalone": test_sharpe, "train_seconds": meta["train_seconds"], "episodes": meta["episodes"],
                                     "final_episode_rewards": meta["curves"]["episode_reward"][-5:]})
                if test_sharpe is not None:
                    trial_sharpes.append(test_sharpe)
                score = -1e9 if val_sharpe is None else val_sharpe
                candidates.append((score, int(seed), model, spec_test))
            best = select_seed(candidates, str(cfg.get("seed_selection", "median")))
            fi["selected"][f"{algo}/{mode}"] = {
                "seed": best[1], "val_sharpe": None if best[0] == -1e9 else best[0],
                "rule": "median validation Sharpe among seeds (paper 3.7: never the best seed)"
                if cfg.get("seed_selection", "median") == "median" else "highest validation Sharpe among seeds",
                "seeds": [{"seed": c[1], "val_sharpe": None if c[0] == -1e9 else c[0]} for c in candidates]}
            for s in rl_strats:
                smode = "weighted" if s.sentiment_mode == "shuffled" else s.sentiment_mode
                if s.algo == algo and smode == mode:
                    best[2]._finsight_version = f"{algo}-{mode}-fold{fold.index}-seed{best[1]}"
                    s.models[fold.index] = best[2]
                    spec = best[3]
                    if s.sentiment_mode == "shuffled":
                        from dataclasses import replace

                        spec = replace(spec, sentiment=sentiments["shuffled"], confidence=confidences["shuffled"])
                    s.specs[fold.index] = spec
        fold_info.append(fi)

    # ------------------------------------------------------------------ out-of-sample simulation
    runs: dict[str, RunResult] = {}
    n_s = len(strategies)
    for i, (key, strat) in enumerate(strategies.items()):
        p(0.65 + 0.15 * i / n_s, f"simulating {key}")
        runs[key] = simulate(strat, data, folds, cfg, sentiments, confidences, record=True, should_cancel=should_cancel)

    first = next(iter(runs.values()))
    t_idx = [data.panel.dates.index(d) for d in first.dates]
    bench_vals = data.benchmark[t_idx] / data.benchmark[t_idx[0]] * float(cfg["initial_capital"])
    rf = float(cfg["risk_free_rate"])

    metrics: dict[str, dict[str, Any]] = {}
    for key, rr in runs.items():
        m = compute_metrics(rr.values, rf_annual=rf, benchmark_values=bench_vals, turnover=rr.turnover, costs=rr.costs,
                            exposure=rr.exposure, cash_weight=rr.cash_weight, n_trades=rr.n_trades, n_rebalances=rr.n_rebalances)
        rets = rr.daily_return[1:]
        if analyses.get("bootstrap", True):
            m["ci"] = {
                "sharpe": bootstrap_ci(rets, lambda x: sharpe(x, rf), seed=seed0),
                "annualized_return": bootstrap_ci(rets, ann_return_from_returns, seed=seed0),
                "max_drawdown": bootstrap_ci(rets, lambda x: max_drawdown(np.cumprod(1 + x)), seed=seed0),
            }
        metrics[key] = m
        if m["sharpe"] is not None and not key.endswith(PLACEBO_SUFFIX):
            trial_sharpes.append(m["sharpe"])
    p(0.82, "statistical analysis")
    n_trials = len(trial_sharpes) + prior_trials
    stats: dict[str, Any] = {"n_trials": n_trials, "prior_trials_in_experiment": prior_trials,
                             "trial_policy": "All strategies and every RL seed evaluated in this run count as trials for the DSR.",
                             "dsr": {}, "paired": {}, "seed_variability": seed_results}
    for key, rr in runs.items():
        stats["dsr"][key] = deflated_sharpe_ratio(rr.daily_return[1:], trial_sharpes, n_trials)
    base_key = "equal_weight" if "equal_weight" in runs else None
    pairs = []
    if base_key:
        pairs += [(k, base_key) for k in runs if k != base_key and not k.endswith(PLACEBO_SUFFIX)]
    # ablation-grid comparisons (paper Table 8) and the placebo / baseline checks
    for a, b in [("ppo_credibility", "ppo_unfiltered"), ("ppo_credibility", "ppo_no_gate"), ("ppo_no_gate", "ppo_hard"),
                 ("ppo_hard", "ppo_text"), ("ppo_text", "ppo_generic"), ("ppo_generic", "ppo_unfiltered"),
                 ("ppo_unfiltered", "ppo_prices"), ("dqn_credibility", "ppo_credibility"),
                 ("rule_based", "rule_based_no_gate"), ("ppo_credibility", "min_variance"),
                 ("rule_based", "rule_based" + PLACEBO_SUFFIX), ("ppo_credibility", "ppo_credibility" + PLACEBO_SUFFIX),
                 ("rule_based", "price_only")]:
        if a in runs and b in runs and (a, b) not in pairs:
            pairs.append((a, b))
    for a, b in pairs:
        ra, rb = runs[a].daily_return[1:], runs[b].daily_return[1:]
        stats["paired"][f"{a} vs {b}"] = paired_sharpe_test(ra, rb, rf_annual=rf, seed=seed0) | {
            "ledoit_wolf": ledoit_wolf_sharpe_test(ra, rb, rf_annual=rf)}
    # event study (paper 3.9.7, RQ5): gated vs ungated around documented misinformation episodes
    stats["event_study"] = {}
    for gated_key, ungated_key in (("ppo_credibility", "ppo_no_gate"), ("rule_based", "rule_based_no_gate")):
        if gated_key in runs and ungated_key in runs:
            stats["event_study"][f"{gated_key} vs {ungated_key}"] = event_study(
                runs[gated_key].dates, runs[gated_key].values, runs[ungated_key].values, data.events)
    if data.generic_model:
        stats["generic_filter_model"] = data.generic_model

    sens: dict[str, Any] = {}
    if analyses.get("cost_sensitivity"):
        p(0.88, "cost sensitivity")
        sens["cost_multiplier"] = []
        for key in [k for k in ("equal_weight", "rule_based", "price_only", "ppo_credibility", "dqn_credibility") if k in strategies]:
            for mult in (0.0, 0.5, 1.0, 2.0, 3.0):
                strategies[key] = build_strategy(key, cfg) if not isinstance(strategies[key], RLStrategy) else strategies[key]
                rr = simulate(strategies[key], data, folds, cfg, sentiments, confidences, cost_multiplier=mult)
                sens["cost_multiplier"].append({"strategy": key, "multiplier": mult, "sharpe": sharpe(rr.daily_return[1:], rf),
                                                "cumulative_return": float(rr.values[-1] / rr.values[0] - 1), "total_costs": float(rr.costs.sum())})
    if analyses.get("threshold_sensitivity"):
        p(0.94, "credibility threshold sensitivity")
        sens["gate_threshold"] = []
        g = cfg["gate"]
        for key in [k for k in ("rule_based", "ppo_credibility", "dqn_credibility") if k in strategies]:
            for c_low in (0.2, 0.3, 0.35, 0.45, 0.55):
                c_high = max(c_low + 0.2, float(g["c_high"]))
                strategies[key] = build_strategy(key, cfg) if not isinstance(strategies[key], RLStrategy) else strategies[key]
                rr = simulate(strategies[key], data, folds, cfg, sentiments, confidences,
                              gate_override=GateConfig(True, c_low, min(c_high, 1.0), float(g["g_min"])))
                sens["gate_threshold"].append({"strategy": key, "c_low": c_low, "c_high": min(c_high, 1.0),
                                               "sharpe": sharpe(rr.daily_return[1:], rf), "avg_exposure": float(np.mean(rr.exposure)),
                                               "cumulative_return": float(rr.values[-1] / rr.values[0] - 1)})
    stats["sensitivity"] = sens

    p(0.98, "assembling results")
    labels = {k: (STRATEGY_CATALOG.get(k.removesuffix(PLACEBO_SUFFIX), {}).get("label", k)
                  + (" [placebo: shuffled news]" if k.endswith(PLACEBO_SUFFIX) else "")) for k in runs}
    return {
        "folds": fold_info,
        "runs": runs,
        "metrics": metrics,
        "statistics": stats,
        "benchmark": {"name": data.benchmark_name, "values": bench_vals.tolist(), "metrics": compute_metrics(bench_vals, rf_annual=rf)},
        "labels": labels,
        "unavailable": unavailable,
        "warnings": warnings,
        "test_period": [str(first.dates[0]), str(first.dates[-1])],
    }


def _eval_policy(model: Any, algo: str, spec: Any, data: ResearchData, rng_rows: tuple[int, int], cfg: dict[str, Any], gate: bool,
                 confidences: np.ndarray) -> float | None:
    from app.services.reinforcement_learning.env import (
        build_obs,
        softmax_weights,
        template_weights,
        to_constrained,
    )

    sim = ExecutionSimulator(data.panel, float(cfg["initial_capital"]), cfg["costs"]["schedule"], float(cfg["costs"]["slippage_bps"]),
                             record_trades=False, **_friction(cfg))
    vals = []
    peak = sim.initial_capital
    last_to = 0.0
    every = int(cfg["rebalance_every"])
    g = cfg["gate"]
    gcfg = GateConfig(True, float(g["c_low"]), float(g["c_high"]), float(g["g_min"]))
    for k, t in enumerate(range(rng_rows[0], rng_rows[1])):
        v, _ = sim.value_at_close(t)
        peak = max(peak, v)
        vals.append(v)
        if k % every == 0 and t + 1 < len(data.panel.dates):
            w = sim.weights_at_close(t)
            full = np.concatenate([w, [max(0.0, 1 - w.sum())]])
            obs = build_obs(spec, t, full, 1 - v / peak, last_to)
            a, _ = model.predict(obs, deterministic=True)
            aw = template_weights(int(a), spec, t, full) if algo == "dqn" else softmax_weights(np.asarray(a))[:-1]
            if gate:
                prop = {tk: float(x) for tk, x in zip(data.panel.tickers, aw, strict=True)}
                prop[CASH] = max(0.0, 1 - sum(prop.values()))
                conf = {tk: (None if np.isnan(confidences[t, j]) else float(confidences[t, j])) for j, tk in enumerate(data.panel.tickers)}
                gated, _ = apply_gate(prop, portfolio_credibility(prop, conf, float(g.get("c_no_news", 0.75))), gcfg)
                aw = np.array([gated[tk] for tk in data.panel.tickers])
            target, _ = to_constrained(aw, full, data.panel.tickers, spec.constraints)
            last_to = sim.rebalance(t, target).turnover
    v = np.asarray(vals)
    return sharpe(v[1:] / v[:-1] - 1, float(cfg["risk_free_rate"])) if len(v) > 2 else None


def _train_and_score(algo: str, mode: str, data: ResearchData, scaled: np.ndarray, fold: Fold, cfg: dict[str, Any], seed: int,
                     sentiments: dict[str, np.ndarray], confidences: dict[str, np.ndarray], should_cancel: Any,
                     progress: Callable[[float, str], None]) -> tuple[Any, dict[str, Any], float | None, float | None, Any]:
    from app.services.reinforcement_learning.agents import train_agent
    from app.services.reinforcement_learning.env import EnvSpec, PortfolioEnv

    ccfg = ConstraintConfig(**{k: v for k, v in cfg["constraints"].items() if k in ConstraintConfig.__dataclass_fields__})
    common = dict(panel=data.panel, feats_scaled=scaled, feats_raw=data.features, sentiment=sentiments[mode], confidence=confidences[mode],
                  news_count=data.news_count, rebalance_every=int(cfg["rebalance_every"]), initial_capital=float(cfg["initial_capital"]),
                  cost_schedule=cfg["costs"]["schedule"], slippage_bps=float(cfg["costs"]["slippage_bps"]), gamma_dd=float(cfg["gamma_dd"]),
                  c_no_news=float(cfg["gate"].get("c_no_news", 0.75)), constraints=ccfg,
                  dqn_actions=str(cfg.get("dqn_actions", "paper")), **_friction(cfg))
    train_spec = EnvSpec(start=fold.train[0], end=fold.train[1], random_start=True, **common)
    env = PortfolioEnv(train_spec, discrete=(algo == "dqn"), seed=seed)
    model, meta = train_agent(algo, env, timesteps=int(cfg["timesteps"]), seed=seed, hyperparams=cfg.get("hyperparams"),
                              progress=progress, should_cancel=should_cancel)
    spec_eval = EnvSpec(start=fold.val[0], end=fold.test[1], random_start=False, **common)
    gate_on = bool(cfg["gate"]["enabled"])
    val_sharpe = _eval_policy(model, algo, spec_eval, data, fold.val, cfg, False, confidences[mode])
    test_sharpe = _eval_policy(model, algo, spec_eval, data, fold.test, cfg, gate_on and mode == "weighted", confidences[mode])
    return model, meta, val_sharpe, test_sharpe, spec_eval
