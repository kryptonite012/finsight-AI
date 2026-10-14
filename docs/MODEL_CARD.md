# Model card

FinSight keeps **sentiment** (tone) and **credibility** (trustworthiness of claims) as separate models and outputs.
No model infers truth from sentiment.

## 1. Financial sentiment

| | |
|---|---|
| Primary | `ProsusAI/finbert` via Hugging Face Transformers — **pretrained, downloaded**, not fine-tuned by this project |
| Fallback | `finsight-lexicon` (`lexicon-1.0`): deterministic finance lexicon with negation handling; flagged `is_fallback=true` wherever shown |
| Loading | `SENTIMENT_BACKEND=auto` tries FinBERT from the local cache (`ALLOW_MODEL_DOWNLOADS=true` permits download) and falls back with the load error recorded |
| Output | p(positive), p(neutral), p(negative); polarity σ = p⁺ − p⁻ |
| Evaluation | Financial PhraseBank is registered but not bundled; no sentiment accuracy is claimed |

## 2. Credibility

**Pipeline**: claim extraction (rule-based types, normalised quantities: INR crore, USD million, %) → entity
linking (ticker/name aliases) → evidence retrieval (TF-IDF over documents of the linked company with
`first_seen_at ≤ as_of`) → stance (denial/clarification, numeric agreement ±10 %, polarity, 7-day proximity; an
optional NLI hook exists but no NLI model is configured) → classifier → status rules.

**Classifiers**

| Model | Provenance | Calibrated | Score shown |
|---|---|---|---|
| `credibility-heuristic` (`heuristic-1.0`) | hand-specified weights over 12 stylistic/provenance features | no | no 0–100 score; tentative status only |
| `credibility-logreg` | trained by this platform: TF-IDF (1–2 grams) + 12 engineered features → logistic regression (balanced), Platt-calibrated on a held-out split | yes | 0–100 = calibrated P(credible) |

Training splits: stratified train / calibration / test (default 64/16/20 %). The test split is used once.
Reported: accuracy, precision/recall, macro-F1, per-class F1, confusion matrix, FPR/FNR (misinformation as the
positive class), Brier score, ECE, reliability curve. Explanations are exact linear SHAP values in log-odds space
(coefficient × (x − E[x]) under feature independence) — descriptive, not causal.

**Status rules** (separate from the probability):

| Evidence | Rule |
|---|---|
| contradicted | `contradicted` |
| supported | `verified` (P ≥ 0.4) else `unverified` |
| conflicting | `unverified`, low confidence |
| insufficient / unavailable | `likely_credible` only if calibrated P ≥ 0.7; `suspect` if P ≤ 0.3; else `unverified` |

A missing filing is never treated as proof of falsity. The gate weight `c_k` is a documented **heuristic
confidence weight**, not a calibrated probability: supported 0.6+0.4P, contradicted 0.05+0.1P,
conflicting 0.2+0.3P, otherwise 0.15+0.7P.

**Bundled model in the demo**: `credibility-logreg` trained on *synthetic* template-generated labels (8 % label
noise). Synthetic test accuracy ≈ 0.92, macro-F1 ≈ 0.92, ECE ≈ 0.05. This shows the training pipeline works; it is
**not** evidence of real-world misinformation detection and is excluded from research targets. It is registered as
`evaluated` and **not activated** by default (the uncalibrated heuristic is active until an analyst activates a model).

**Known limitations**: English only; rule-based stance misses paraphrased contradictions; evidence coverage depends
on authorised announcement feeds; source-reputation priors are configured values, not judgements.

## 3. Portfolio policies (RL)

| | PPO | DQN |
|---|---|---|
| Library | Stable-Baselines3 (PyTorch), MLP 64×64 | Stable-Baselines3 DQN (target network), MLP 64×64 |
| Action space | Box(−3,3)^(N+1) → softmax over assets + cash | 7 documented portfolio templates (cash, equal weight, momentum top-3, sentiment top-3, half-equal, low-vol top-3, hold) |
| State | per asset: 8 scaled price/volume features + S(i,t) + c̄(i,t) + news intensity; weights, drawdown, last turnover | same |
| Reward | log(V_{t+h}/V_t) − γ_dd·max(0, ΔDD), net of all modelled costs, clipped to [−1, 1] | same |

Models trained here are labelled `trained_by_project` with artifact SHA-256, training window, seed, hardware and
curves. Lifecycle: registered → trained → evaluated → approved (→ retired); only approved RL models can generate
paper-portfolio decisions. Explanations: PPO action mean/std and critic value, DQN Q-values, and perturbation
sensitivity of the proposed weights (descriptive). SHAP is deliberately not shown for RL policies.
