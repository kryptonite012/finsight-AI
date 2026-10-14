# Evaluation methodology

## Leakage controls

* **Market data**: features at day *t* use closes/volumes ≤ *t* (backward rolling windows).
* **News**: an article counts at cutoff *t* (15:30 IST) only if `first_seen_at ≤ cutoff`, and only through the
  latest credibility assessment with `as_of ≤ cutoff`.
* **Execution**: decisions after the close of *t* execute at the **open of t+1** with slippage; no fill uses a
  price unknown at decision time. Symbols without a valid open are not traded.
* **Scaling**: the feature scaler is fitted on each fold's training rows only.
* **Model selection**: RL seeds are compared on the validation window; the test window is untouched.

## Walk-forward design

```
[warm-up 60d][ train ][embargo][ val ][embargo][ test ]  → next fold shifts by test_days
```
Defaults: train 252, validation 63, test 126, embargo 5 trading days, rebalance every 5 days. Test windows are
concatenated into one continuous out-of-sample simulation (one portfolio carried across folds). Every strategy
uses the same days, capital, constraints and cost model.

## Strategies compared

| Key | Description |
|---|---|
| `buy_and_hold` | equal weight at the first decision, never rebalanced |
| `equal_weight` | 1/N, rebalanced every 21 sessions |
| `min_variance` | Ledoit–Wolf minimum variance, long-only, rebalanced every 21 sessions |
| `price_only` | top-k 60-day momentum with price above 50-day MA |
| `rule_based` | z(momentum) + 3·β·S, top-k positive scores, with gate |
| `rule_based_no_gate` | the same rule with the gate disabled |
| `ppo_prices` | **A0** PPO on prices only (no news inputs) |
| `ppo_unfiltered` | **A1** PPO with unfiltered sentiment, no gate |
| `ppo_generic` | **A2** PPO with sentiment filtered by a generic (LIAR/FakeNewsNet) model; *unavailable* until one is registered |
| `ppo_text` | **A3** PPO with sentiment weighted by the text model only |
| `ppo_hard` | **A4** PPO with a hard θ filter but no c_k weighting |
| `ppo_no_gate` | **A5** full credibility signal, gate disabled |
| `ppo_credibility` | **A6** full pipeline: Eq. 1 credibility-weighted sentiment + Eq. 5 gate |
| `dqn_credibility` | **A8** DQN with the paper's five discrete moves + gate |

A7 (A6 with generic cleaning) is run by cleaning the dataset with `mode="generic"` first. Presets
`paper_baselines`, `ablation_grid_quick`, `ablation_grid` and `paper_protocol` are listed by `GET /rl/configurations` and in the Backtesting Lab.
RL results use the **median-Sharpe seed** (`seed_selection="median"`), not the best. Optional frictions: half-spread
`spread_bps`, square-root impact `impact_eta` (Eq. 17) and a no-trade band `no_trade_band` (Algorithm 3).
| `*_placebo` | the same policy with news sentiment shuffled across dates |

## Metrics (`backend/app/services/backtesting/metrics.py`)

252 trading days per year; daily risk-free rate r_f = (1+rf)^(1/252) − 1, default rf = 6.5 % p.a. (configurable;
approximate INR short rate — document the value you use).
Cumulative / annualised return, annualised volatility, Sharpe, Sortino, maximum drawdown and its duration,
Calmar, daily win rate, trades, turnover (one-way), total costs and costs as % of average value, excess return,
tracking error and information ratio vs the benchmark, average exposure and cash. Ratio metrics return `null`
with fewer than 20 observations or zero volatility.

## Statistical validity (`statistics.py`)

* **Stationary bootstrap** (Politis–Romano, mean block 5 days, 1,000 resamples) 95 % CIs for Sharpe,
  annualised return and maximum drawdown.
* **Paired comparisons** on identical days: bootstrap CI of the Sharpe difference, one-sided bootstrap p-value and
  a paired t-test on daily return differences.
* **Deflated Sharpe Ratio** (Bailey & López de Prado 2014). Trials = every strategy and every RL seed in the run
  plus prior trials recorded on the experiment.
* **Ledoit–Wolf HAC test** of the Sharpe difference for each ablation pair (paper §3.9).
* **Event study (RQ5)**: mean cumulative excess return of gated vs ungated policies from 5 sessions before to
  20 after each contradicted claim (`stats.event_study`).
* **Placebo**: date-shuffled news for rule-based and PPO policies.
* **Sensitivity**: transaction-cost multipliers (0, 0.5, 1, 2, 3×) and gate thresholds (c_low 0.2–0.55) with
  policies held fixed; seed-to-seed variability table for RL.

## Paper Section 4 reproduction

`GET /research/paper-analysis` (and the Reports page) recomputes Table 11, Proposition 1, Table 12 and Figs 5–7 from
code. Results are stylised simulations, not market results. See `docs/PAPER_MAPPING.md`.

## Reproducibility

Backtests persist config, seed, code version (git SHA, `-dirty` if modified), folds, warnings, logs and all series.
CLI: `python scripts/run_evaluation.py backtest --config ml/evaluation/configs/demo_baselines.json`.

## Research targets — current status

| Target | Status | Missing dependency |
|---|---|---|
| ≥ 85 % accuracy, FakeNewsNet setup | **Not evaluated** | FakeNewsNet must be obtained under its terms and evaluated (`registry_key=fakenewsnet`) |
| Macro-F1 ≥ 0.80, held-out Indian financial misinformation | **Not evaluated** | No reviewed labelled dataset exists yet |
| Out-of-sample net Sharpe > 1.0 (full pipeline, real data) | **Not evaluated** | No real-data walk-forward run (provider network access required) |
| ≥ 5 real financial datasets evaluated | **Not evaluated** | Real datasets must be imported/evaluated |

The application computes these live (`GET /research/targets`); synthetic results never count.

### What the demo run shows (synthetic, mechanics only)

A 3-fold baseline run on the demo data (seed 7, test period Jul 2022 – Dec 2023) gave out-of-sample Sharpe ≈ 0.69
(buy & hold), 0.63 (equal weight), 0.87 (price-only), 0.94 (rule-based with credibility-weighted sentiment) and
0.86 (rule-based placebo). Bootstrap CIs overlap widely (e.g. rule-based [−0.5, 2.4]) and the paired difference vs
equal weight is not significant (one-sided p ≈ 0.27). With a small CPU budget (4k timesteps) the PPO/DQN policies
under-performed the rule-based baseline. These numbers are reported to illustrate the evaluation outputs, not as findings.
