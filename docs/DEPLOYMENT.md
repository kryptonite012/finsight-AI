# Deployment — putting FinSight AI on the public internet

FinSight AI ships as **one Docker image** (`Dockerfile` at the repository root): the FastAPI process serves the API,
the built website and the live event stream from a single URL. On first start it runs migrations and, optionally,
loads the clearly-labelled synthetic demo data. Any host that can run a Dockerfile works (Options B–D). Vercel
(Option A) runs the same code without Docker: the website on its CDN and the API as a Python function. Both Vercel
and Render redeploy automatically on every push to the connected branch.

## Option A — Vercel (free Hobby plan; about 10 minutes)

`vercel.json` builds the website from `frontend/` and serves it from Vercel's CDN, and runs the API as one Python
function (`api/index.py`, dependencies from `requirements.txt`). `/api/*`, `/docs`, `/downloads/*` and
`/.well-known/assetlinks.json` go to the function, and every other path serves the single-page app.

1. **Import the repository.** Vercel → *Add New → Project* → import `finsight-AI` (or open your existing project).
   Keep **Root Directory** at the repository root. Leave *Framework Preset*, *Build Command* and *Output Directory* at
   their defaults, because `vercel.json` sets them. If Root Directory was changed to `frontend`, set it back
   (*Settings → Build and Deployment*). Otherwise the API is never deployed and the site answers `404: NOT_FOUND`.
2. **Add a database (recommended).** In the project: *Storage → Create Database → Neon* (free) → connect it to the
   project for all environments. This sets `DATABASE_URL`. Without a database, each function instance uses its own
   temporary SQLite file. The demo still works, but accounts and portfolios disappear when the instance stops.
3. **Set environment variables** (*Settings → Environment Variables*):
   * `ADMIN_EMAILS`: your email address, so only you become an administrator when you register.
   * `JWT_SECRET` (optional): 32+ random characters, e.g. from `openssl rand -hex 32`. If you leave it out, the
     signing key is derived from `DATABASE_URL`, so every instance shares it. Without a database, each instance
     uses a random key.
4. **Deploy.** Push to the connected branch, or use *Deployments → ⋯ → Redeploy* so new variables take effect.
5. Open `https://<project>.vercel.app/api/v1/health`. It should answer `{"status":"ok",...}`. The first API request
   after a deploy prepares the database and the public demo; the very first one takes about half a minute. Then open
   the site and **register with the email you put in `ADMIN_EMAILS`**.

### How Vercel differs from a container host

`api/index.py` sets `SERVERLESS=true` and production defaults (`app/serverless.py`). Values you set in the Vercel
dashboard always take precedence.

| Difference | What happens |
|---|---|
| No background worker | Jobs (backtests, imports, cleaning, training) run right after the request that queued them, inside the same function call, for up to `SERVERLESS_JOB_BUDGET_SECONDS` (240 s). The function limit is 300 s (`maxDuration`, the Hobby maximum). A job that runs past it is stopped and later reported as failed. |
| No scheduler process | Alert rules, resting LIMIT/SL orders and live-market upkeep run at most once a minute, while someone has the app open. |
| Event stream | The browser polls for job progress and notifications every 5 s (`SERVERLESS_EVENTS_RETRY_MS`) instead of holding a connection open, and pauses while the tab is hidden. |
| Cold starts | The Python stack is about 395 MB, above Vercel's 225 MB bundle limit, so Vercel bundles part of it and installs the rest when a new instance starts. After a quiet period the first request takes several seconds longer. |
| Disk | Only `/tmp` is writable. Uploaded CSVs, PDF reports and trained model files last as long as the instance. Database rows persist in Neon. |
| No PPO/DQN | PyTorch does not fit in a function. PPO/DQN show "unavailable", as on Render's free plan. |

If the site shows `404: NOT_FOUND`, check the Root Directory (step 1) and that the latest deployment includes
`vercel.json`. If `/api/...` answers 503, the function could not prepare its database: the function logs
(*Logs* tab) say why, usually a wrong `DATABASE_URL`.

## Option B — Render (Docker; about 10 minutes, free plan available)

1. **Make the code available on the branch you deploy.** Merge branch `claude/laughing-cori-6yp3tp` into your
   default branch, or pick that branch in step 4.
2. Create an account at <https://render.com> (sign in with GitHub) and allow Render to access the
   `finsight-ai` repository.
3. In the Render dashboard choose **New → Blueprint** and select the repository. Render reads `render.yaml`.
4. Render lists the resources it will create: the `finsight-ai` web service and the `finsight-db` PostgreSQL
   database. It asks for one value:
   * **`ADMIN_EMAILS`**: your own email address. Only this address becomes an administrator when you register.
     Without it the first person to sign up becomes admin, which is unsafe on a public URL.
5. Click **Apply**. The first build takes roughly 5–10 minutes (it builds the website and installs the Python
   stack). `JWT_SECRET` is generated by Render and never appears in git.
6. Open the URL Render shows (`https://finsight-ai-xxxx.onrender.com`). HTTPS is automatic.
7. **Register with the email you entered in `ADMIN_EMAILS`.** You are now the admin: the Support desk and model
   activation are available under *Admin*.
8. Visitors can click **Explore the demo** (shared account `demo@finsight.example`) or create their own free account.

### What the free plan means

| Limit | Effect | Fix |
|---|---|---|
| The service sleeps after ~15 minutes without traffic | The first visit after a pause takes ~1 minute | Paid instance type (`plan: starter` or higher) |
| 512 MB RAM, a fraction of a CPU | Measured peak: ~245 MB API + ~220 MB worker during a full baseline backtest. Long jobs run slowly | Larger instance |
| The free database expires after 30 days | Data is deleted unless upgraded | Set `plan: basic-256mb` (or higher) for `finsight-db` |
| The disk is ephemeral | Uploaded CSVs, PDF reports and trained model files are lost on each redeploy or restart. Database rows survive | Add a Render disk mounted at `/app/backend/data` and `/app/ml/artifacts` (paid), or use the Compose setup on a VM |
| No reinforcement-learning libraries (image built with `INSTALL_RL=0`) | PPO/DQN strategies show "unavailable"; everything else works | Build with `INSTALL_RL=1` on an instance with ≥ 2 GB RAM (see below) |

### Turning on more features

* **PPO/DQN.** Add the environment variable `INSTALL_RL=1` to the service. Render passes environment variables to
  Docker builds as build arguments. Then redeploy on an instance with at least 2 GB RAM.
* **Real Nifty 50 data.** Sign in as admin, then go to *Data Sources → Yahoo Finance (yfinance) → Import*. Render
  allows outbound internet, so this works there even though it was blocked in the build sandbox. Data is
  end-of-day or delayed and is labelled as such. Static constituent lists have survivorship bias, which the UI
  states.
* **FinBERT sentiment.** Install the `nlp` extra (`transformers` + `torch`) in the image and set
  `ALLOW_MODEL_DOWNLOADS=true`. This needs more than 1 GB RAM. Without it the labelled lexicon fallback is used.
* **News providers.** Add `NEWSAPI_KEY`, `ALPHA_VANTAGE_API_KEY` or `SEC_EDGAR_USER_AGENT` under *Environment*.
  Providers without keys stay "unconfigured" and nothing is faked.
* **Your own domain.** Use *Settings → Custom Domains* in Render. Nothing in the app needs to change, because
  cookies and the API are same-origin.
* **Turning off the public demo.** Set `SEED_DEMO_ON_START=false`. Existing demo rows stay until you delete them.

## Option C — Hugging Face Spaces (needs Hugging Face PRO)

Since 2026 Hugging Face only hosts Docker Spaces for PRO subscribers (US$9/month); creating one on a free account
fails with *402 Payment Required*. With PRO, the steps below work unchanged. The deploy workflow is manual-only
(**Actions → Deploy to Hugging Face Space → Run workflow**).

The free CPU tier has 2 vCPU and 16 GB RAM, which is enough to include PPO/DQN training. The Space image is
`deploy/huggingface/Dockerfile`. The workflow `.github/workflows/deploy-huggingface.yml` runs
`deploy/huggingface/deploy.py`, which creates the Space on its first run (Docker, public, with a random
`JWT_SECRET`), uploads `main`, waits until the build finishes and checks that the site answers.

1. Create a free account at <https://huggingface.co/join>.
2. Create a token with **Write** permission at <https://huggingface.co/settings/tokens>.
3. In GitHub → repository **Settings → Secrets and variables → Actions → New repository secret**: name
   `HF_TOKEN`, value = the token.
4. **Actions → Deploy to Hugging Face Space → Run workflow**. Enter your email as *admin_email*, so only you become
   admin when you register. Run it again to deploy later changes.
5. When the run turns green (about 15 minutes), open **`https://<user>-finsight-ai.hf.space`**, for example
   `https://sarthak012-finsight-ai.hf.space`. The Space name defaults to `sarthak012/finsight-ai`; set the repository
   variable `HF_SPACE` to use another one. Share this direct address, not the `huggingface.co/spaces/...` page:
   sign-in cookies are not sent inside the embedded frame on that page, and the app refuses to be framed.

**Keeping data.** A free Space's disk is reset whenever the Space restarts (after a rebuild, or after 48 hours
without visitors). The demo data is recreated automatically, but registered accounts and their portfolios are lost.
To keep them, create a free PostgreSQL database (for example, Neon at <https://neon.tech>, no card required) and put
its connection string in the Space secret `DATABASE_URL`. Migrations run on every start.

**Sleeping.** A free Space sleeps after 48 hours without visitors; the next visit wakes it in about a minute.

## Option D — any Docker host (VPS, Railway, Fly.io, a home server)

```bash
docker build -t finsight-ai .            # add --build-arg INSTALL_RL=1 for PPO/DQN (≥ 2 GB RAM)
docker run -d --name finsight -p 8000:8000 \
  -e JWT_SECRET="$(openssl rand -hex 32)" \
  -e DATABASE_URL="postgresql://user:pass@db-host:5432/finsight" \
  -e ADMIN_EMAILS="you@example.com" \
  -e EMBEDDED_WORKER=true -e ALLOW_EMBEDDED_WORKER_IN_PRODUCTION=true \
  -e SEED_DEMO_ON_START=true \
  -v finsight-data:/app/backend/data -v finsight-models:/app/ml/artifacts \
  finsight-ai
```

Put it behind HTTPS (Caddy, nginx + Let's Encrypt, or a platform proxy). The image sets `APP_ENV=production` and
`COOKIE_SECURE=true`, so sign-in only works over HTTPS (or on `http://localhost` for testing). `postgres://` and
`postgresql://` URLs are accepted and converted to the bundled psycopg 3 driver. Without `DATABASE_URL` the app
uses SQLite inside the data volume, which is fine for a single small instance.

For heavier use run the multi-container stack (`docker-compose.yml`: nginx, PostgreSQL, Redis, API and a
**dedicated** worker), described in README §8.

## Production environment reference

| Variable | Required | Notes |
|---|---|---|
| `APP_ENV=production` | set by the image | enables the production guards below |
| `JWT_SECRET` | **yes** | ≥ 32 random characters; the app refuses to start otherwise |
| `COOKIE_SECURE=true` | set by the image | refresh cookie only over HTTPS |
| `DATABASE_URL` | recommended | PostgreSQL; `postgres://` and `postgresql://` are accepted |
| `ADMIN_EMAILS` | **strongly recommended** | comma-separated; only these emails become admins on registration |
| `EMBEDDED_WORKER` + `ALLOW_EMBEDDED_WORKER_IN_PRODUCTION` | single-container hosts | otherwise run `python -m app.workers.runner` as a second process |
| `WORKER_CONCURRENCY` | optional | `1` on 512 MB instances |
| `SEED_DEMO_ON_START` | optional | creates the shared synthetic demo (idempotent; first boot ≈ 15 CPU-seconds, ≈ 330 MB peak) |
| `REDIS_URL` | optional | shared rate limits across several instances |
| `PORT` | set by most platforms | default 8000 |
| `SERVERLESS` | set by `api/index.py` on Vercel | jobs run after the response; the event stream answers each poll and closes |
| `ANDROID_CERT_SHA256` | optional | Android app signing fingerprint(s); serves `/.well-known/assetlinks.json` so the app runs full-screen (docs/APPS.md) |

## How the public demo is protected

* The shared account `demo@finsight.example` / `DemoPass123!` has the lowest role (`user`). It cannot import
  provider data, activate models or open the support desk.
* Its password cannot be changed, and failed logins never lock it, so one visitor cannot take it over or lock
  others out.
* No admin or support account is seeded in public mode (`seed_demo_data.py --public`).
* Visitors who sign in to the demo share one portfolio and watchlist. Private work needs a personal account, and
  every personal resource is isolated per user.
* Password-reset email is not configured, so the reset endpoint refuses rather than pretending to send mail.
  Configure SMTP before you rely on resets.

## Verified locally (production mode)

The production start path (`scripts/start_backend.sh`) was run with `APP_ENV=production` against both SQLite and a
fresh PostgreSQL 16 database. Checks performed:

* migrations and public seeding;
* website routes, cache headers and scoped CSP;
* API 404s that never fall back to the website;
* path traversal attempts;
* demo-account protections and `ADMIN_EMAILS`;
* a background backtest through the embedded worker;
* the full 14-step Playwright workflow.

Memory was measured in a virtual environment without the RL libraries, matching the image. The Docker image build
itself could not be run in the build sandbox (no Docker daemon). CI builds and smoke-tests it on every push (job
`docker` in `.github/workflows/ci.yml`).
