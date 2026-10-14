# Architecture

FinSight AI is a monorepo with a FastAPI backend, a separate worker process, a React SPA and a relational
database. All long-running work (cleaning, RL training, backtests, provider polling, news re-assessment) runs in
the worker, never inside API request handlers.

```mermaid
flowchart LR
  subgraph Browser
    SPA[React SPA<br/>TanStack Query · Router]
  end
  subgraph API["FastAPI (uvicorn)"]
    R[REST /api/v1] --> S[Services]
    SSE[SSE /events/stream]
  end
  subgraph Worker["Worker process (python -m app.workers.runner)"]
    Q[Job slots] --> H[Handlers]
    SCH[Scheduler: polling, alerts, stale-job recovery]
  end
  DB[(PostgreSQL / SQLite)]
  FS[(Filesystem:<br/>uploads, outputs,<br/>model artifacts)]
  RD[(Redis — optional:<br/>rate limits)]
  EXT[External providers:<br/>yfinance · Alpha Vantage · RSS ·<br/>NewsAPI · Reddit · SEC EDGAR]

  SPA -- "Bearer access token (memory)<br/>HttpOnly refresh cookie + CSRF" --> R
  SPA -- fetch stream --> SSE
  R --> DB
  S --> FS
  R --> RD
  R -- enqueue job --> DB
  Q -- atomic claim --> DB
  H --> DB
  H --> FS
  H --> EXT
  SSE -- poll app_events --> DB
```

## Six layers

```mermaid
flowchart TD
  L1["1 · Ingestion & provenance<br/>providers, first_seen_at, content hash, circuit breaker"] --> L2
  L2["2 · Cleaning<br/>raw → validated → cleaned + audit trail"] --> L3
  L3["3 · Credibility<br/>claims → evidence (as_of) → classifier → status"] --> L4
  L4["4 · Credibility-weighted sentiment<br/>S(i,t), c̄(i,t) at 15:30 IST cutoffs"] --> L5
  L5["5 · RL portfolio<br/>policy → gate → constraints → next-open execution with costs"] --> L6
  L6["6 · Evaluation & explainability<br/>walk-forward, CIs, DSR, placebo, decision traces"]
```

## End-to-end data flow for one decision

```mermaid
sequenceDiagram
  participant P as Provider / Demo generator
  participant I as Ingestion
  participant C as Credibility pipeline
  participant A as Aggregator
  participant E as Policy + Gate + Constraints
  participant X as Simulator
  P->>I: article (published_at), first seen at T0
  I->>I: content hash dedup, SimHash cluster, entity linking
  I->>C: process_article(T0)
  C->>C: assessment as_of=T0 (evidence first_seen ≤ T0)
  C-->>C: re-assessment as_of=T1 when new evidence arrives
  Note over A: decision cutoff t = 15:30 IST
  A->>A: articles with first_seen ≤ t, latest assessment with as_of ≤ t
  A->>E: S(i,t), c̄(i,t), features(close ≤ t)
  E->>E: proposal → g_t gate → constraints
  E->>X: target weights
  X->>X: execute at open t+1 (+slippage, itemised charges)
  X-->>E: valuation at close t+1 → reward / metrics
```

## Backend layout

| Path | Responsibility |
|---|---|
| `app/core` | settings (validated env), logging with redaction, error envelope, rate limiter, time zones, events/audit helpers |
| `app/db`, `app/models` | SQLAlchemy 2 models (48 tables), UTC-aware datetime type portable across SQLite/PostgreSQL |
| `app/security` | Argon2 hashing, JWT/opaque tokens, SSRF guard, CSV formula-injection protection, path traversal guard |
| `app/api/v1` | routers: auth, market, watchlists, news, credibility, datasets/cleaning, portfolios/decisions, research (RL, backtests, experiments, reports, jobs), system |
| `app/services/ingestion` | provider adapters, retries/backoff, circuit breaker, demo generator, Nifty 50 snapshot |
| `app/services/cleaning` | cleaning engine (pure pandas) + persistence service |
| `app/services/credibility` | text hashing/SimHash, claim extraction, evidence matching, classifier, pipeline, training |
| `app/services/sentiment` | FinBERT / lexicon models, credibility-weighted aggregation |
| `app/services/portfolio` | costs, gate, constraints, simulator, paper accounting, recommendations |
| `app/services/backtesting` | data assembly, strategies, walk-forward engine, metrics, statistics, persistence |
| `app/services/reinforcement_learning` | Gymnasium env, SB3 wrappers, standalone training |
| `app/services/reporting`, `support`, `alerts.py` | reports/PDF, help center + assistant, alert evaluation |
| `app/workers` | durable queue, handlers, runner (job slots + scheduler) |

## Design decisions

* **Durable DB-backed job queue** instead of Celery/RQ: works identically on SQLite and PostgreSQL, no broker
  required for the offline demo, atomic compare-and-set claims, cooperative cancellation, heartbeats and
  orphan recovery. Redis is optional and only used for cross-process rate limiting.
* **Embedded worker for development**: `EMBEDDED_WORKER=true` makes the API spawn the worker as a *separate OS
  process*; production (`APP_ENV=production`) refuses this and requires a dedicated worker.
* **SSE over fetch**: the browser reads `/events/stream` with an `Authorization` header (EventSource cannot send
  headers). Events are written by the worker to `app_events`; the stream resumes with `Last-Event-ID`.
* **Point-in-time assessments**: a credibility assessment stores `as_of` = the latest timestamp of any
  information it used. Backtests select per article the latest assessment with `as_of ≤ cutoff`.
* **External gate**: the RL policy is trained without the gate; the gate is applied at execution. This keeps
  it auditable and makes "gate disabled" a clean ablation of the same policy.
