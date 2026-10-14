# Data sources

Configuration: `configs/data_sources.example.yaml` (copy to `data_sources.yaml`). Credentials come **only** from
environment variables (`.env`), are never sent to the browser and are redacted from logs.

| Key | Category | Needs | Cadence / freshness | Notes |
|---|---|---|---|---|
| `exchange_master` | market | network or admin upload | daily | NSE `EQUITY_L`/`SME_EQUITY_L` + BSE active scrips, merged by ISIN (~5,000 companies). See [LIVE_MARKET.md](LIVE_MARKET.md). |
| `exchange_eod` | market | network or admin upload | every evening | Official closes for every listed equity from the NSE/BSE bhavcopies (UDiFF). Labelled "Official close". |
| `live_quotes` | market | network | on view; 20 s for active symbols while open | Yahoo chart API: intraday quotes/charts, daily history, indices. Unofficial, possibly delayed; always shown with the exchange timestamp. |
| `google_news` | news | network | on view (20-min cache); market news 15 min | Google News RSS search per company / index; headlines and snippets only. |
| `demo` | demo | nothing | static, versioned (`demo-v1.2`) | Fictional companies on exchange `DEMO`; injected news→return effects (see below). Always offline. |
| `yfinance` | market | network | end-of-day / delayed | Unofficial Yahoo Finance access for personal research; review Yahoo's terms. Adjusted close + splits/dividends. |
| `alpha_vantage` | market | `ALPHA_VANTAGE_API_KEY` | end-of-day | Free tier is heavily rate-limited. |
| `rss` | news | network | polling (feed dependent) | Public RSS feeds configured in YAML; summaries only, no paywall bypass. |
| `newsapi` | news | `NEWSAPI_KEY` | polling | Developer plan restrictions apply. |
| `reddit` | social | `REDDIT_CLIENT_ID/SECRET` | polling | Official OAuth API only; public subreddits; no private groups. |
| `sec_edgar` | evidence | `SEC_EDGAR_USER_AGENT` | polling | Filings for configured CIKs (e.g. Indian ADR issuers); SEC requires a contact User-Agent. |
| `nse_bse_announcements` | evidence | authorised dataset | upload | Exchange websites are **not** scraped. Upload announcements as an evidence CSV from an authorised source. |
| `sebi_orders` | evidence | authorised dataset | upload | Public SEBI orders imported via CSV. |
| `commercial_wires` | news | licence | — | Reuters/Bloomberg/Benzinga require commercial licences; shown as unconfigured. |
| `user_upload` | upload | — | on demand | CSV uploads (OHLCV, news, labelled news, evidence). |

## Reliability behaviour

* HTTP calls use timeouts, bounded retries with exponential backoff + jitter and honour `Retry-After` on 429/5xx.
* After `failure_threshold` consecutive failures (default 3) the provider's circuit opens for `open_minutes`
  (default 30); status becomes `down` and a `provider_failure` alert can fire.
* Status values: `ok`, `degraded`, `down`, `unconfigured`, `unknown`. Freshness is `fresh` while the last success is
  within 2× the polling interval. Each attempt is logged in `data_source_logs`.
* Nothing is labelled "real-time". Intraday quotes are labelled "Live · may be delayed" and always show the exchange
  timestamp; official closes are labelled "Official close"; Alpha Vantage/yfinance imports are end-of-day.

## Provenance captured

News: source key, URL, publisher, publisher timestamp, **first-seen timestamp**, ingestion time, content hash,
language, ticker links (+relevance), retrieval method, evidence links, model and pipeline version, processing status.
Market bars: provider, retrieval time, symbol, trading date, currency, adjustment status, quality flags.

## Universe limitations

The live universe is the full current NSE/BSE listing (see [LIVE_MARKET.md](LIVE_MARKET.md)); delisted companies are
deactivated on the next full sync, so it is also a current snapshot. The bundled Nifty 50 list (`app/services/ingestion/universe.py`) is a single snapshot. Backtests over it carry
**survivorship bias** because historical index membership is not included. Supply membership history to remove it.

## The synthetic demo dataset

Generated deterministically (`DEMO_SEED`) by `app/services/ingestion/demo.py`:
10 fictional companies + a composite index over 2021–2024 (1,027 sessions with synthetic holidays), ~380
articles (genuine announcements, syndicated copies, fabricated hype, exaggerated orders, neutral items), ~200
exchange announcements/clarifications, and one 1:1 bonus issue.

**Disclosure.** Genuine events cause a small post-news drift; fabricated hype causes a pump-and-revert. This
lets the credibility filter and gate be exercised end to end. Results on this data demonstrate mechanics only and
are labelled `SYNTHETIC DEMO` everywhere (UI badge, backtest warnings, report classification).
