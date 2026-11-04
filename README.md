# FinSight AI

**An Intelligent Financial Data Pipeline with Fake-News Filtering and Reinforcement Learning-Based Portfolio Management.**

FinSight AI is a full-stack research platform for Indian equities. It cleans financial data, checks news claims
against primary-source evidence, builds a credibility-weighted sentiment signal, and evaluates reinforcement-learning
portfolios under realistic Indian transaction costs, with every decision traceable and every result honestly
evaluated.

> **Research and education only.** Portfolios and orders are simulated. There is no brokerage connectivity, leverage,
> short selling or derivatives, and nothing here is investment advice. The bundled demo dataset is **synthetic** and is
> labelled as such everywhere.

**Put it online:** on Vercel (free), import this repository with the Root Directory left at the repository root,
add a Neon database under *Storage*, set `ADMIN_EMAILS` to your email, and deploy. `vercel.json` serves the website
from the CDN and runs the API as a Python function. Render (`render.yaml`), Hugging Face Spaces (needs PRO) and any
Docker host also work. Step-by-step instructions and free-plan limits are in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

**Apps:** FinSight installs as an app on Windows, macOS and Android, either straight from the browser
(*Install app*) or via the `.exe` / `.dmg` / `.apk` installers that the *Build apps* workflow publishes
(download buttons on the site's landing page).
See [docs/APPS.md](docs/APPS.md).

---

## 1. The research problem

1. Financial datasets contain missing values, bad ticks, duplicates, inconsistent timestamps and corporate-action jumps.
2. Financial news can be misleading, exaggerated or fabricated, and positive sentiment is not evidence of truth.
3. Portfolio tools rarely combine verified information, realistic costs, adaptive decisions and auditable risk control.

**Design principle:** no unverified news-derived signal may directly influence the portfolio agent. Every decision is
traceable to the market data, news evidence, credibility assessment, sentiment features, portfolio state, model,
risk controls and costs available at decision time.

## 2. Features

| Area | What works |
|---|---|
| **Live Indian market** | every NSE (main board + SME) and BSE equity (~5,000, merged by ISIN), official end-of-day prices from the exchange bhavcopies, live (possibly delayed) intraday quotes and charts, 19 NIFTY/SENSEX/sectoral indices with a ticker strip, market status, breadth, sector heat-map, top movers, an all-stocks screener, a page per company with key statistics and company news. See [docs/LIVE_MARKET.md](docs/LIVE_MARKET.md) |
| **Paper trading at live prices** | market, LIMIT and stop-loss orders, automatic fills of resting orders by the worker, cancel, real Indian charges, live P&L; intraday price alerts |
| **Ingestion** | provider registry (demo, yfinance, Alpha Vantage, RSS, NewsAPI, Reddit API, SEC EDGAR; NSE/BSE/SEBI via authorised uploads), retries with backoff, circuit breaker, health, freshness, logs, manual/scheduled polling, historical import, first-seen provenance |
| **Data Quality Center** | CSV drag-and-drop, column mapping, configurable rules, raw/validated/cleaned copies, bad tick vs genuine move, missing sessions (never fabricated), OHLC repair, corporate-action adjustment, duplicates and near-duplicates, audit trail (flagged vs corrected), charts, downloads, history |
| **Credibility** | claim extraction, entity linking, point-in-time evidence retrieval, stance rules, separate classifier (heuristic baseline or calibrated logistic regression with linear SHAP), explicit statuses and uncertainty, analyst feedback with a review queue |
| **Sentiment** | FinBERT (when available) or a labelled lexicon fallback; credibility-weighted, recency-decayed, syndication-deduplicated aggregation with per-article contributions |
| **Portfolio** | paper portfolios, simulated orders with itemised STT, stamp duty, exchange, SEBI and GST charges (versioned schedules), holdings, realised/unrealised P&L, history, typed-confirmation reset |
| **RL & backtesting** | Gymnasium env, PPO (continuous weights) and DQN (discrete templates), external credibility gate, constraints, walk-forward with embargoes, 8 strategies + placebos, bootstrap CIs, Deflated Sharpe, paired tests, cost and threshold sensitivity, seed variability |
| **AI Decisions** | full decision trace (cutoff → proposal → gate → constraints → execution), evidence as known at the time, policy diagnostics, apply-to-paper-portfolio with confirmation |
| **Research** | model training and registry (provenance + lifecycle, approve/activate/rollback), experiment tracker with trial counts, reports (PDF/JSON/CSV) with honest research-target status |
| **Platform** | registration and login, rotating HttpOnly sessions, CSRF, roles, preferences, watchlists, alerts with delivery history, notifications, live job progress (SSE), audit logs, help center, automated help assistant and support desk, admin |
| **UI** | React + TypeScript terminal design, dark theme plus full light (brightness) theme, responsive with a mobile drawer, Ctrl/⌘+K symbol search, global date range, skeletons, empty and error states, CVD-validated chart palette |

## 3. Architecture

```mermaid
flowchart LR
  SPA[React SPA] -- REST + bearer --> API[FastAPI /api/v1]
  SPA -- SSE --> API
  API --> DB[(PostgreSQL / SQLite)]
  API -- enqueue --> DB
  W[Worker process] -- claim jobs --> DB
  W --> FS[(artifacts, uploads, reports)]
  W --> EXT[Market / news / filing providers]
  API -. optional .-> R[(Redis rate limits)]
```

Six layers: **ingestion → cleaning → credibility → credibility-weighted sentiment → RL decisions → evaluation &
explainability**. Data-flow and sequence diagrams are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## 4. Technology stack

* **Frontend**: React 18, TypeScript, Vite, Tailwind CSS, Radix UI primitives (shadcn-style components), Lucide,
  TanStack Query, React Router, TradingView Lightweight Charts, Recharts, React Hook Form + Zod, Sonner, Vitest,
  Testing Library, Playwright.
* **Backend**: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, PostgreSQL 16 / SQLite, optional Redis,
  durable DB-backed job queue + worker process, SSE, structured logging with redaction.
* **Data & ML**: pandas, NumPy, SciPy, scikit-learn, yfinance, feedparser, Hugging Face Transformers + PyTorch
  (FinBERT), Gymnasium, Stable-Baselines3 (PPO, DQN), fpdf2.
* **Tooling**: uv (`backend/uv.lock`), npm (`package-lock.json`), Ruff, mypy, pytest, GitHub Actions, Docker Compose.

> Substitutions: an internal experiment tracker replaces MLflow, and the durable DB queue replaces Celery/RQ so that
> the offline demo needs no broker. Both are documented in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## 5. Repository structure

```
backend/            FastAPI app (app/), Alembic migrations, pytest suite, pyproject + uv.lock
frontend/           React SPA (src/features/* pages, src/components, src/lib), Vitest tests, Playwright config
configs/            trading_costs.example.yaml, data_sources.example.yaml (copy to *.yaml to customise)
scripts/            bootstrap.sh / bootstrap.ps1, seed_demo_data.py, import_market_data.py, run_evaluation.py
ml/                 dataset notes + synthetic samples, evaluation configs, artifacts/ (git-ignored)
docs/               ARCHITECTURE, API, DATABASE, DATA_SOURCES, MODEL_CARD, EVALUATION, SECURITY, TROUBLESHOOTING, VERIFICATION_REPORT
tests/e2e/          Playwright end-to-end workflow
docker-compose.yml  Postgres + Redis + API + worker + nginx frontend
```

## 6. Prerequisites

Python 3.11–3.13 (3.12 recommended), Node.js 20+ (22 tested), [uv](https://docs.astral.sh/uv/), and optionally
Docker / PostgreSQL / Redis. About 6 GB of disk for the full RL stack (PyTorch); use `--no-rl` for a lighter install.
A GPU is optional: everything, including RL training at reduced budgets, runs on CPU.

## 7. Quick start (local, SQLite, offline demo)

**Linux / macOS**
```bash
scripts/bootstrap.sh            # creates .env, installs backend + frontend, migrates, seeds demo data
cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000     # terminal 1 (also spawns a worker process)
cd frontend && npm run dev                                            # terminal 2
```

**Windows (PowerShell)**
```powershell
.\scripts\bootstrap.ps1
cd backend; .\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
cd frontend; npm run dev
```

Open <http://127.0.0.1:5173>. Sign in with the development-only seed account **demo@finsight.example /
DemoPass123!** (analyst), or register: the first real account becomes admin. `support@finsight.example /
SupportPass123!` is a demo admin used for the support desk.

Manual equivalent of the bootstrap:
```bash
cp .env.example .env
cd backend && uv venv --python 3.12 .venv
uv pip install --index-strategy unsafe-best-match --extra-index-url https://download.pytorch.org/whl/cpu "torch>=2.5"   # optional CPU torch
uv pip install -r pyproject.toml --extra dev --extra providers --extra rl
.venv/bin/alembic upgrade head
cd .. && backend/.venv/bin/python scripts/seed_demo_data.py
cd frontend && npm install
```

## 8. Docker Compose (PostgreSQL + Redis + dedicated worker)

```bash
cp .env.example .env    # set JWT_SECRET to a long random value
docker compose up --build
docker compose exec backend python /app/scripts/seed_demo_data.py   # optional demo data
```
Open <http://localhost:8080>. nginx serves the SPA and proxies `/api` (including SSE) to the API.
The backend image installs CPU-only PyTorch; build with `--build-arg INSTALL_RL=0` to skip RL.

### 8b. Single-service image (public hosting)

The root `Dockerfile` builds the website and the API into one image. The API serves the SPA, so there is one URL
and no nginx. `scripts/start_backend.sh` runs migrations, optionally seeds the public demo, then starts uvicorn on
`$PORT`. `render.yaml` deploys it to Render together with a PostgreSQL database. See
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## 9. Environment variables

All settings are validated in `backend/app/core/config.py`; see [.env.example](.env.example) for the full,
commented list. Key variables:

| Variable | Default | Purpose |
|---|---|---|
| `APP_ENV` | `development` | `production` enforces a strong `JWT_SECRET`, `COOKIE_SECURE=true` and a dedicated worker (unless `ALLOW_EMBEDDED_WORKER_IN_PRODUCTION=true`) |
| `ADMIN_EMAILS` | empty | when set, only these emails become admins on registration (use on public deployments) |
| `SEED_DEMO_ON_START` | `false` | container start runs `seed_demo_data.py --public` (shared, low-privilege demo account) |
| `FRONTEND_DIST` | `frontend/dist` | when it contains a build, the API also serves the website |
| `DATABASE_URL` | SQLite in `backend/data/` | e.g. `postgresql+psycopg://user:pass@host:5432/finsight` |
| `REDIS_URL` | empty | optional shared rate limiting |
| `JWT_SECRET`, `ACCESS_TOKEN_MINUTES`, `REFRESH_TOKEN_DAYS`, `COOKIE_SECURE` | dev values | session security |
| `EMBEDDED_WORKER`, `WORKER_CONCURRENCY`, `SCHEDULER_ENABLED` | `true`, `2`, `false` | background processing |
| `CORS_ALLOWLIST`, `FRONTEND_ORIGIN` | localhost:5173 | allowed browser origins |
| `MAX_UPLOAD_MB`, `RATE_LIMIT_*`, `MAX_TRAINING_TIMESTEPS` | 20, 10/600, 200k | resource limits |
| `ALPHA_VANTAGE_API_KEY`, `NEWSAPI_KEY`, `REDDIT_CLIENT_ID/SECRET`, `SEC_EDGAR_USER_AGENT` | empty | optional providers |
| `SENTIMENT_BACKEND`, `ALLOW_MODEL_DOWNLOADS`, `INFERENCE_DEVICE` | `auto`, `false`, `auto` | FinBERT loading |

## 10. Database & migrations

```bash
cd backend
.venv/bin/alembic upgrade head          # migrate (automatic on startup in development)
.venv/bin/alembic downgrade base        # reset schema (development only)
```
To reset the local demo, delete `backend/data/` and re-run `python scripts/seed_demo_data.py`.
See [docs/DATABASE.md](docs/DATABASE.md).

## 11. Real providers

Configure keys in `.env` and feeds in `configs/data_sources.yaml`, then use **Data Sources → Test connection /
Import history / Poll now**, or the CLI:
```bash
backend/.venv/bin/python scripts/import_market_data.py --nifty50 --start 2018-01-01
```
Providers that are unavailable stay "unconfigured" or "down" with the actual error; nothing is simulated in their
place. See [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md).

## 12. Models, training and backtesting

* **FinBERT**: set `ALLOW_MODEL_DOWNLOADS=true` once (needs access to huggingface.co). Otherwise the labelled lexicon
  fallback is used and shown as such.
* **Credibility classifier**: Model Training → *Credibility classifier* → choose a labelled dataset. Activate an
  evaluated model (analyst/admin) to re-assess all news. The seed creates a model trained on *synthetic* labels but
  does not activate it.
* **RL**: Model Training → PPO/DQN (CPU budgets of 3k–30k steps are practical). Approve a model before using it in
  AI Decisions.
* **Paper protocol**: the presets `paper_baselines`, `ablation_grid_quick` / `ablation_grid` (A0–A8) and
  `paper_protocol` follow the research paper's settings (θ = 0.5, gate 0.4 / 0.8 / 0.3, MLP 256×256, median seed).
  The combined credibility model (Eq. 11) is trained from Credibility Lab → *Combined model & sources*. Section 4
  (Table 11, Table 12, Figs 5–7) is recomputed on the Reports page and by `scripts/paper_analysis.py`. Full map:
  [docs/PAPER_MAPPING.md](docs/PAPER_MAPPING.md).
* **Backtests**: Backtesting Lab → choose a preset (`Quick demo` ≈ 10 s; `RL small` a few minutes on CPU) →
  results stream live. CLI: `python scripts/run_evaluation.py backtest --config ml/evaluation/configs/demo_baselines.json`.

## 13. Testing

```bash
cd backend && .venv/bin/pytest            # unit + API integration tests (no network)
TEST_DATABASE_URL=postgresql+psycopg://user@host/empty_db .venv/bin/pytest   # same suite on PostgreSQL
cd backend && .venv/bin/ruff check app tests && .venv/bin/mypy
cd frontend && npm run typecheck && npm test && npm run build
# end-to-end: start backend (with worker) and frontend first, then
cd frontend && npm run e2e                # set PLAYWRIGHT_CHROMIUM_PATH to use a preinstalled Chromium
```

## 14. Security notes

Argon2 password hashing, 15-minute in-memory access tokens, rotating HttpOnly refresh cookies with reuse detection,
CSRF double-submit, rate limits and lockout, server-side ownership checks, upload validation, CSV
formula-injection protection, SSRF guard, secret redaction and audit logs. Details: [docs/SECURITY.md](docs/SECURITY.md).

## 15. Known limitations

* External providers (Yahoo, Hugging Face, RSS, SEC) could not be reached from the build environment, so
  real-data paths were verified with mocked HTTP only. Demo mode was verified end to end.
* The Nifty 50 list is a static snapshot (survivorship bias); historical membership is not bundled.
* NSE/BSE/SEBI evidence requires authorised data uploads; no scraping is performed.
* The credibility model in the demo is trained on synthetic labels. Real-world performance is unmeasured until a
  reviewed financial misinformation dataset exists.
* Stance detection is rule-based (an NLI hook exists but no NLI model is configured).
* Live-market paths (exchange files, Yahoo chart API, Google News RSS) are verified with parsers on fixtures in the
  published formats and mocked HTTP; the development sandbox cannot reach those hosts. Verify on first deployment
  (Data Sources → Test connection) and use the upload fallback if the exchanges block your host.
* Intraday quotes come from an unofficial source and may be delayed; for a paid product use licensed data
  (see the monetisation checklist in [docs/LIVE_MARKET.md](docs/LIVE_MARKET.md)).
* The market session clock needs the NSE holiday list loaded into `market_holidays` each year.
* Cost schedules model statutory charges as understood at the time of writing; verify them before reuse.
* Email delivery (alerts, password reset) is not configured, and the UI shows it as skipped.
* Docker images are defined but were not built in the development sandbox (no Docker daemon).

## 16. Research targets and evaluation

| Target | Status |
|---|---|
| ≥ 85 % accuracy on the FakeNewsNet setup | **Not evaluated**: dataset not obtained |
| Macro-F1 ≥ 0.80 on held-out Indian financial misinformation | **Not evaluated**: dataset does not exist yet |
| Out-of-sample net Sharpe > 1.0 | **Not evaluated**: no real-data run |
| ≥ 5 real datasets evaluated | **Not evaluated** |

The app computes these live and never counts synthetic results. Paper results that need the IFM dataset,
LIAR/FakeNewsNet, Financial PhraseBank, 2015–2025 NSE point-in-time data or GPU time are listed in
[docs/PAPER_MAPPING.md](docs/PAPER_MAPPING.md#not-reproducible-from-code-alone). Methodology: [docs/EVALUATION.md](docs/EVALUATION.md);
models: [docs/MODEL_CARD.md](docs/MODEL_CARD.md); verification status: [docs/VERIFICATION_REPORT.md](docs/VERIFICATION_REPORT.md).

## 17. Future extensions

Historical index membership; authorised NSE/BSE announcement feed; licensed real-time data feed; NLI-based stance model;
a reviewed Indian financial-misinformation dataset; email/webhook alert delivery; intraday (MIS) cost models; MLflow
export; hyper-parameter search with full trial accounting; multi-language news.

## License

MIT, see [LICENSE](LICENSE).
