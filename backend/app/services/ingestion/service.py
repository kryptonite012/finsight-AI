"""Ingestion orchestration: provider registry, health/freshness, circuit breaker, idempotent upserts."""

from __future__ import annotations

import logging
import time
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import utcnow
from app.models import (
    CorporateAction,
    DataSource,
    DataSourceLog,
    EvidenceDocument,
    MarketHoliday,
    MarketPrice,
    NewsArticle,
    Symbol,
)
from app.services.credibility.pipeline import process_article
from app.services.credibility.text import content_hash
from app.services.ingestion import demo as demo_mod
from app.services.ingestion.http import ProviderError
from app.services.ingestion.providers import (
    AlphaVantageProvider,
    BaseProvider,
    ConditionalProvider,
    NewsAPIProvider,
    ProviderInfo,
    RedditProvider,
    RSSProvider,
    SECEdgarProvider,
    StaticProvider,
    YFinanceProvider,
)
from app.services.ingestion.universe import NIFTY50

log = logging.getLogger(__name__)


@lru_cache
def sources_config() -> dict[str, Any]:
    d = get_settings().configs_dir
    for n in ("data_sources.yaml", "data_sources.example.yaml"):
        if (d / n).exists():
            return yaml.safe_load((d / n).read_text(encoding="utf-8")) or {}
    return {}


def provider_registry() -> dict[str, BaseProvider]:
    cfg = sources_config()
    reg: dict[str, BaseProvider] = {
        "demo": StaticProvider(ProviderInfo(
            "demo", "Synthetic demonstration dataset", "demo",
            f"Deterministic synthetic market data, news and announcements ({demo_mod.DEMO_VERSION}). Always available offline.",
            False, "static (versioned)", "Synthetic; contains no real market data."), "Synthetic dataset is bundled and always available"),
        "yfinance": YFinanceProvider(),
        "alpha_vantage": AlphaVantageProvider(),
        "rss": RSSProvider(cfg.get("rss_feeds", [])),
        "newsapi": NewsAPIProvider(),
        "reddit": RedditProvider(cfg.get("reddit", {}).get("subreddits", []), cfg.get("reddit", {}).get("limit", 50)),
        "sec_edgar": SECEdgarProvider(cfg.get("sec_edgar", {}).get("ciks", [])),
        "nse_bse_announcements": ConditionalProvider(ProviderInfo(
            "nse_bse_announcements", "NSE/BSE corporate announcements", "evidence",
            "Official exchange announcements as primary-source evidence.", True, "authorised dataset",
            "Automated scraping of exchange websites is not performed. Use an authorised data feed or upload announcement CSVs."),
            "Upload announcements as a dataset (kind=evidence) or configure an authorised vendor feed"),
        "sebi_orders": ConditionalProvider(ProviderInfo(
            "sebi_orders", "SEBI orders & regulatory documents", "evidence",
            "Public SEBI enforcement orders used as regulatory evidence.", True, "authorised dataset",
            "Import downloaded public orders via evidence CSV upload; respect SEBI website terms."),
            "Upload SEBI orders as an evidence CSV dataset"),
        "commercial_wires": ConditionalProvider(ProviderInfo(
            "commercial_wires", "Reuters / Bloomberg / Benzinga", "news",
            "Commercial newswires.", True, "licensed", "Requires a commercial licence; paywalls are never bypassed."),
            "Requires a commercial licence and vendor integration"),
        "user_upload": StaticProvider(ProviderInfo(
            "user_upload", "User-uploaded datasets", "upload", "CSV uploads (OHLCV, news, labelled news, evidence).",
            False, "on demand", "User responsible for rights to uploaded data."), "Uploads are available"),
    }
    from app.services.market_data.providers import market_providers

    reg.update(market_providers())
    return reg


def sync_sources(db: Session) -> list[DataSource]:
    cfg = sources_config().get("polling", {})
    out = []
    for key, p in provider_registry().items():
        ds = db.scalar(select(DataSource).where(DataSource.key == key))
        ok, msg = p.configured()
        if ds is None:
            ds = DataSource(key=key, name=p.info.name, category=p.info.category)
            db.add(ds)
        ds.name = p.info.name
        ds.category = p.info.category
        ds.description = p.info.description
        ds.requires_credentials = p.info.requires_credentials
        ds.configured = ok
        ds.cadence = p.info.cadence
        ds.terms_note = p.info.terms_note
        ds.rate_limit_info = p.info.rate_limit_info
        ds.poll_interval_minutes = int(cfg.get(f"{key}_minutes", ds.poll_interval_minutes or 1440))
        if not ok:
            ds.status = "unconfigured"
            ds.last_error = msg if isinstance(p, ConditionalProvider) or p.info.requires_credentials else ds.last_error
        elif ds.status in ("unconfigured", "unknown"):
            ds.status = "unknown" if key not in ("demo", "user_upload") else "ok"
        out.append(ds)
    db.flush()
    return out


def _log(db: Session, ds: DataSource, level: str, msg: str, records: int = 0, ms: int = 0) -> None:
    db.add(DataSourceLog(source_id=ds.id, at=utcnow(), level=level, message=msg[:2000], records=records, duration_ms=ms))


def _breaker(ds: DataSource) -> tuple[bool, str]:
    if ds.circuit_open_until and ds.circuit_open_until > utcnow():
        return False, f"circuit open until {ds.circuit_open_until.isoformat()} after {ds.consecutive_failures} failures"
    return True, ""


def _record_failure(db: Session, ds: DataSource, err: str, ms: int) -> None:
    cb = sources_config().get("circuit_breaker", {})
    ds.consecutive_failures += 1
    ds.last_error = err[:1000]
    ds.status = "down" if ds.consecutive_failures >= int(cb.get("failure_threshold", 3)) else "degraded"
    if ds.consecutive_failures >= int(cb.get("failure_threshold", 3)):
        ds.circuit_open_until = utcnow() + timedelta(minutes=int(cb.get("open_minutes", 30)))
    _log(db, ds, "error", err, 0, ms)


def _record_success(db: Session, ds: DataSource, n: int, ms: int, msg: str) -> None:
    ds.consecutive_failures = 0
    ds.circuit_open_until = None
    ds.last_success_at = utcnow()
    ds.last_error = None
    ds.status = "ok"
    ds.records_ingested += n
    _log(db, ds, "info", msg, n, ms)


def test_source(db: Session, key: str) -> dict[str, Any]:
    reg = provider_registry()
    if key not in reg:
        raise KeyError(key)
    ds = db.scalar(select(DataSource).where(DataSource.key == key))
    if ds is None:
        sync_sources(db)
        ds = db.scalar(select(DataSource).where(DataSource.key == key))
    t0 = time.perf_counter()
    ds.last_attempt_at = utcnow()
    ok, msg = reg[key].test_connection()
    ms = int((time.perf_counter() - t0) * 1000)
    if ok:
        ds.status = "ok" if ds.status != "down" else "degraded"
        _log(db, ds, "info", f"Connection test passed: {msg}", 0, ms)
    else:
        if ds.configured:
            ds.status = "degraded" if ds.consecutive_failures < 2 else "down"
        ds.last_error = msg[:1000]
        _log(db, ds, "warning", f"Connection test failed: {msg}", 0, ms)
    return {"ok": ok, "message": msg, "duration_ms": ms}


# ------------------------------------------------------------------------------- upserts
def upsert_symbol(db: Session, ticker: str, exchange: str, **kw: Any) -> Symbol:
    s = db.scalar(select(Symbol).where(Symbol.ticker == ticker, Symbol.exchange == exchange))
    if s is None:
        s = Symbol(ticker=ticker, exchange=exchange, name=kw.pop("name", ticker), **kw)
        db.add(s)
        db.flush()
    else:
        for k, v in kw.items():
            setattr(s, k, v)
    return s


def upsert_prices(db: Session, symbol: Symbol, rows: list[dict[str, Any]], provider: str, is_demo: bool) -> int:
    # One bar per date per symbol: dates already stored from another provider (e.g. an official bhavcopy) are kept
    existing = {d for (d,) in db.execute(select(MarketPrice.trade_date).where(MarketPrice.symbol_id == symbol.id)).all()}
    now = utcnow()
    n = 0
    for r in rows:
        if r["trade_date"] in existing:
            continue
        db.add(MarketPrice(symbol_id=symbol.id, trade_date=r["trade_date"], open=r.get("open"), high=r.get("high"), low=r.get("low"),
                           close=r.get("close"), adj_close=r.get("adj_close"), volume=r.get("volume"), currency=r.get("currency", symbol.currency),
                           provider=provider, retrieved_at=now, adjustment_status=r.get("adjustment_status", "raw+adj_close"),
                           quality_flags=r.get("quality_flags", []), is_demo=is_demo))
        n += 1
    return n


def insert_article(db: Session, *, title: str, body: str, url: str | None, publisher: str, source_key: str,
                   published_at: datetime | None, first_seen_at: datetime | None = None, retrieval_method: str,
                   is_demo: bool = False, demo_label: str | None = None, uploaded_by: int | None = None) -> NewsArticle | None:
    # private user submissions are deduplicated per submitter, so identical text from two users never collides
    h = content_hash(title, body if uploaded_by is None else f"{body}\x00private:{uploaded_by}")
    if db.scalar(select(NewsArticle.id).where(NewsArticle.content_hash == h)) is not None:
        return None
    now = utcnow()
    a = NewsArticle(title=title[:500], body=body, url=url or None, publisher=publisher[:200] or "unknown", source_key=source_key,
                    published_at=published_at, first_seen_at=first_seen_at or now, ingested_at=now, content_hash=h,
                    retrieval_method=retrieval_method, is_demo=is_demo, demo_label=demo_label, uploaded_by=uploaded_by,
                    processing_status="pending", pipeline_version=get_settings().pipeline_version)
    db.add(a)
    db.flush()
    return a


def insert_evidence(db: Session, *, title: str, body: str, url: str | None, published_at: datetime, first_seen_at: datetime | None,
                    doc_type: str, authority: str, authority_level: float, symbol_id: int | None, source_key: str, is_demo: bool) -> EvidenceDocument | None:
    h = content_hash(title, body + (url or ""))
    if db.scalar(select(EvidenceDocument.id).where(EvidenceDocument.content_hash == h)) is not None:
        return None
    e = EvidenceDocument(source_key=source_key, doc_type=doc_type, authority=authority, authority_level=authority_level,
                         symbol_id=symbol_id, title=title[:500], body=body, url=url, published_at=published_at,
                         first_seen_at=first_seen_at or utcnow(), content_hash=h, is_demo=is_demo)
    db.add(e)
    db.flush()
    return e


# ------------------------------------------------------------------------------- demo loading
def load_demo_dataset(db: Session, progress: Any = None) -> dict[str, int]:
    ds = demo_mod.generate_demo_dataset()
    for h in demo_mod.DEMO_HOLIDAYS:
        d = date.fromisoformat(h)
        if not db.scalar(select(MarketHoliday.id).where(MarketHoliday.exchange == demo_mod.DEMO_EXCHANGE, MarketHoliday.holiday_date == d)):
            db.add(MarketHoliday(exchange=demo_mod.DEMO_EXCHANGE, holiday_date=d, description="Synthetic demo holiday"))
    syms: dict[str, Symbol] = {}
    for tk, name, sector, aliases, _b, _v, cap in demo_mod.COMPANIES:
        syms[tk] = upsert_symbol(db, tk, demo_mod.DEMO_EXCHANGE, name=name, sector=sector, aliases=aliases, currency="INR",
                                 asset_type="equity", is_demo=True, index_memberships=[demo_mod.INDEX_TICKER],
                                 market_cap_bucket=cap, provider_symbol=tk)
    syms[demo_mod.INDEX_TICKER] = upsert_symbol(db, demo_mod.INDEX_TICKER, demo_mod.DEMO_EXCHANGE, name=demo_mod.INDEX_NAME,
                                                sector="Index", asset_type="index", is_demo=True, provider_symbol=demo_mod.INDEX_TICKER)
    n_prices = 0
    for tk, df in ds.prices.items():
        rows = [{"trade_date": r.date, "open": float(r.open), "high": float(r.high), "low": float(r.low), "close": float(r.close),
                 "adj_close": float(r.adj_close), "volume": float(r.volume)} for r in df.itertuples()]
        n_prices += upsert_prices(db, syms[tk], rows, "demo", True)
    for ca in ds.corporate_actions:
        s = syms[ca["ticker"]]
        exd = date.fromisoformat(ca["ex_date"])
        if not db.scalar(select(CorporateAction.id).where(CorporateAction.symbol_id == s.id, CorporateAction.ex_date == exd)):
            db.add(CorporateAction(symbol_id=s.id, ex_date=exd, action_type=ca["action_type"], ratio=ca["ratio"],
                                   description=ca["description"], provider="demo", retrieved_at=utcnow(), is_demo=True))
    db.flush()
    if progress:
        progress(0.2, f"{n_prices} synthetic price bars loaded")
    n_ev = 0
    for e in ds.evidence:
        if insert_evidence(db, title=e.title, body=e.body, url=e.url, published_at=e.published_at, first_seen_at=e.first_seen_at,
                           doc_type=e.doc_type, authority=e.authority, authority_level=1.0, symbol_id=syms[e.ticker].id,
                           source_key="demo", is_demo=True):
            n_ev += 1
    db.flush()
    equity_syms = [s for k, s in syms.items() if k != demo_mod.INDEX_TICKER]
    n_art = 0
    total = len(ds.articles)
    for i, a in enumerate(ds.articles):
        art = insert_article(db, title=a.title, body=a.body, url=a.url or None, publisher=a.publisher, source_key="demo",
                             published_at=a.published_at, first_seen_at=a.first_seen_at, retrieval_method="synthetic_generator",
                             is_demo=True, demo_label=a.label)
        if art is None:
            continue
        process_article(db, art, equity_syms)
        n_art += 1
        if progress and i % 25 == 0:
            progress(0.2 + 0.75 * i / max(total, 1), f"processed {i}/{total} synthetic articles")
            db.flush()
    src = db.scalar(select(DataSource).where(DataSource.key == "demo"))
    if src:
        _record_success(db, src, n_prices + n_art + n_ev, 0, f"Demo dataset {demo_mod.DEMO_VERSION} loaded")
        src.last_attempt_at = utcnow()
    return {"prices": n_prices, "articles": n_art, "evidence": n_ev}


# ------------------------------------------------------------------------------- real providers
def ensure_nifty_universe(db: Session) -> list[Symbol]:
    out = [upsert_symbol(db, t, "NSE", name=n, sector=s, currency="INR", provider_symbol=f"{t}.NS", is_demo=False,
                         index_memberships=["NIFTY50"], aliases=[n]) for t, n, s in NIFTY50]
    out.append(upsert_symbol(db, "NIFTY50", "NSE", name="NIFTY 50 Index", sector="Index", asset_type="index",
                             provider_symbol="^NSEI", is_demo=False))
    db.flush()
    return out


def run_market_import(db: Session, provider_key: str, tickers: list[str], start: date, end: date, progress: Any = None) -> dict[str, Any]:
    reg = provider_registry()
    p = reg.get(provider_key)
    if p is None or not hasattr(p, "fetch_history"):
        raise ValueError(f"{provider_key} is not a market-data provider")
    src = db.scalar(select(DataSource).where(DataSource.key == provider_key))
    if src is None:
        sync_sources(db)
        src = db.scalar(select(DataSource).where(DataSource.key == provider_key))
    allowed, why = _breaker(src)
    if not allowed:
        raise ProviderError(why)
    ok, msg = p.configured()
    if not ok:
        raise ProviderError(msg)
    universe = {s.ticker: s for s in ensure_nifty_universe(db)}
    inserted = 0
    errors: list[str] = []
    t0 = time.perf_counter()
    src.last_attempt_at = utcnow()
    for i, tk in enumerate(tickers):
        sym = universe.get(tk) or db.scalar(select(Symbol).where(Symbol.ticker == tk, Symbol.is_demo.is_(False)))
        if sym is None:
            errors.append(f"{tk}: unknown symbol")
            continue
        try:
            bars, actions = p.fetch_history(sym.provider_symbol or tk, start, end)  # type: ignore[attr-defined]
            inserted += upsert_prices(db, sym, [b.__dict__ | {"adjustment_status": "raw+adj_close" if b.adj_close else "unadjusted"} for b in bars],
                                      provider_key, False)
            for a in actions:
                if not db.scalar(select(CorporateAction.id).where(CorporateAction.symbol_id == sym.id, CorporateAction.ex_date == a["ex_date"],
                                                                 CorporateAction.action_type == a["action_type"])):
                    db.add(CorporateAction(symbol_id=sym.id, provider=provider_key, retrieved_at=utcnow(), **a))
            db.flush()
        except ProviderError as e:
            errors.append(f"{tk}: {e}")
        if progress:
            progress((i + 1) / len(tickers), f"{tk} done ({inserted} new bars)")
    ms = int((time.perf_counter() - t0) * 1000)
    if inserted == 0 and errors:
        _record_failure(db, src, "; ".join(errors)[:900], ms)
    else:
        _record_success(db, src, inserted, ms, f"Imported {inserted} bars for {len(tickers)} symbols; {len(errors)} errors")
    return {"inserted": inserted, "errors": errors}


def run_news_poll(db: Session, provider_key: str, progress: Any = None) -> dict[str, Any]:
    reg = provider_registry()
    p = reg.get(provider_key)
    if p is None or not hasattr(p, "fetch_news") and not hasattr(p, "fetch_evidence"):
        raise ValueError(f"{provider_key} is not a news/evidence provider")
    src = db.scalar(select(DataSource).where(DataSource.key == provider_key))
    allowed, why = _breaker(src)
    if not allowed:
        raise ProviderError(why)
    ok, msg = p.configured()
    if not ok:
        raise ProviderError(msg)
    t0 = time.perf_counter()
    src.last_attempt_at = utcnow()
    try:
        new = 0
        warnings: list[str] = []
        if hasattr(p, "fetch_evidence"):
            syms = {s.ticker: s for s in db.scalars(select(Symbol).where(Symbol.is_demo.is_(False)))}
            for e in p.fetch_evidence():  # type: ignore[attr-defined]
                sym = syms.get(e.ticker or "")
                if insert_evidence(db, title=e.title, body=e.body, url=e.url, published_at=e.published_at, first_seen_at=None,
                                   doc_type=e.doc_type, authority=e.authority, authority_level=e.authority_level,
                                   symbol_id=sym.id if sym else None, source_key=provider_key, is_demo=False):
                    new += 1
        else:
            items, warnings = p.fetch_news()  # type: ignore[attr-defined]
            symbols = list(db.scalars(select(Symbol).where(Symbol.is_demo.is_(False), Symbol.is_active.is_(True))))
            for it in items:
                a = insert_article(db, title=it.title, body=it.body, url=it.url, publisher=it.publisher, source_key=provider_key,
                                   published_at=it.published_at, retrieval_method=it.retrieval_method)
                if a:
                    process_article(db, a, symbols)
                    new += 1
        ms = int((time.perf_counter() - t0) * 1000)
        _record_success(db, src, new, ms, f"{new} new records" + (f"; warnings: {'; '.join(warnings)[:500]}" if warnings else ""))
        return {"new": new, "warnings": warnings}
    except ProviderError as e:
        _record_failure(db, src, str(e), int((time.perf_counter() - t0) * 1000))
        raise


def freshness(ds: DataSource) -> dict[str, Any]:
    if ds.last_success_at is None:
        return {"state": "never", "age_minutes": None}
    age = (datetime.now(UTC) - ds.last_success_at).total_seconds() / 60
    limit = max(ds.poll_interval_minutes, 1) * 2
    return {"state": "fresh" if age <= limit else "stale", "age_minutes": round(age, 1)}
