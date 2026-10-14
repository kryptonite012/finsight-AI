# Live Indian market

FinSight AI tracks every equity listed on NSE (main board + SME) and BSE, the main NIFTY/SENSEX and sectoral
indices, company and market news, and lets users paper-trade at live prices with virtual money.

## What users get

| Page | What it shows |
|---|---|
| **Markets** (`/app/markets`) | Headline indices (NIFTY 50, SENSEX, BANK NIFTY, FINNIFTY, NIFTY MIDCAP 50, INDIA VIX, NIFTY IT) with day range, market status (open / pre-open / closed / holiday), breadth (advances/declines), sector heat-map, sectoral indices, top gainers / losers / most active (NSE, BSE or both), market news. |
| **All Stocks** (`/app/stocks`) | The full universe (~5,000 companies): search by name, ticker, ISIN or BSE code; filter by exchange and sector; sort by % change, price, volume, traded value; CSV export. |
| **Stock / index page** (`/app/stocks/:id`) | Live price and change, 1D / 5D / 1M intraday charts, 6M / 1Y / 5Y daily candles, key statistics (day range, 52-week range, 1-year return, volatility, RSI, average volume), company news scored for sentiment and credibility, Buy / Sell, watchlist and alerts. |
| **Ticker strip** | Headline indices on every page, refreshed every 15 s while the market is open. |
| **Paper trading** | Market, LIMIT and stop-loss (SL-M) orders at live prices, real Indian delivery charges (STT, stamp duty, exchange, SEBI, GST), resting orders filled automatically by the worker, cancel, live P&L. |
| **Alerts** | Price above / below / large move fire on intraday quotes during market hours (at most once per session). |

Dark and light themes (plus "follow system") apply to every page, including the charts.

## Where the data comes from

| Data | Source | Freshness | Label in the UI |
|---|---|---|---|
| Listed companies | NSE `EQUITY_L.csv` + `SME_EQUITY_L.csv`, BSE active-scrip list, merged by ISIN | daily | — |
| Official end-of-day prices for every stock | NSE and BSE cash-market bhavcopies (UDiFF format) | each evening (~18:15 IST, retried hourly) | **Official close** |
| Intraday quotes, intraday charts, daily history, indices | Yahoo Finance chart endpoint | on view; every 20 s for active symbols while open | **Live · may be delayed**, with the exchange timestamp |
| Company & index news | Google News RSS search by company name / index | on view (20-min cache per company); market news every 15 min | publisher + time; credibility and sentiment badges |
| Market news | Publisher RSS feeds (`configs/data_sources.example.yaml`) | per feed interval | publisher + time |

**Nothing is fabricated.** A symbol the provider cannot serve is shown as unavailable; a missing bhavcopy (holiday,
not yet published) is reported, never filled in. Intraday quotes are always shown with the exchange time so delays are visible.

### Who receives live refreshes

Quotes are not polled for all 5,000 companies every few seconds (that would be abusive to any free source). The
worker refreshes **indices + every symbol someone holds, watches, has a resting order on or has a price alert on**
(bounded by `LIVE_REFRESH_MAX_SYMBOLS`). Any stock a user opens is refreshed on demand. Every other company carries
its latest official close until someone looks at it.

## Operating it

The worker (embedded or dedicated) runs everything automatically when `LIVE_MARKET_SCHEDULER=true` (the default):

1. **First start**: syncs the company universe (~1 minute), imports the last 5 sessions of official closes, loads index
   history.
2. **Every evening**: imports the day's bhavcopies (catches up up to 10 missed sessions).
3. **During market hours**: refreshes active quotes every 20 s and fills triggered LIMIT / SL orders.
4. **Every 15 minutes**: index/market headlines; publisher feeds on their own interval.

Admins can also trigger these from **Data Sources → Live market data**.

### If the server cannot reach the exchanges

NSE and BSE block some cloud IP ranges. Then upload the official files from **Data Sources → Live market data**:

* NSE: nseindia.com → *Market Data → Securities available for trading* (`EQUITY_L.csv`), and the daily CM bhavcopy.
* BSE: bseindia.com → *List of scrips* (Equity, Active) and the daily equity bhavcopy.

They go through the same parsers and validation as automatic downloads.

### Market holidays

The session clock treats weekdays as trading days unless the date is in the `market_holidays` table (exchange `NSE`).
Load the official NSE holiday list each year, or holidays will display as "Market closed" only after 15:30.

### Configuration

| Variable | Default | Meaning |
|---|---|---|
| `LIVE_QUOTES_ENABLED` | `true` | Allow on-demand intraday quotes, history backfill and company news. |
| `LIVE_MARKET_SCHEDULER` | `true` | Worker loop for universe, EOD, active quotes, resting orders, market news. |
| `LIVE_REFRESH_MAX_SYMBOLS` | `300` | Symbols refreshed per cycle while the market is open. |
| `configs/indices.yaml` | built-in list | Override or extend the index catalogue (`ticker, exchange, name, provider_symbol, news_query, group`). |

## Before you charge users money (monetisation checklist)

The platform's code is ready for real users, but **the free data sources it uses by default are licensed for personal
or research use, not for a paid product**. Before monetising:

1. **Licensed market data.** Real-time NSE/BSE prices may only be redistributed under an exchange data licence. Use
   an exchange-authorised vendor (e.g. TrueData, Global Datafeeds, Accelpix) or a broker API with redistribution
   terms that fit your use. Replace `app/services/market_data/quotes.py` (the rest of the platform only reads
   `live_quotes` rows) and set `LIVE_QUOTES_ENABLED=false` for the Yahoo path.
2. **Licensed news.** Replace Google News RSS with a commercial news API whose licence allows display in a paid
   product; keep the credibility pipeline as is.
3. **Bhavcopies.** Check NSE/BSE terms for commercial redistribution of end-of-day data, or source EOD from your vendor.
4. **Regulation.** Anything that looks like a stock recommendation to Indian users can require SEBI registration as an
   Investment Adviser or Research Analyst. Keep the "information only, not investment advice" framing, or register.
   Paper trading with virtual money is fine; never take real orders without a broker partnership.
5. **Operations.** Run PostgreSQL and a dedicated worker (`EMBEDDED_WORKER=false`), load the holiday calendar, set
   `ADMIN_EMAILS`, enable email delivery for alerts, and monitor the Data Sources page.

Natural premium features on top of what exists: more alerts and watchlists, real-time (licensed) data tier,
AI research reports per company, portfolio analytics, ad-free experience.
