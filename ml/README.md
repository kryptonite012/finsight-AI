# ml/

Research assets that live outside the application code.

| Path | Contents |
|---|---|
| `datasets/` | dataset notes and small **synthetic** samples (`samples/`) used by the demo and tests |
| `evaluation/configs/` | JSON backtest configurations for `scripts/run_evaluation.py` |
| `evaluation/results/` | JSON outputs of evaluation runs (git-ignored; regenerate with the CLI) |
| `artifacts/` | trained model artifacts written by the app (RL `model.zip` + `scaler.json` + `config.json`, credibility `.joblib`) — git-ignored |
| `model_cache/` | Hugging Face cache for FinBERT (git-ignored) |
| `credibility/`, `sentiment/`, `rl/`, `notebooks/` | space for research notes and notebooks; the implementations live in `backend/app/services/` |

Model implementations: `backend/app/services/credibility`, `sentiment`, `reinforcement_learning`, `backtesting`.
See `docs/MODEL_CARD.md` and `docs/EVALUATION.md`.
