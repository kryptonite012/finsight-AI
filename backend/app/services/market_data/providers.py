"""Registry entries (health + connection tests) for the live-market data sources."""

from __future__ import annotations

from app.services.ingestion.http import ProviderError
from app.services.ingestion.providers import BaseProvider, ProviderInfo
from app.services.market_data import exchanges as ex
from app.services.market_data import news, quotes


class ExchangeMasterProvider(BaseProvider):
    info = ProviderInfo(
        "exchange_master", "NSE & BSE listed securities", "market",
        "Official lists of every equity listed on NSE (main board + SME) and BSE, merged by ISIN (~5,000 companies).",
        False, "daily",
        "Public downloads from nseindia.com / bseindia.com. Exchanges may block cloud IPs; upload the files instead.",
        "Polite: one download per list per day",
    )

    def test_connection(self) -> tuple[bool, str]:
        try:
            return True, f"NSE list reachable: {len(ex.fetch_nse_equity_list(include_sme=False))} rows"
        except ProviderError as e:
            return False, f"NSE list not reachable from this server ({e}). Upload EQUITY_L.csv instead."


class ExchangeEodProvider(BaseProvider):
    info = ProviderInfo(
        "exchange_eod", "NSE & BSE bhavcopy (official EOD)", "market",
        "Official end-of-day open/high/low/close/volume for every listed equity from the daily exchange bhavcopies.",
        False, "daily after market close (~18:00 IST)",
        "Public exchange downloads; review NSE/BSE terms before redistributing data commercially.",
    )

    def test_connection(self) -> tuple[bool, str]:
        from app.services.market_data.session import last_completed_session

        d = last_completed_session(None)
        try:
            return True, f"NSE bhavcopy {d.isoformat()}: {len(ex.fetch_bhavcopy('NSE', d))} equity rows"
        except ProviderError as e:
            return False, str(e)


class LiveQuoteProvider(BaseProvider):
    info = ProviderInfo(
        "live_quotes", "Intraday quotes (Yahoo Finance chart API)", "market",
        "Intraday prices, day range and intraday charts for stocks and indices. Unofficial and possibly delayed; "
        "every quote shows its exchange timestamp.",
        False, "on demand; every 20 s for active symbols while the market is open",
        "Unofficial endpoint for personal/research use. For a commercial product use a licensed real-time feed "
        "(exchange-authorised vendor or broker API).",
        "Unpublished; bounded fan-out and caching applied",
    )

    def test_connection(self) -> tuple[bool, str]:
        try:
            q = quotes.parse_quote(quotes.fetch_chart("^NSEI", "1d", "5m"))
            return True, f"NIFTY 50 = {q.price:,.2f} as of {q.as_of.isoformat()}"
        except ProviderError as e:
            return False, str(e)


class GoogleNewsProvider(BaseProvider):
    info = ProviderInfo(
        "google_news", "Company & index news (Google News RSS)", "news",
        "Headlines for any listed company or index, searched by name, then run through sentiment and credibility.",
        False, "on demand (20-minute cache per company); market news every 15 min",
        "Public RSS headlines and snippets only; articles are not scraped. Review Google's terms for commercial use.",
    )

    def test_connection(self) -> tuple[bool, str]:
        try:
            items = news.fetch_query('"Sensex" when:1d')
            return True, f"{len(items)} Sensex headlines from the last day"
        except ProviderError as e:
            return False, str(e)


def market_providers() -> dict[str, BaseProvider]:
    return {p.info.key: p for p in (ExchangeMasterProvider(), ExchangeEodProvider(), LiveQuoteProvider(), GoogleNewsProvider())}
