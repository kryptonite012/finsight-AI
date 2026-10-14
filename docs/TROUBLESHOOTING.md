# Troubleshooting

| Symptom | Cause / fix |
|---|---|
| UI says "Cannot reach the FinSight API" | Backend not running on port 8000, or the Vite proxy target differs. Start `uvicorn app.main:app --port 8000` or set `VITE_BACKEND_URL`. |
| Jobs stay "Queued — waiting for a worker" | No worker running. In development keep `EMBEDDED_WORKER=true`; otherwise run `python -m app.workers.runner` in `backend/`. Orphaned jobs are marked failed after `JOB_HEARTBEAT_TIMEOUT_SECONDS`. |
| Sentiment shows "Lexicon fallback" | FinBERT weights are not cached. Set `ALLOW_MODEL_DOWNLOADS=true` (needs access to huggingface.co) and restart, or pre-download into `ml/model_cache`. |
| RL strategies "unavailable" | `torch`/`stable-baselines3` missing. Install with `uv pip install -r pyproject.toml --extra rl` (CPU wheels: `--extra-index-url https://download.pytorch.org/whl/cpu`). |
| yfinance import fails / "no rows" | Network or Yahoo throttling; the error is logged in Data Sources. Retry later; the circuit breaker re-closes after `open_minutes`. |
| "Date range too short for walk-forward evaluation" | Reduce train/val/test days or extend the range; the message states the required number of sessions. |
| Login keeps returning to the sign-in page | Refresh cookie blocked. Use the same host for UI and API (Vite proxy or nginx), not mixed `localhost`/`127.0.0.1`; set `COOKIE_SECURE=false` on plain HTTP. |
| 429 Too Many Requests | Rate limit reached; wait a minute or adjust `RATE_LIMIT_*`. |
| `database is locked` on SQLite | Heavy concurrent jobs on SQLite. Lower `WORKER_CONCURRENCY` or use PostgreSQL (`docker compose up`). |
| Fonts look different | Google Fonts unreachable; the UI falls back to system fonts automatically. |
| Reset everything | Stop processes, delete `backend/data/` and `ml/artifacts/*`, run `python scripts/seed_demo_data.py`. |

Every API error includes a `request_id`; search the server log for it.
