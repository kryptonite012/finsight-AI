# Verification report

Environment used for verification: Linux container, Python 3.12.3, Node 22, CPU only (no CUDA), PostgreSQL 16
server binaries, no Docker daemon, and **outbound access to market/news/model hosts blocked** (Yahoo Finance,
Hugging Face, RSS publishers and SEC returned proxy 403s).

## Commands executed

| Check | Result |
|---|---|
| `ruff check app tests` | pass |
| `mypy` (typed core modules) | pass, no issues in 16 files |
| `pytest` (backend) | **62 passed**: 40 unit tests (costs, gate, constraints, simulator, reward, metrics, statistics, cleaning, claims, evidence, aggregation, security) + 22 API integration tests through the real job runner |
| `alembic upgrade head → downgrade base → upgrade head` | pass on SQLite **and PostgreSQL 16** |
| `npm run typecheck` | pass |
| `npm test` (Vitest) | **20 passed** |
| `npm run build` | pass |
| `npm run e2e` (Playwright, real backend + worker + Vite) | **1 passed**: the full 14-step workflow (register → dashboard → data sources → upload → clean → audit report → analyse news → evidence/sentiment → paper portfolio + order → baseline backtest → metrics → PDF report → reload persistence) |
| Browser tour of all 18 app pages in dark and light themes | no console errors, no crashes, no 5xx; mobile width (390 px) has no horizontal overflow |
| `scripts/seed_demo_data.py` | pass (~20 s): 11,297 synthetic bars, 303 articles, 207 evidence documents, demo accounts, registry, synthetic-label model |
| `scripts/run_evaluation.py credibility / backtest` | pass, JSON results written |
| `scripts/import_market_data.py` | ran; failed honestly with the provider's 403 network error (no data fabricated) |
| `docker compose` | **not run**: no Docker daemon in the environment (YAML validated) |

## Definition of done

| Item | Status | Evidence / note |
|---|---|---|
| Frontend starts successfully | ✅ Passed | Vite dev server + production build |
| Backend starts successfully | ✅ Passed | uvicorn, `/health`, `/ready` |
| Database migrations run successfully | ✅ Passed | SQLite and PostgreSQL 16, up/down/up |
| User authentication works | ✅ Passed | register/login/refresh rotation/reuse detection/logout/password change/dev reset (tests + E2E) |
| Protected endpoints enforce authorization | ✅ Passed | 401 without token; cross-user 404 tests for portfolios, backtests, datasets, cleaning jobs, articles, symbols; role checks |
| Demo mode works without paid credentials | ✅ Passed | entire E2E runs offline on synthetic data |
| External provider availability reported honestly | ✅ Passed | unconfigured/down states with real errors; circuit breaker test |
| Historical data importable or uploadable | ✅ Passed (upload) / ⚠️ Blocked (live import) | CSV upload + import to private namespace tested; yfinance/Alpha Vantage adapters tested with mocks only, since the network is blocked here |
| CSV cleaning produces a real audit report | ✅ Passed | API test + E2E download |
| News analysis separates credibility from sentiment | ✅ Passed | separate models, tables, UI panels; test asserts negative + verified items exist |
| Evidence links and provenance preserved | ✅ Passed | claim-evidence matches with snippets/URLs/timestamps; first-seen/as-of stored |
| Exposure gate implemented and tested | ✅ Passed | unit tests (formula, clipping, simplex, no-news), backtest gate series, sensitivity analysis |
| Paper portfolios persist across reloads | ✅ Passed | E2E reload check |
| Trading costs included in simulated execution | ✅ Passed | itemised charges on every trade; costs inside RL reward (test) |
| At least one baseline backtest runs end to end | ✅ Passed | API test + E2E + CLI |
| PPO and DQN present | ✅ Passed | trained in tests (DQN 600 steps) and smoke runs (PPO + DQN across 3 folds); research-scale training is resource-dependent |
| Metrics computed from actual experiment outputs | ✅ Passed | metrics from persisted simulated series |
| Research targets not presented as achieved | ✅ Passed | all four "Not evaluated"; synthetic results excluded (test asserts) |
| Long-running tasks don't block API requests | ✅ Passed | separate worker process; jobs claimed from DB |
| Reports can be exported | ✅ Passed | PDF/JSON/CSV (test checks `%PDF` header; E2E download) |
| Automated tests included and run | ✅ Passed | see table above |
| No critical buttons nonfunctional | ✅ Passed (best effort) | every page toured; actions wired to real endpoints |
| No essential pages are empty placeholders | ✅ Passed | 17 app pages + landing/auth |
| Windows + Linux/macOS setup instructions | ✅ Provided | `bootstrap.ps1` not executed (no Windows host); `bootstrap.sh` syntax-checked |
| No secrets committed | ✅ Passed | `.env` git-ignored; only placeholders in `.env.example` |
| No live trading enabled | ✅ Passed | no broker code exists; everything labelled simulated |
| Limitations and external dependencies documented | ✅ Passed | README §15, DATA_SOURCES, MODEL_CARD, EVALUATION |

## Not verified / remaining work

1. Real market and news ingestion against live providers (network blocked here; adapters are covered by mocked tests).
2. FinBERT inference (model download blocked here; the lexicon fallback was used and is labelled).
3. Docker image builds and `docker compose up` (no Docker daemon).
4. `bootstrap.ps1` on Windows.
5. Research targets: require FakeNewsNet, a reviewed Indian misinformation dataset and real-data walk-forward runs.
6. Email delivery for alerts and password reset (not configured; shown as skipped).
