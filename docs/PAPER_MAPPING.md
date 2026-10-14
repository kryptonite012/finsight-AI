# Research paper → code map

This file maps each part of *FinSight AI: Credibility-Aware Sentiment Signals for Reinforcement-Learning Portfolio
Management in Indian Equities* to the code that implements it. It also says plainly which results still need
external data or compute. Backend paths are relative to `backend/app/`.

## Implemented

| Paper | What it says | Where | Default |
|---|---|---|---|
| §3.2 L1, §3.3 time alignment | News after the 15:30 IST close counts for the next session; point-in-time joins | `core/timeutil.py` (`decision_cutoff`), `services/backtesting/data.py` | 15:30 IST |
| §3.3 Algorithm 1 (L2 cleaning) | Hampel flags; corporate-action adjustment; jumps within ±1 day of a company announcement are **explained**, flagged and kept, not repaired; missing sessions are untradeable, never filled | `services/cleaning/engine.py` (`_near_announcement`), `services/cleaning/service.py` (`announcement_dates_for` fills dates from evidence filings) | window ±1 day |
| H3 / ablation A7 generic cleaning | Mean imputation + z-score clipping | `CleaningConfig(mode="generic")`; the "Cleaning layer" select in the Data Quality Center | z = 3 |
| Eq. 1 aggregation | Items with c_k < θ are dropped; survivors are weighted by c_k; c̄ is computed over **all** items, including the rejected ones | `services/sentiment/aggregation.py` (`mode_weight`, `MODES`) | θ = 0.5 |
| Eq. 10 source reputation | Beta posterior q̂ = (α₀+g)/(α₀+β₀+g+b); prior strength K = 10; unknown sources start at Beta(2,2); outcomes are recorded point-in-time | `services/credibility/stacking.py` (`source_prior`, `source_posterior`, `record_outcome`, `record_analyst_label`), table `source_reputation_events` (migration `0004`) | K = 10 |
| Eq. 11 combined credibility | Logistic stacking of logit(text), V⁺, V⁻, logit(q̂) and context features, then isotonic calibration; 60/20/20 split by time | `stacking.py` (`train_stacker`, `Stacker`, `PRIOR_COEF`); `POST /credibility/stacker/train`; Credibility Lab → *Combined model & sources* | documented prior until trained |
| §3.4 context priors | Liquidity, small/micro cap, re-share burst | `stacking.py` (`context_features`) | — |
| §3.8 alerts | Bursts of low-credibility items about one stock (pump signature) | `services/credibility/clusters.py`; `GET /credibility/clusters`; alert type `misinformation_cluster` | 48 h, ≥ 3 items |
| §3.4 metrics | Macro-F1, recall/precision on misleading items, FPR, PR-AUC, ECE, time-to-correct-flag, FPR by market-cap band (§4.6 fairness) | `stacking.py` (`evaluate`, `time_to_correct_flag`), `classifier.py` (`pr_auc_not_credible`) | — |
| Eq. 5 exposure gate | g = 1 above c_hi, linear down to g_min at c_lo | `services/portfolio/gate.py`, engine `DEFAULT_CONFIG` | (0.4, 0.8, 0.3) |
| Eq. 7 reward | Log growth net of costs minus drawdown penalty | `services/reinforcement_learning/env.py` | — |
| Table 6 PPO / DQN | MLP 256×256; PPO clip 0.2, lr 3e-4; DQN lr 1e-4, buffer 1e5 | `agents.py`, preset `paper_protocol` in `api/v1/research.py` | — |
| §3.6 DQN moves | HOLD, SHIFT_5PCT_TO_SENTIMENT, REDUCE_EQUITY_10PCT, INCREASE_EQUITY_10PCT, EQUAL_WEIGHT | `env.py` (`DQN_ACTIONS`; the old templates remain as `DQN_TEMPLATE_ACTIONS` for older models) | `dqn_actions="paper"` |
| Eq. 17 execution | Statutory charges + half-spread + square-root impact η·σ·√(q/ADV) | `services/portfolio/simulator.py` (`friction`, `_adv`), engine `_friction` | spread 0, η 0 (opt-in) |
| Algorithm 3 no-trade band | Skip a rebalance when turnover < δ | `services/backtesting/engine.py` | δ = 0 (opt-in) |
| §3.7 baselines | Buy & hold, equal weight, minimum variance (Ledoit–Wolf), momentum, rule-based with and without the gate | `services/backtesting/strategies.py` (`MinVariance`, `rule_based_no_gate`) | monthly (21-session) rebalance for EW / min-var |
| §3.7 ablation grid A0–A8 | A0 `ppo_prices`, A1 `ppo_unfiltered`, A2 `ppo_generic`, A3 `ppo_text`, A4 `ppo_hard`, A5 `ppo_no_gate`, A6 `ppo_credibility`, A7 = A6 on a dataset cleaned with `mode="generic"`, A8 `dqn_credibility` | `api/v1/research.py` (`ABLATION_GRID`, presets `ablation_grid_quick`, `ablation_grid`) | — |
| §3.7 seed selection | Report the median-Sharpe seed, not the best | engine `select_seed` | `seed_selection="median"` |
| §3.9 statistics | Ledoit–Wolf HAC Sharpe-difference test; DSR; stationary bootstrap | `services/backtesting/statistics.py` (`ledoit_wolf_sharpe_test`) | — |
| RQ5 event study | Gated vs ungated returns around contradicted-claim events (−5 … +20 sessions) | `statistics.py` (`event_study`), `data.py` (`misinformation_events`); Backtest detail page | — |
| §3.9 explanations | Exact Shapley values over 4 feature groups (price, sentiment, credibility, portfolio state) | `strategies.py` (`group_shapley`); AI Decisions page | — |
| §4.1 Table 11 | ₹222.24 round trip on ₹1,00,000 (0.2222 %) | `services/research/paper_analysis.py` (`cost_table`); `GET /research/paper-analysis`; Reports page | exact |
| §4.2 Prop. 1, Figs 5–7, Table 12 | IC ratio under contamination; Monte-Carlo net Sharpe vs fake fraction f for no / weak / strong / oracle filters; cost sensitivity | `paper_analysis.py`; `python scripts/paper_analysis.py` writes `ml/evaluation/results/paper/` (JSON, CSV, SVG) | seed 20251014 |

Reproduce Section 4 offline:

```bash
cd backend && .venv/bin/python ../scripts/paper_analysis.py --paths 300
```

## Not reproducible from code alone

These results depend on data, licences or compute that cannot ship in the repository. The application reports
them as **not evaluated** (`GET /research/targets`) and never counts a synthetic run towards them.

| Paper result | What it needs |
|---|---|
| Credibility macro-F1 ≥ 0.80 on the Indian Financial Misinformation (IFM) set | The labelled IFM claims. Import them as labelled news, accept them in the review queue, then train the stacker with `data="real"` |
| Generic-filter arm A2 | A LIAR or FakeNewsNet model registered under `registry_key=liar` or `fakenewsnet`. Until then A2 is reported as *unavailable* |
| FinBERT fine-tuned on Financial PhraseBank | The PhraseBank licence and a GPU. The lexicon and pretrained fallbacks are labelled as such |
| NLI stance model | A configured NLI model. Stance is currently rule-based |
| 2015–2025 NSE walk-forward (net Sharpe > 1.0, H1–H4) | Point-in-time NSE prices, corporate actions and timestamped news for the period, plus GPU time for 5 seeds × A0–A8 |

The demo stacker's near-perfect scores come from synthetic labels. They show that the pipeline works and are not
evidence of real-world detection.
