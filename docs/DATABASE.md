# Database

SQLAlchemy 2 models in `backend/app/models/`, migrations in `backend/alembic/versions/`. The same schema runs on
**PostgreSQL 16** (production-style, used by `docker-compose.yml`) and **SQLite** (default for local development).
All timestamps use the `UTCDateTime` type: values must be timezone-aware, are stored in UTC and returned as aware
UTC datetimes on both engines. Indian-market decision cutoffs are computed in `Asia/Kolkata` (15:30 IST).

## Commands

```bash
cd backend
.venv/bin/alembic upgrade head                 # apply migrations (also done automatically in development)
.venv/bin/alembic downgrade base               # drop everything (development only)
.venv/bin/alembic revision --autogenerate -m "describe change"
DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/finsight .venv/bin/alembic upgrade head
```

Reset the local SQLite database: stop the app, delete `backend/data/finsight.db*`, then run
`python scripts/seed_demo_data.py` (re-creates schema, demo data and demo accounts).

## Tables (48)

| Domain | Tables |
|---|---|
| Users & workspace | `users`, `user_preferences`, `refresh_tokens` (hashed, family rotation), `password_reset_tokens`, `watchlists`, `watchlist_items` |
| Market | `symbols` (exchange-scoped; `USER-<id>` namespaces private uploads), `market_prices` (unique symbol+date+provider, provenance + quality flags), `corporate_actions`, `market_holidays` |
| Sources | `data_sources` (status, freshness, circuit breaker, failures), `data_source_logs` |
| News & credibility | `news_articles` (content hash unique, first_seen_at, provenance, SimHash cluster, `uploaded_by` for private submissions), `article_tickers`, `extracted_claims`, `evidence_documents`, `claim_evidence`, `credibility_assessments` (point-in-time `as_of`, separate quantities), `sentiment_assessments`, `sentiment_snapshots`, `analyst_feedback`, `saved_articles` |
| Data quality | `datasets` (sha256, storage path), `cleaning_jobs`, `cleaning_audit_records` (flagged vs corrected, original & corrected values) |
| Portfolio | `portfolios`, `holdings`, `simulated_orders`, `trades` (itemised charges + cost-schedule version), `portfolio_valuations`, `portfolio_decisions` (full trace) |
| Research | `model_versions` (provenance + lifecycle), `training_runs`, `backtests`, `backtest_metrics` (value + CI), `backtest_series`, `backtest_trades`, `experiments` (trial counts), `reports`, `dataset_registry` |
| System | `jobs` (durable queue), `app_events` (SSE), `notifications`, `alert_rules`, `alert_events` (delivery history), `audit_logs`, `support_tickets`, `support_messages` |

## Integrity & isolation

* Deterministic de-duplication: `news_articles.content_hash`, `evidence_documents.content_hash`,
  `market_prices (symbol_id, trade_date, provider)`, `corporate_actions (symbol, ex_date, type, provider)`.
* Private user submissions hash with the submitter id so identical text from two users never collides.
* Every user-owned table has a `user_id` foreign key; the API returns 404 (not 403) for other users' objects.
* Large artifacts (RL model zips, credibility joblib files, cleaned CSVs, PDFs) live on the filesystem
  (`ml/artifacts`, `backend/data/outputs`) with paths and SHA-256 hashes in the database.
* Demo records carry `is_demo=True` (symbols, prices, news, evidence, datasets) and are never mixed into
  real-data universes; backtests are labelled with their data classification.
