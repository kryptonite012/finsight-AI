# API reference

Base path: `/api/v1`. Interactive OpenAPI docs: `http://localhost:8000/docs` (schema at `/api/v1/openapi.json`).

## Conventions

* **Auth**: `Authorization: Bearer <access_token>` (15-minute JWT). The refresh token is an HttpOnly cookie
  (`fs_refresh`, path `/api/v1/auth`, SameSite=Strict). `POST /auth/refresh` and `/auth/logout` require the
  header `X-CSRF-Token` equal to the `fs_csrf` cookie (double-submit). Refresh tokens rotate; reuse revokes the family.
* **Errors**: `{"error": {"code", "message", "details", "request_id"}}` with the matching HTTP status
  (401 unauthorized, 403 forbidden/CSRF, 404 not found — also used for other users' resources, 409 conflict,
  422 validation, 429 rate limited, 503 unavailable). Every response carries `X-Request-ID`.
* **Pagination**: `?page=1&page_size=25` → `{"items", "total", "page", "page_size", "pages"}`.
* **Long-running work** returns `202 {"job_id", "status", "resource_id"}`. Poll `GET /jobs/{id}` or listen to
  `GET /events/stream` (Server-Sent Events: `job`, `notification`). Cancel with `POST /jobs/{id}/cancel`.
* **Rate limits**: login 10/min per IP and per email; general API 600/min per IP (configurable).

## curl walkthrough

```bash
B=http://localhost:8000/api/v1
# sign in (stores the refresh + CSRF cookies in jar.txt)
TOKEN=$(curl -s -c jar.txt -X POST $B/auth/login -H 'content-type: application/json' \
  -d '{"email":"demo@finsight.example","password":"DemoPass123!"}' | python -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
H="Authorization: Bearer $TOKEN"

curl -s -H "$H" "$B/news?status=contradicted&page_size=5"           # filtered news feed
curl -s -H "$H" "$B/news/12"                                          # claims, evidence, credibility, sentiment
curl -s -H "$H" -X POST $B/credibility/analyze -H 'content-type: application/json' \
  -d '{"title":"Acme bags Rs 500 crore order","body":"Sources say...","demo_universe":true}'

# start a walk-forward backtest (background job) and read its metrics
curl -s -H "$H" -X POST $B/backtests -H 'content-type: application/json' \
  -d '{"name":"baselines","config":{"strategies":["equal_weight","rule_based"],"max_folds":2}}'
curl -s -H "$H" "$B/jobs?active=true"
curl -s -H "$H" "$B/backtests/1/metrics"
curl -s -H "$H" "$B/backtests/1/export?format=csv" -o series.csv

# paper portfolio (simulated only)
curl -s -H "$H" -X POST $B/portfolios -H 'content-type: application/json' -d '{"name":"P1","initial_capital":1000000}'
curl -s -H "$H" -X POST $B/portfolios/1/orders -H 'content-type: application/json' -d '{"symbol_id":5,"side":"BUY","quantity":10}'

# upload + clean a CSV
curl -s -H "$H" -F "file=@ml/datasets/samples/demo_dirty_ohlcv.csv" $B/datasets/upload
curl -s -H "$H" -X POST $B/cleaning/jobs -H 'content-type: application/json' -d '{"dataset_id":3,"rules":{}}'

# refresh the session (CSRF double-submit)
curl -s -b jar.txt -c jar.txt -X POST $B/auth/refresh -H "X-CSRF-Token: $(grep fs_csrf jar.txt | awk '{print $7}')"

# live events (Server-Sent Events)
curl -N -H "$H" $B/events/stream
```

## Endpoints

Generated from the running application's OpenAPI schema.

### auth

| Method | Path | Summary |
|---|---|---|
| GET | `/api/v1/auth/me` | Me |
| GET | `/api/v1/auth/preferences` | Get Preferences |
| PATCH | `/api/v1/auth/me` | Update Profile |
| PATCH | `/api/v1/auth/preferences` | Patch Preferences |
| POST | `/api/v1/auth/login` | Login |
| POST | `/api/v1/auth/logout` | Logout |
| POST | `/api/v1/auth/password` | Change Password |
| POST | `/api/v1/auth/password-reset/confirm` | Reset Confirm |
| POST | `/api/v1/auth/password-reset/request` | Reset Request |
| POST | `/api/v1/auth/refresh` | Refresh |
| POST | `/api/v1/auth/register` | Register |

### credibility

| Method | Path | Summary |
|---|---|---|
| GET | `/api/v1/credibility/evaluations` | Evaluations |
| GET | `/api/v1/credibility/feedback` | Feedback Queue |
| GET | `/api/v1/credibility/feedback/export` | Export Reviewed |
| GET | `/api/v1/credibility/models/status` | Model Status |
| GET | `/api/v1/credibility/results` | Results |
| POST | `/api/v1/credibility/analyze` | Analyze |
| POST | `/api/v1/credibility/feedback/{fid}/review` | Review Feedback |

### datasets & cleaning

| Method | Path | Summary |
|---|---|---|
| DELETE | `/api/v1/datasets/{did}` | Delete Ds |
| GET | `/api/v1/cleaning/jobs` | List Cleaning |
| GET | `/api/v1/cleaning/jobs/{cid}` | Get Cleaning |
| GET | `/api/v1/cleaning/jobs/{cid}/audit` | Cleaning Audit |
| GET | `/api/v1/cleaning/jobs/{cid}/download` | Cleaning Download |
| GET | `/api/v1/cleaning/jobs/{cid}/preview` | Cleaning Preview |
| GET | `/api/v1/cleaning/jobs/{cid}/report` | Cleaning Report |
| GET | `/api/v1/cleaning/rules/defaults` | Rule Defaults |
| GET | `/api/v1/datasets` | List Datasets |
| GET | `/api/v1/datasets/{did}` | Get Ds |
| GET | `/api/v1/datasets/{did}/preview` | Ds Preview |
| PATCH | `/api/v1/datasets/{did}` | Patch Ds |
| POST | `/api/v1/cleaning/jobs` | Create Cleaning |
| POST | `/api/v1/datasets/upload` | Upload |

### market

| Method | Path | Summary |
|---|---|---|
| GET | `/api/v1/market/benchmarks` | Benchmarks |
| GET | `/api/v1/market/corporate-actions` | Corporate Actions |
| GET | `/api/v1/market/history` | History |
| GET | `/api/v1/market/quotes` | Quotes |
| GET | `/api/v1/market/sentiment-history` | Sentiment History |
| GET | `/api/v1/market/symbols` | List Symbols |
| GET | `/api/v1/market/symbols/{symbol_id}/summary` | Symbol Summary |
| GET | `/api/v1/market/universe/nifty50` | Nifty Universe |
| POST | `/api/v1/market/import` | Import History |

### news

| Method | Path | Summary |
|---|---|---|
| DELETE | `/api/v1/news/{aid}/save` | Unsave |
| GET | `/api/v1/news` | List News |
| GET | `/api/v1/news/export` | Export News |
| GET | `/api/v1/news/publishers` | Publishers |
| GET | `/api/v1/news/{aid}` | Get News |
| GET | `/api/v1/news/{aid}/evidence` | Evidence |
| GET | `/api/v1/news/{aid}/feedback` | List Feedback |
| POST | `/api/v1/news/{aid}/feedback` | Submit Feedback |
| POST | `/api/v1/news/{aid}/reanalyze` | Reanalyze |
| POST | `/api/v1/news/{aid}/save` | Save |

### portfolio

| Method | Path | Summary |
|---|---|---|
| DELETE | `/api/v1/portfolios/{pid}` | Delete Portfolio |
| GET | `/api/v1/decisions` | List Decisions |
| GET | `/api/v1/decisions/{did}` | Get Decision |
| GET | `/api/v1/portfolios` | List Portfolios |
| GET | `/api/v1/portfolios/cost-schedules` | Cost Schedules |
| GET | `/api/v1/portfolios/{pid}` | Get Portfolio |
| GET | `/api/v1/portfolios/{pid}/cost-preview` | Cost Preview |
| GET | `/api/v1/portfolios/{pid}/history` | History |
| GET | `/api/v1/portfolios/{pid}/holdings` | Holdings |
| GET | `/api/v1/portfolios/{pid}/orders` | Orders |
| PATCH | `/api/v1/portfolios/{pid}` | Patch Portfolio |
| POST | `/api/v1/decisions/generate` | Generate Decision |
| POST | `/api/v1/decisions/{did}/apply` | Apply Decision |
| POST | `/api/v1/portfolios` | Create Portfolio |
| POST | `/api/v1/portfolios/{pid}/orders` | Place |
| POST | `/api/v1/portfolios/{pid}/rebalance` | Rebalance |
| POST | `/api/v1/portfolios/{pid}/reset` | Reset |

### research

| Method | Path | Summary |
|---|---|---|
| DELETE | `/api/v1/backtests/{bid}` | Delete Backtest |
| DELETE | `/api/v1/experiments/{eid}` | Delete Experiment |
| DELETE | `/api/v1/reports/{rid}` | Delete Report |
| GET | `/api/v1/backtests` | List Backtests |
| GET | `/api/v1/backtests/{bid}` | Get Backtest |
| GET | `/api/v1/backtests/{bid}/export` | Bt Export |
| GET | `/api/v1/backtests/{bid}/metrics` | Bt Metrics |
| GET | `/api/v1/backtests/{bid}/series` | Bt Series |
| GET | `/api/v1/backtests/{bid}/trades` | Bt Trades |
| GET | `/api/v1/experiments` | List Experiments |
| GET | `/api/v1/experiments/{eid}` | Get Experiment |
| GET | `/api/v1/jobs` | List Jobs |
| GET | `/api/v1/jobs/{jid}` | Get Job |
| GET | `/api/v1/reports` | List Reports |
| GET | `/api/v1/reports/{rid}` | Get Report |
| GET | `/api/v1/reports/{rid}/download` | Download Report |
| GET | `/api/v1/research/datasets` | Registry |
| GET | `/api/v1/research/targets` | Targets |
| GET | `/api/v1/rl/algorithms` | Algorithms |
| GET | `/api/v1/rl/configurations` | Configurations |
| GET | `/api/v1/rl/models` | Models |
| GET | `/api/v1/rl/training-jobs` | List Training |
| GET | `/api/v1/rl/training-jobs/{rid}` | Get Training |
| PATCH | `/api/v1/research/datasets/{key}` | Patch Registry |
| POST | `/api/v1/backtests` | Create Backtest |
| POST | `/api/v1/experiments` | Create Experiment |
| POST | `/api/v1/jobs/{jid}/cancel` | Cancel Job |
| POST | `/api/v1/reports` | Create Report |
| POST | `/api/v1/rl/models/{mid}/lifecycle` | Lifecycle |
| POST | `/api/v1/rl/training-jobs` | Start Training |
| PUT | `/api/v1/experiments/{eid}` | Update Experiment |

### system

| Method | Path | Summary |
|---|---|---|
| DELETE | `/api/v1/alerts/{aid}` | Delete Alert |
| GET | `/api/v1/admin/users` | Admin Users |
| GET | `/api/v1/alerts` | List Alerts |
| GET | `/api/v1/audit-logs` | Audit Logs |
| GET | `/api/v1/dashboard/overview` | Overview |
| GET | `/api/v1/data-sources/status` | Sources |
| GET | `/api/v1/data-sources/{key}/logs` | Source Logs |
| GET | `/api/v1/events/stream` | Stream |
| GET | `/api/v1/health` | Health |
| GET | `/api/v1/metrics` | Metrics |
| GET | `/api/v1/notifications` | Notifications |
| GET | `/api/v1/ready` | Ready |
| GET | `/api/v1/support/articles` | Kb |
| GET | `/api/v1/support/tickets` | My Tickets |
| GET | `/api/v1/support/tickets/{tid}` | Get Ticket |
| GET | `/api/v1/system/status` | System Status |
| PATCH | `/api/v1/admin/users/{uid}` | Admin Patch User |
| PATCH | `/api/v1/support/tickets/{tid}` | Update Ticket |
| POST | `/api/v1/alerts` | Create Alert |
| POST | `/api/v1/alerts/evaluate` | Evaluate Now |
| POST | `/api/v1/alerts/events/{eid}/ack` | Ack |
| POST | `/api/v1/data-sources/{key}/poll` | Poll |
| POST | `/api/v1/data-sources/{key}/test` | Test |
| POST | `/api/v1/notifications/read-all` | Read All |
| POST | `/api/v1/notifications/{nid}/read` | Read Notification |
| POST | `/api/v1/support/assistant` | Assistant |
| POST | `/api/v1/support/tickets` | Create Ticket |
| POST | `/api/v1/support/tickets/{tid}/messages` | Reply |
| POST | `/api/v1/system/demo/load` | Load Demo |
| PUT | `/api/v1/alerts/{aid}` | Update Alert |

### watchlist

| Method | Path | Summary |
|---|---|---|
| DELETE | `/api/v1/watchlists/{wid}` | Delete Watchlist |
| DELETE | `/api/v1/watchlists/{wid}/items/{item_id}` | Remove Item |
| GET | `/api/v1/watchlists` | List Watchlists |
| GET | `/api/v1/watchlists/{wid}/overview` | Overview |
| POST | `/api/v1/watchlists` | Create Watchlist |
| POST | `/api/v1/watchlists/{wid}/items` | Add Item |