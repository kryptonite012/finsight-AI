"""Provider adapters. Each adapter declares what it needs and fails loudly (never fabricates data).

Conditional/commercial sources (Reuters, Bloomberg, Benzinga, NSE/BSE official feeds) are *not* scraped.
NSE/BSE announcements and SEBI orders enter the system via authorised dataset upload (CSV) instead.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import feedparser

from app.core.config import get_settings
from app.services.credibility.text import strip_html
from app.services.ingestion.http import ProviderError, http_get

log = logging.getLogger(__name__)


@dataclass
class MarketBar:
    ticker: str
    trade_date: date
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    adj_close: float | None
    volume: float | None
    currency: str = "INR"


@dataclass
class NewsItem:
    title: str
    body: str
    url: str | None
    publisher: str
    published_at: datetime | None
    retrieval_method: str
    language: str = "en"
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class EvidenceItem:
    title: str
    body: str
    url: str | None
    published_at: datetime
    doc_type: str
    authority: str
    authority_level: float
    ticker: str | None = None


@dataclass
class ProviderInfo:
    key: str
    name: str
    category: str
    description: str
    requires_credentials: bool
    cadence: str
    terms_note: str
    rate_limit_info: str = ""


class BaseProvider:
    info: ProviderInfo

    def configured(self) -> tuple[bool, str]:
        return True, "no configuration required"

    def test_connection(self) -> tuple[bool, str]:
        raise NotImplementedError


# ---------------------------------------------------------------------------------- market
class YFinanceProvider(BaseProvider):
    info = ProviderInfo(
        "yfinance", "Yahoo Finance (yfinance)", "market",
        "Historical daily OHLCV, adjusted close and corporate actions via the open-source yfinance library.",
        False, "end-of-day / delayed",
        "Unofficial access to Yahoo Finance data; for personal research use. Review Yahoo's terms before any other use.",
        "Unpublished; library may be throttled",
    )

    def fetch_history(self, provider_symbol: str, start: date, end: date) -> tuple[list[MarketBar], list[dict]]:
        try:
            import yfinance as yf
        except ImportError as e:
            raise ProviderError("yfinance is not installed (pip install '.[providers]')") from e
        try:
            t = yf.Ticker(provider_symbol)
            df = t.history(start=start.isoformat(), end=end.isoformat(), auto_adjust=False, actions=True, timeout=get_settings().provider_timeout_seconds)
        except Exception as e:  # library raises many types
            raise ProviderError(f"yfinance request failed for {provider_symbol}: {e}", retryable=True) from e
        if df is None or df.empty:
            raise ProviderError(f"yfinance returned no rows for {provider_symbol} (symbol invalid, delisted, or network blocked)")
        bars: list[MarketBar] = []
        actions: list[dict] = []
        for ts, row in df.iterrows():
            d = ts.date()
            bars.append(MarketBar(provider_symbol, d, _f(row.get("Open")), _f(row.get("High")), _f(row.get("Low")),
                                  _f(row.get("Close")), _f(row.get("Adj Close")), _f(row.get("Volume")),
                                  "INR" if provider_symbol.endswith((".NS", ".BO")) or provider_symbol.startswith("^NSE") else "USD"))
            if _f(row.get("Stock Splits")):
                actions.append({"ex_date": d, "action_type": "split", "ratio": float(row["Stock Splits"])})
            if _f(row.get("Dividends")):
                actions.append({"ex_date": d, "action_type": "dividend", "amount": float(row["Dividends"])})
        return bars, actions

    def test_connection(self) -> tuple[bool, str]:
        try:
            bars, _ = self.fetch_history("^NSEI", date.today().replace(day=1) if date.today().day > 7 else date(date.today().year, 1, 1), date.today())
            return True, f"Retrieved {len(bars)} daily bars for ^NSEI (data is delayed / end-of-day)"
        except ProviderError as e:
            return False, str(e)


class AlphaVantageProvider(BaseProvider):
    info = ProviderInfo(
        "alpha_vantage", "Alpha Vantage", "market",
        "Daily OHLCV via the Alpha Vantage REST API (TIME_SERIES_DAILY). Requires ALPHA_VANTAGE_API_KEY.",
        True, "end-of-day", "Subject to Alpha Vantage terms of service and plan limits.",
        "Free tier: very limited daily requests",
    )
    URL = "https://www.alphavantage.co/query"

    def configured(self) -> tuple[bool, str]:
        return (True, "API key present") if get_settings().alpha_vantage_api_key else (False, "Set ALPHA_VANTAGE_API_KEY")

    def fetch_history(self, provider_symbol: str, start: date, end: date) -> tuple[list[MarketBar], list[dict]]:
        key = get_settings().alpha_vantage_api_key
        if not key:
            raise ProviderError("ALPHA_VANTAGE_API_KEY is not configured")
        resp = http_get(self.URL, params={"function": "TIME_SERIES_DAILY", "symbol": provider_symbol, "outputsize": "full", "apikey": key})
        data = resp.json()
        if "Note" in data or "Information" in data:
            raise ProviderError(f"Alpha Vantage limit/notice: {(data.get('Note') or data.get('Information'))[:200]}", retryable=True)
        if "Error Message" in data:
            raise ProviderError(f"Alpha Vantage error: {data['Error Message'][:200]}")
        series = data.get("Time Series (Daily)") or {}
        bars = []
        for ds, row in series.items():
            d = date.fromisoformat(ds)
            if start <= d <= end:
                bars.append(MarketBar(provider_symbol, d, _f(row.get("1. open")), _f(row.get("2. high")), _f(row.get("3. low")),
                                      _f(row.get("4. close")), None, _f(row.get("5. volume")), "INR" if ".BSE" in provider_symbol else "USD"))
        if not bars:
            raise ProviderError(f"No Alpha Vantage rows for {provider_symbol} in range")
        return sorted(bars, key=lambda b: b.trade_date), []

    def test_connection(self) -> tuple[bool, str]:
        ok, msg = self.configured()
        if not ok:
            return False, msg
        try:
            resp = http_get(self.URL, params={"function": "GLOBAL_QUOTE", "symbol": "IBM", "apikey": get_settings().alpha_vantage_api_key}, retries=0)
            d = resp.json()
            if "Global Quote" in d:
                return True, "Alpha Vantage reachable and key accepted"
            return False, str(d)[:200]
        except ProviderError as e:
            return False, str(e)


# ---------------------------------------------------------------------------------- news
class RSSProvider(BaseProvider):
    info = ProviderInfo(
        "rss", "Financial news RSS feeds", "news",
        "Headlines and summaries from configured public RSS feeds (configs/data_sources.yaml).",
        False, "polling (feed-dependent)", "Only publicly offered RSS content; full articles behind paywalls are not fetched.",
    )

    def __init__(self, feeds: list[dict[str, str]]):
        self.feeds = feeds

    def fetch_news(self) -> tuple[list[NewsItem], list[str]]:
        items: list[NewsItem] = []
        errors: list[str] = []
        for f in self.feeds:
            try:
                resp = http_get(f["url"], headers={"User-Agent": "FinSightAI-research/0.1"})
                parsed = feedparser.parse(resp.content)
                if parsed.bozo and not parsed.entries:
                    raise ProviderError(f"unparseable feed: {parsed.bozo_exception}")
                for e in parsed.entries[:100]:
                    items.append(NewsItem(
                        strip_html(e.get("title", ""))[:500], strip_html(e.get("summary", ""))[:5000], e.get("link"),
                        f.get("name") or parsed.feed.get("title", "RSS"), _parse_dt(e.get("published") or e.get("updated")), "rss",
                    ))
            except ProviderError as e:
                errors.append(f"{f.get('name')}: {e}")
        if not items and errors:
            raise ProviderError("; ".join(errors)[:900], retryable=True)
        return items, errors

    def test_connection(self) -> tuple[bool, str]:
        if not self.feeds:
            return False, "No RSS feeds configured"
        try:
            items, errors = self.fetch_news()
            return True, f"{len(items)} items from {len(self.feeds) - len(errors)}/{len(self.feeds)} feeds"
        except ProviderError as e:
            return False, str(e)


class NewsAPIProvider(BaseProvider):
    info = ProviderInfo(
        "newsapi", "NewsAPI.org", "news", "Business headlines for India via NewsAPI.org. Requires NEWSAPI_KEY.",
        True, "polling", "Commercial API; developer plan restrictions apply (non-commercial, delayed).", "Plan dependent",
    )
    URL = "https://newsapi.org/v2/top-headlines"

    def configured(self) -> tuple[bool, str]:
        return (True, "API key present") if get_settings().newsapi_key else (False, "Set NEWSAPI_KEY")

    def fetch_news(self) -> tuple[list[NewsItem], list[str]]:
        key = get_settings().newsapi_key
        if not key:
            raise ProviderError("NEWSAPI_KEY is not configured")
        resp = http_get(self.URL, params={"country": "in", "category": "business", "pageSize": 100}, headers={"X-Api-Key": key})
        data = resp.json()
        if data.get("status") != "ok":
            raise ProviderError(f"NewsAPI error: {data.get('message', 'unknown')[:200]}")
        return [NewsItem(a.get("title") or "", a.get("description") or "", a.get("url"), (a.get("source") or {}).get("name", "NewsAPI"),
                         _parse_dt(a.get("publishedAt")), "newsapi") for a in data.get("articles", []) if a.get("title")], []

    def test_connection(self) -> tuple[bool, str]:
        ok, msg = self.configured()
        if not ok:
            return False, msg
        try:
            items, _ = self.fetch_news()
            return True, f"{len(items)} headlines"
        except ProviderError as e:
            return False, str(e)


class RedditProvider(BaseProvider):
    info = ProviderInfo(
        "reddit", "Reddit (official API)", "social",
        "Public posts from configured subreddits via the official OAuth API (client credentials).",
        True, "polling", "Official API only; follow Reddit's Data API terms. No private groups are accessed.",
        "OAuth: ~100 requests/minute",
    )

    def __init__(self, subreddits: list[str], limit: int = 50):
        self.subreddits = subreddits
        self.limit = limit

    def configured(self) -> tuple[bool, str]:
        s = get_settings()
        return (True, "client credentials present") if s.reddit_client_id and s.reddit_client_secret else (False, "Set REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET")

    def _token(self) -> str:
        import httpx

        s = get_settings()
        try:
            r = httpx.post("https://www.reddit.com/api/v1/access_token", data={"grant_type": "client_credentials"},
                           auth=(s.reddit_client_id or "", s.reddit_client_secret or ""), headers={"User-Agent": s.reddit_user_agent},
                           timeout=s.provider_timeout_seconds)
        except httpx.HTTPError as e:
            raise ProviderError(f"Reddit auth failed: {e}", retryable=True) from e
        if r.status_code != 200:
            raise ProviderError(f"Reddit auth HTTP {r.status_code}")
        return r.json()["access_token"]

    def fetch_news(self) -> tuple[list[NewsItem], list[str]]:
        ok, msg = self.configured()
        if not ok:
            raise ProviderError(msg)
        token = self._token()
        s = get_settings()
        items, errors = [], []
        for sub in self.subreddits:
            try:
                r = http_get(f"https://oauth.reddit.com/r/{sub}/new", params={"limit": self.limit},
                             headers={"Authorization": f"bearer {token}", "User-Agent": s.reddit_user_agent})
                for child in r.json().get("data", {}).get("children", []):
                    d = child.get("data", {})
                    items.append(NewsItem(d.get("title", "")[:500], (d.get("selftext") or "")[:5000],
                                          "https://www.reddit.com" + d.get("permalink", ""), f"reddit/r/{sub}",
                                          datetime.fromtimestamp(d.get("created_utc", 0), UTC), "reddit_api"))
            except ProviderError as e:
                errors.append(f"r/{sub}: {e}")
        return items, errors

    def test_connection(self) -> tuple[bool, str]:
        ok, msg = self.configured()
        if not ok:
            return False, msg
        try:
            self._token()
            return True, "OAuth token obtained"
        except ProviderError as e:
            return False, str(e)


# ---------------------------------------------------------------------------------- evidence
class SECEdgarProvider(BaseProvider):
    info = ProviderInfo(
        "sec_edgar", "SEC EDGAR filings", "evidence",
        "Recent filings for configured CIKs (e.g. ADR issuers) used as primary-source evidence.",
        True, "polling", "Public data; SEC requires a descriptive User-Agent with contact details and <=10 req/s.",
        "10 requests/second",
    )

    def __init__(self, ciks: list[str]):
        self.ciks = ciks

    def configured(self) -> tuple[bool, str]:
        return (True, "User-Agent configured") if get_settings().sec_edgar_user_agent else (False, "Set SEC_EDGAR_USER_AGENT (name + email)")

    def fetch_evidence(self) -> list[EvidenceItem]:
        ua = get_settings().sec_edgar_user_agent
        if not ua:
            raise ProviderError("SEC_EDGAR_USER_AGENT is not configured")
        out: list[EvidenceItem] = []
        for cik in self.ciks:
            r = http_get(f"https://data.sec.gov/submissions/CIK{cik.zfill(10)}.json", headers={"User-Agent": ua})
            d = r.json()
            recent = d.get("filings", {}).get("recent", {})
            for form, fdate, acc, doc in list(zip(recent.get("form", []), recent.get("filingDate", []),
                                                  recent.get("accessionNumber", []), recent.get("primaryDocument", []), strict=False))[:40]:
                url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{doc}"
                out.append(EvidenceItem(f"{d.get('name', cik)} {form} filed {fdate}", f"{form} filing by {d.get('name')} on {fdate}.",
                                        url, datetime.fromisoformat(fdate).replace(tzinfo=UTC), "filing", "SEC", 1.0,
                                        (d.get("tickers") or [None])[0]))
        return out

    def test_connection(self) -> tuple[bool, str]:
        ok, msg = self.configured()
        if not ok:
            return False, msg
        try:
            return True, f"{len(self.fetch_evidence())} filings retrieved"
        except ProviderError as e:
            return False, str(e)


class ConditionalProvider(BaseProvider):
    """Registry entry for sources that require a licence/permission we do not assume."""

    def __init__(self, info: ProviderInfo, how_to: str):
        self.info = info
        self.how_to = how_to

    def configured(self) -> tuple[bool, str]:
        return False, self.how_to

    def test_connection(self) -> tuple[bool, str]:
        return False, f"Not connected: {self.how_to}"


class StaticProvider(BaseProvider):
    def __init__(self, info: ProviderInfo, message: str):
        self.info = info
        self.message = message

    def test_connection(self) -> tuple[bool, str]:
        return True, self.message


def _f(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if x != x else x


def _parse_dt(v: str | None) -> datetime | None:
    if not v:
        return None
    try:
        dt = parsedate_to_datetime(v)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
