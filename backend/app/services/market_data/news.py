"""Company and index news from Google News RSS search (public feed; headlines, publisher, link and timestamp).

Every company in the universe can be searched by name, so news is available for all ~5,000 listed companies,
not only those covered by the configured publisher feeds. Items are stored as ordinary ``NewsArticle`` rows and run
through the same sentiment + credibility pipeline as every other article, and explicitly linked to the queried
symbol (``ArticleTicker.method == "query"``).

Only the headline and the snippet Google provides are stored; linked articles are never scraped. Review Google's
terms before commercial use, or switch to a licensed news API (see docs/DATA_SOURCES.md).
"""

from __future__ import annotations

import logging
import re
import time
from datetime import timedelta
from typing import Any
from urllib.parse import quote_plus

import feedparser
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import ArticleTicker, DataSource, Symbol
from app.services.credibility.pipeline import process_article
from app.services.credibility.text import strip_html
from app.services.ingestion.http import ProviderError, http_get
from app.services.ingestion.providers import _parse_dt
from app.services.market_data.exchanges import BROWSER_UA
from app.services.market_data.indices import index_catalogue

log = logging.getLogger(__name__)

SEARCH_URL = "https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
SOURCE_KEY = "google_news"
NEWS_TTL = timedelta(minutes=20)
MAX_ITEMS = 40


def company_query(s: Symbol) -> str:
    if s.asset_type == "index":
        d = next((d for d in index_catalogue() if d.ticker == s.ticker), None)
        return f'"{d.news_query if d else s.name}" when:3d'
    name = re.sub(r"[\"()]", "", s.name).strip()
    return f'"{name}" (share OR stock OR shares OR results OR NSE OR BSE) when:30d'


def parse_feed(content: bytes) -> list[dict[str, Any]]:
    parsed = feedparser.parse(content)
    if parsed.bozo and not parsed.entries:
        raise ProviderError(f"unparseable news feed: {parsed.bozo_exception}")
    out = []
    for e in parsed.entries[:MAX_ITEMS]:
        src = e.get("source") or {}
        publisher = (src.get("title") if isinstance(src, dict) else None) or "Google News"
        title = strip_html(e.get("title", ""))
        suffix = f" - {publisher}"
        if title.endswith(suffix):
            title = title[: -len(suffix)]
        body = strip_html(e.get("summary", ""))
        if body.startswith(title):
            body = body[len(title):].strip(" - ")
        if body == publisher:
            body = ""
        if title:
            link = e.get("link")
            out.append({"title": title[:500], "body": body[:2000], "publisher": publisher[:200],
                        "url": link if link and len(link) <= 1000 else None,  # news_articles.url is VARCHAR(1000)
                        "published_at": _parse_dt(e.get("published") or e.get("updated"))})
    return out


def fetch_query(query: str) -> list[dict[str, Any]]:
    resp = http_get(SEARCH_URL.format(q=quote_plus(query)), headers={"User-Agent": BROWSER_UA}, retries=1, timeout=10)
    return parse_feed(resp.content)


def needs_refresh(s: Symbol) -> bool:
    return s.news_checked_at is None or s.news_checked_at < utcnow() - NEWS_TTL


def store_items(db: Session, s: Symbol, items: list[dict[str, Any]]) -> int:
    from app.services.ingestion.service import insert_article

    new = 0
    for it in items:
        a = insert_article(db, title=it["title"], body=it["body"], url=it["url"], publisher=it["publisher"], source_key=SOURCE_KEY,
                           published_at=it["published_at"], retrieval_method="google_news_rss")
        if a is None:
            continue
        db.add(ArticleTicker(article_id=a.id, symbol_id=s.id, relevance=0.8, method="query"))
        db.flush()
        process_article(db, a, [s] if s.asset_type == "equity" else [])
        new += 1
    return new


def refresh_symbol_news(db: Session, s: Symbol) -> dict[str, Any]:
    s.news_checked_at = utcnow()
    items = fetch_query(company_query(s))
    new = store_items(db, s, items)
    ds = db.scalar(select(DataSource).where(DataSource.key == SOURCE_KEY))
    if ds is not None:  # per-company refreshes are frequent: update health counters without a log row each time
        ds.last_attempt_at = ds.last_success_at = utcnow()
        ds.records_ingested += new
        ds.status, ds.consecutive_failures = "ok", 0
    return {"symbol_id": s.id, "fetched": len(items), "new": new}


def refresh_market_news(db: Session, tickers: list[str] | None = None) -> dict[str, Any]:
    t0 = time.perf_counter()
    wanted = tickers or ["NIFTY50", "SENSEX", "BANKNIFTY"]
    syms = list(db.scalars(select(Symbol).where(Symbol.asset_type == "index", Symbol.is_demo.is_(False), Symbol.ticker.in_(wanted))))
    new, errors = 0, []
    for s in syms:
        s.news_checked_at = utcnow()
        try:
            new += store_items(db, s, fetch_query(company_query(s)))
        except ProviderError as e:
            errors.append(f"{s.ticker}: {e}")
    if errors and not new:
        _touch_source(db, 0, t0, "; ".join(errors), ok=False)
        raise ProviderError("; ".join(errors))
    _touch_source(db, new, t0, f"market news: {new} new headlines")
    return {"new": new, "errors": errors}


def _touch_source(db: Session, n: int, t0: float, msg: str, ok: bool = True) -> None:
    from app.services.market_data.sync import _record

    _record(db, SOURCE_KEY, ok, msg, n, t0)
