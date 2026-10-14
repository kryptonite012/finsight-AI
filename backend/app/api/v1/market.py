"""Market data endpoints. Indicator formulas (all computed on adjusted closes, backward-looking):

  SMA_n   = mean(close[t-n+1..t])
  EMA_n   = alpha*close_t + (1-alpha)*EMA_{t-1}, alpha = 2/(n+1)
  RSI_14  = 100 - 100/(1 + avg_gain_14/avg_loss_14) (Wilder smoothing)
  VOL_20  = std(daily returns over 20 days) * sqrt(252)
  RET_1d  = close_t/close_{t-1} - 1
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd
from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from sqlalchemy import case, func, or_, select

from app.api.deps import DB, CurrentUser, Page, require_role
from app.core.config import get_settings
from app.core.errors import AppError, NotFound
from app.core.events import audit
from app.db.base import utcnow
from app.models import (
    CorporateAction,
    CredibilityAssessment,
    Job,
    LiveQuote,
    MarketPrice,
    NewsArticle,
    Symbol,
    User,
)
from app.models.news import ArticleTicker, SentimentAssessment
from app.schemas.common import JobRef
from app.services.backtesting.data import build_sentiment
from app.services.ingestion.http import ProviderError
from app.services.ingestion.universe import NIFTY50, NIFTY50_SNAPSHOT_DATE
from app.services.market_data import exchanges as ex
from app.services.market_data import quotes as qsvc
from app.services.market_data.indices import HEADLINE, index_catalogue
from app.services.market_data.news import needs_refresh
from app.services.market_data.session import IST, market_status
from app.services.market_data.sync import ensure_indices, import_bhavcopy, sync_universe
from app.services.sentiment.aggregation import AggregationParams
from app.workers.queue import enqueue

log = logging.getLogger(__name__)

router = APIRouter(prefix="/market", tags=["market"])


def visible(user: User):  # type: ignore[no-untyped-def]
    return or_(~Symbol.exchange.like("USER-%"), Symbol.exchange == f"USER-{user.id}")


def get_symbol(db: DB, user: User, symbol_id: int) -> Symbol:
    s = db.get(Symbol, symbol_id)
    if s is None or (s.exchange.startswith("USER-") and s.exchange != f"USER-{user.id}"):
        raise NotFound("symbol not found")
    return s


def symbol_out(s: Symbol) -> dict[str, Any]:
    return {"id": s.id, "ticker": s.ticker, "exchange": s.exchange, "name": s.name, "sector": s.sector, "currency": s.currency,
            "asset_type": s.asset_type, "is_demo": s.is_demo, "index_memberships": s.index_memberships, "market_cap_bucket": s.market_cap_bucket,
            "provider_symbol": s.provider_symbol, "isin": s.isin, "bse_code": s.bse_code, "listed_on": s.listed_on or [],
            "series": s.series}


@router.get("/symbols")
def list_symbols(db: DB, user: CurrentUser, page: Page = Depends(), q: str = Query("", max_length=60),
                 mode: str = Query("all", pattern="^(all|demo|real|user)$"), asset_type: str | None = Query(None, pattern="^(equity|index)$"),
                 with_data: bool = False) -> dict:
    stmt = select(Symbol).where(visible(user), Symbol.is_active.is_(True))
    if q:
        like = f"%{q.lower()}%"
        from sqlalchemy import func

        stmt = stmt.where(or_(func.lower(Symbol.ticker).like(like), func.lower(Symbol.name).like(like)))
    if mode == "demo":
        stmt = stmt.where(Symbol.is_demo.is_(True))
    elif mode == "real":
        stmt = stmt.where(Symbol.is_demo.is_(False), ~Symbol.exchange.like("USER-%"))
    elif mode == "user":
        stmt = stmt.where(Symbol.exchange == f"USER-{user.id}")
    if asset_type:
        stmt = stmt.where(Symbol.asset_type == asset_type)
    if with_data:
        stmt = stmt.where(or_(select(MarketPrice.id).where(MarketPrice.symbol_id == Symbol.id).exists(),
                              select(LiveQuote.id).where(LiveQuote.symbol_id == Symbol.id).exists()))
    exact = case((func.upper(Symbol.ticker) == q.upper(), 0), (func.upper(Symbol.ticker).like(f"{q.upper()}%"), 1), else_=2) if q else None
    order = [exact] if exact is not None else []
    stmt = stmt.order_by(*order, Symbol.is_demo.desc(), Symbol.asset_type.desc(), Symbol.ticker)
    return page.apply(db, stmt, symbol_out)


def _quote(db: DB, s: Symbol) -> dict[str, Any]:
    """Latest known price: the live/official quote when it is at least as recent as the last stored daily bar."""
    rows = db.execute(select(MarketPrice).where(MarketPrice.symbol_id == s.id, MarketPrice.close.is_not(None))
                      .order_by(MarketPrice.trade_date.desc()).limit(2)).scalars().all()
    lq = None if s.is_demo else db.scalar(select(LiveQuote).where(LiveQuote.symbol_id == s.id))
    if lq is not None and (not rows or lq.as_of.astimezone(IST).date() >= rows[0].trade_date):
        lo = qsvc.quote_out(s, lq)
        return {"symbol": symbol_out(s), "available": True, "price": lq.price, "trade_date": lo["as_of"][:10],
                "previous_close": lq.prev_close, "change_pct": lq.change_pct, "volume": lq.volume, "provider": lq.source,
                "retrieved_at": lq.retrieved_at.isoformat(), "as_of": lo["as_of"], "currency": s.currency, "freshness": lo["freshness"],
                "kind": lq.kind, "is_demo": False}
    if not rows:
        return {"symbol": symbol_out(s), "available": False, "reason": "no price data yet"}
    last = rows[0]
    prev = rows[1] if len(rows) > 1 else None
    change = (last.close / prev.close - 1) if prev and prev.close else None
    return {"symbol": symbol_out(s), "available": True, "price": last.close, "trade_date": last.trade_date.isoformat(),
            "previous_close": prev.close if prev else None, "change_pct": change, "volume": last.volume, "provider": last.provider,
            "retrieved_at": last.retrieved_at.isoformat(), "currency": last.currency, "kind": "eod",
            "freshness": "synthetic (demo)" if last.is_demo else ("user upload" if s.exchange.startswith("USER-") else "end-of-day"),
            "is_demo": last.is_demo}


def refresh_live(db: DB, syms: list[Symbol], limit: int = qsvc.MAX_FETCH_PER_CALL) -> dict[str, Any]:
    """Best-effort refresh of stale quotes; provider failures never break the calling endpoint."""
    if not get_settings().live_quotes_enabled:
        return {"fetched": 0, "errors": {}}
    try:
        res = qsvc.refresh_quotes(db, syms, market_open=market_status(db)["is_open"], limit=limit)
        db.commit()
        return res
    except Exception as e:  # network/provider issues degrade to cached data
        log.warning("live quote refresh failed: %s", e)
        db.rollback()
        return {"fetched": 0, "errors": {"*": str(e)}}


@router.get("/quotes")
def quotes(db: DB, user: CurrentUser, symbol_ids: str = Query(..., max_length=500)) -> list[dict]:
    ids = [int(x) for x in symbol_ids.split(",") if x.strip().isdigit()][:50]
    syms = [get_symbol(db, user, i) for i in ids]
    refresh_live(db, syms)
    return [_quote(db, s) for s in syms]


def indicators(df: pd.DataFrame) -> pd.DataFrame:
    c = df["adj"]
    df["ret_1d"] = c.pct_change(fill_method=None)
    df["sma_20"] = c.rolling(20, min_periods=20).mean()
    df["sma_50"] = c.rolling(50, min_periods=50).mean()
    df["ema_20"] = c.ewm(span=20, adjust=False, min_periods=20).mean()
    delta = c.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    df["rsi_14"] = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    df["vol_20"] = df["ret_1d"].rolling(20, min_periods=20).std() * np.sqrt(252)
    return df


@router.get("/history")
def history(db: DB, user: CurrentUser, symbol_id: int, start: date | None = None, end: date | None = None) -> dict:
    s = get_symbol(db, user, symbol_id)
    end = end or date.today()
    start = start or end - timedelta(days=365 * 2)
    if (end - start).days > 365 * 15:
        start = end - timedelta(days=365 * 15)
    _maybe_backfill(db, s)
    rows = db.execute(select(MarketPrice).where(MarketPrice.symbol_id == s.id, MarketPrice.trade_date >= start - timedelta(days=120),
                                                MarketPrice.trade_date <= end).order_by(MarketPrice.trade_date)).scalars().all()
    rows = list({r.trade_date: r for r in rows}.values())  # one bar per date if several providers stored it
    if not rows:
        return {"symbol": symbol_out(s), "bars": [], "provider": None, "note": "No price data for this symbol and range"}
    df = pd.DataFrame([{"date": r.trade_date, "open": r.open, "high": r.high, "low": r.low, "close": r.close, "adj": r.adj_close or r.close,
                        "volume": r.volume, "flags": r.quality_flags, "provider": r.provider} for r in rows])
    df = indicators(df)
    df = df[df["date"] >= start]

    def f(v: Any) -> float | None:
        return None if v is None or (isinstance(v, float) and not np.isfinite(v)) else round(float(v), 6)

    bars = [{"date": r.date.isoformat(), "open": f(r.open), "high": f(r.high), "low": f(r.low), "close": f(r.close), "adj_close": f(r.adj),
             "volume": f(r.volume), "ret_1d": f(r.ret_1d), "sma_20": f(r.sma_20), "sma_50": f(r.sma_50), "ema_20": f(r.ema_20),
             "rsi_14": f(r.rsi_14), "vol_20": f(r.vol_20), "flags": r.flags} for r in df.itertuples()]
    return {"symbol": symbol_out(s), "bars": bars, "provider": rows[-1].provider, "is_demo": rows[-1].is_demo,
            "indicator_formulas": __doc__, "adjustment": "Indicators use adjusted close; candles show as-traded OHLC."}


def _maybe_backfill(db: DB, s: Symbol) -> None:
    """Fetch daily history on first view of a real symbol (at most every 12 h per symbol)."""
    if s.is_demo or s.exchange.startswith("USER-") or not get_settings().live_quotes_enabled:
        return
    if s.history_checked_at and s.history_checked_at > utcnow() - timedelta(hours=12):
        return
    n = db.scalar(select(func.count(MarketPrice.id)).where(MarketPrice.symbol_id == s.id)) or 0
    if n >= 200 and s.history_checked_at:
        return
    try:
        qsvc.backfill_daily_history(db, s, "5y" if n < 200 else "3mo")
        db.commit()
    except Exception as e:
        db.rollback()
        s = db.get(Symbol, s.id)
        s.history_checked_at = utcnow()
        db.commit()
        log.info("history backfill for %s failed: %s", s.ticker, e)


@router.get("/benchmarks")
def benchmarks(db: DB, user: CurrentUser, symbol_id: int | None = None, benchmark_id: int | None = None, start: date | None = None) -> dict:
    idx = [symbol_out(s) for s in db.scalars(select(Symbol).where(Symbol.asset_type == "index", visible(user)))]
    out: dict[str, Any] = {"benchmarks": idx}
    if symbol_id and benchmark_id:
        s, b = get_symbol(db, user, symbol_id), get_symbol(db, user, benchmark_id)
        start = start or date.today() - timedelta(days=730)

        def series(sym: Symbol) -> dict[str, float]:
            rows = db.execute(select(MarketPrice.trade_date, MarketPrice.adj_close, MarketPrice.close)
                              .where(MarketPrice.symbol_id == sym.id, MarketPrice.trade_date >= start).order_by(MarketPrice.trade_date)).all()
            return {d.isoformat(): (a or c) for d, a, c in rows if (a or c)}

        a, bs = series(s), series(b)
        common = sorted(set(a) & set(bs))
        if common:
            a0, b0 = a[common[0]], bs[common[0]]
            out["comparison"] = [{"date": d, "symbol": a[d] / a0 * 100, "benchmark": bs[d] / b0 * 100} for d in common]
            out["mixed_data_warning"] = s.is_demo != b.is_demo
    return out


@router.get("/corporate-actions")
def corporate_actions(db: DB, user: CurrentUser, symbol_id: int) -> list[dict]:
    s = get_symbol(db, user, symbol_id)
    return [{"id": c.id, "ex_date": c.ex_date.isoformat(), "action_type": c.action_type, "ratio": c.ratio, "amount": c.amount,
             "description": c.description, "provider": c.provider, "is_demo": c.is_demo}
            for c in db.scalars(select(CorporateAction).where(CorporateAction.symbol_id == s.id).order_by(CorporateAction.ex_date.desc()))]


@router.get("/sentiment-history")
def sentiment_history(db: DB, user: CurrentUser, symbol_id: int, days: int = Query(365, ge=30, le=2000)) -> dict:
    s = get_symbol(db, user, symbol_id)
    dates = [d for (d,) in db.execute(select(MarketPrice.trade_date).where(MarketPrice.symbol_id == s.id).order_by(MarketPrice.trade_date.desc()).limit(days)).all()][::-1]
    if not dates:
        return {"series": []}
    params = AggregationParams()
    S, C, cnt, _ = build_sentiment(db, [s], dates, params)
    return {"params": params.as_dict(), "series": [
        {"date": d.isoformat(), "weighted": round(float(S["weighted"][i, 0]), 4), "unfiltered": round(float(S["unfiltered"][i, 0]), 4),
         "credibility_confidence": None if np.isnan(C["weighted"][i, 0]) else round(float(C["weighted"][i, 0]), 4), "articles": int(cnt[i, 0])}
        for i, d in enumerate(dates)]}


@router.get("/symbols/{symbol_id}")
def symbol_detail(symbol_id: int, db: DB, user: CurrentUser) -> dict:
    return symbol_out(get_symbol(db, user, symbol_id))


@router.get("/symbols/{symbol_id}/summary")
def symbol_summary(symbol_id: int, db: DB, user: CurrentUser) -> dict:
    s = get_symbol(db, user, symbol_id)
    news = db.execute(select(NewsArticle, CredibilityAssessment.status, SentimentAssessment.label)
                      .join(ArticleTicker, ArticleTicker.article_id == NewsArticle.id)
                      .outerjoin(CredibilityAssessment, CredibilityAssessment.article_id == NewsArticle.id)
                      .outerjoin(SentimentAssessment, SentimentAssessment.article_id == NewsArticle.id)
                      .where(ArticleTicker.symbol_id == s.id).order_by(NewsArticle.first_seen_at.desc(), CredibilityAssessment.id.desc()).limit(30)).all()
    seen: set[int] = set()
    items = []
    for a, st, lab in news:
        if a.id in seen:
            continue
        seen.add(a.id)
        items.append({"id": a.id, "title": a.title, "publisher": a.publisher, "first_seen_at": a.first_seen_at.isoformat(),
                      "credibility_status": st, "sentiment": lab, "is_demo": a.is_demo})
    return {"symbol": symbol_out(s), "quote": _quote(db, s), "news": items[:10]}


@router.get("/universe/nifty50")
def nifty_universe(_: CurrentUser) -> dict:
    return {"snapshot": NIFTY50_SNAPSHOT_DATE, "survivorship_note": "Static constituent snapshot; historical membership not included.",
            "constituents": [{"ticker": t, "name": n, "sector": s} for t, n, s in NIFTY50]}


@router.post("/import", response_model=JobRef, status_code=202)
def import_history(body: dict, db: DB, user: User = Depends(require_role("admin", "analyst"))) -> JobRef:
    provider = str(body.get("provider", "yfinance"))
    tickers = [str(t).upper() for t in body.get("tickers") or [t for t, _, _ in NIFTY50]][:60]
    start = date.fromisoformat(str(body.get("start", (date.today() - timedelta(days=365 * 5)).isoformat())))
    end = date.fromisoformat(str(body.get("end", date.today().isoformat())))
    if start >= end:
        from app.core.errors import AppError

        raise AppError("start must be before end", status_code=422)
    job = enqueue(db, "market_import", {"provider": provider, "tickers": tickers, "start": start.isoformat(), "end": end.isoformat()},
                  user_id=user.id, title=f"Import {len(tickers)} symbols from {provider}", resource_ref=f"source:{provider}")
    db.commit()
    return JobRef(job_id=job.id, status=job.status)


# =============================================================================== live market
def _real_scope():  # type: ignore[no-untyped-def]
    return (Symbol.is_demo.is_(False), Symbol.is_active.is_(True), Symbol.exchange.in_(["NSE", "BSE"]))


@router.get("/status")
def status(db: DB, _: CurrentUser) -> dict:
    out = market_status(db)
    eq = db.scalar(select(func.count(Symbol.id)).where(*_real_scope(), Symbol.asset_type == "equity")) or 0
    priced = db.scalar(select(func.count(LiveQuote.id)).join(Symbol, Symbol.id == LiveQuote.symbol_id)
                       .where(*_real_scope(), Symbol.asset_type == "equity")) or 0
    last_eod = db.scalar(select(func.max(MarketPrice.trade_date)).where(MarketPrice.provider.in_(["nse_bhavcopy", "bse_bhavcopy"])))
    return out | {"universe": {"equities": int(eq), "with_price": int(priced), "last_official_close": last_eod.isoformat() if last_eod else None},
                  "live_quotes_enabled": get_settings().live_quotes_enabled}


@router.get("/indices")
def indices(db: DB, _: CurrentUser, group: str = Query("all", pattern="^(all|headline|broad|sectoral|volatility)$")) -> dict:
    syms = {s.ticker: s for s in db.scalars(select(Symbol).where(Symbol.asset_type == "index", Symbol.is_demo.is_(False)))}
    if len(syms) < len(index_catalogue()):
        ensure_indices(db)
        db.commit()
        syms = {s.ticker: s for s in db.scalars(select(Symbol).where(Symbol.asset_type == "index", Symbol.is_demo.is_(False)))}
    defs = index_catalogue()
    if group == "headline":
        defs = sorted([d for d in defs if d.ticker in HEADLINE], key=lambda d: HEADLINE.index(d.ticker))
    elif group != "all":
        defs = [d for d in defs if d.group == group]
    chosen = [syms[d.ticker] for d in defs if d.ticker in syms]
    refresh_live(db, chosen)
    lqs = {q.symbol_id: q for q in db.scalars(select(LiveQuote).where(LiveQuote.symbol_id.in_([s.id for s in chosen])))}
    return {"items": [qsvc.quote_out(s, lqs.get(s.id)) | {"group": d.group}
                      for d, s in ((d, syms[d.ticker]) for d in defs if d.ticker in syms)],
            "label": "Index values: unofficial intraday quotes, may be delayed"}


@router.get("/live-quotes")
def live_quotes(db: DB, user: CurrentUser, symbol_ids: str = Query(..., max_length=1200)) -> list[dict]:
    ids = [int(x) for x in symbol_ids.split(",") if x.strip().isdigit()][:100]
    syms = [get_symbol(db, user, i) for i in ids]
    refresh_live(db, syms)
    lqs = {q.symbol_id: q for q in db.scalars(select(LiveQuote).where(LiveQuote.symbol_id.in_(ids)))}
    return [qsvc.quote_out(s, lqs.get(s.id)) for s in syms]


SCREENER_SORTS = {
    "change_pct": LiveQuote.change_pct, "price": LiveQuote.price, "volume": LiveQuote.volume, "value": LiveQuote.value_traded,
    "ticker": Symbol.ticker, "name": Symbol.name,
}


@router.get("/screener")
def screener(db: DB, _: CurrentUser, page: Page = Depends(), q: str = Query("", max_length=60),
             exchange: str = Query("", pattern="^(|NSE|BSE)$"), sector: str = Query("", max_length=100),
             sort: str = Query("ticker", max_length=20), direction: str = Query("asc", pattern="^(asc|desc)$"),
             priced_only: bool = False, min_price: float | None = None, max_price: float | None = None) -> dict:
    """All listed equities with their latest quote (server-side filter / sort / pagination)."""
    stmt = (select(Symbol, LiveQuote).outerjoin(LiveQuote, LiveQuote.symbol_id == Symbol.id)
            .where(*_real_scope(), Symbol.asset_type == "equity"))
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(or_(func.lower(Symbol.ticker).like(like), func.lower(Symbol.name).like(like), Symbol.isin == q.upper(),
                              Symbol.bse_code == q))
    if exchange == "NSE":
        stmt = stmt.where(Symbol.exchange == "NSE")
    elif exchange == "BSE":
        stmt = stmt.where(Symbol.bse_code.is_not(None))  # every BSE-listed company carries its BSE scrip code
    if sector:
        stmt = stmt.where(Symbol.sector == sector)
    if priced_only or sort in ("change_pct", "price", "volume", "value"):
        stmt = stmt.where(LiveQuote.id.is_not(None))
    if min_price is not None:
        stmt = stmt.where(LiveQuote.price >= min_price)
    if max_price is not None:
        stmt = stmt.where(LiveQuote.price <= max_price)
    col = SCREENER_SORTS.get(sort, Symbol.ticker)
    ordered = col.desc() if direction == "desc" else col.asc()
    stmt = stmt.order_by(col.is_(None), ordered, Symbol.ticker)

    def row(r: Any) -> dict:
        s, lq = r
        return symbol_out(s) | {"quote": qsvc.quote_out(s, lq)}

    return page.apply(db, stmt, row)


@router.get("/sectors")
def sectors(db: DB, _: CurrentUser) -> dict:
    """Breadth (advances/declines) and average move by sector for the latest session's quotes."""
    latest = db.scalar(select(func.max(LiveQuote.as_of)).join(Symbol, Symbol.id == LiveQuote.symbol_id)
                       .where(*_real_scope(), Symbol.asset_type == "equity"))
    if latest is None:
        return {"session_start": None, "breadth": None, "sectors": []}
    start = latest - timedelta(hours=18)
    base = (select(Symbol.sector, LiveQuote.change_pct).join(LiveQuote, LiveQuote.symbol_id == Symbol.id)
            .where(*_real_scope(), Symbol.asset_type == "equity", LiveQuote.as_of >= start, LiveQuote.change_pct.is_not(None)))
    rows = db.execute(base).all()
    adv = sum(1 for _, c in rows if c > 0)
    dec = sum(1 for _, c in rows if c < 0)
    agg: dict[str, list[float]] = {}
    for sec, c in rows:
        agg.setdefault(sec or "Unclassified", []).append(c)
    secs = sorted(({"sector": k, "count": len(v), "avg_change_pct": float(np.mean(v)), "median_change_pct": float(np.median(v)),
                    "advances": sum(1 for x in v if x > 0), "declines": sum(1 for x in v if x < 0)} for k, v in agg.items() if len(v) >= 3),
                  key=lambda x: -x["count"])
    return {"session_start": start.isoformat(), "latest_quote_at": latest.isoformat(),
            "breadth": {"advances": adv, "declines": dec, "unchanged": len(rows) - adv - dec, "total": len(rows)},
            "sectors": secs[:40]}


@router.get("/movers")
def movers(db: DB, _: CurrentUser, kind: str = Query("gainers", pattern="^(gainers|losers|active)$"),
           exchange: str = Query("", pattern="^(|NSE|BSE)$"), limit: int = Query(10, ge=1, le=50),
           min_price: float = Query(10.0, ge=0)) -> dict:
    """Top gainers / losers / most active by traded value among quotes from the latest session.
    Penny stocks below ``min_price`` and thinly traded names (volume < 10,000) are excluded."""
    latest = db.scalar(select(func.max(LiveQuote.as_of)).join(Symbol, Symbol.id == LiveQuote.symbol_id)
                       .where(*_real_scope(), Symbol.asset_type == "equity"))
    if latest is None:
        return {"items": [], "as_of": None}
    stmt = (select(Symbol, LiveQuote).join(LiveQuote, LiveQuote.symbol_id == Symbol.id)
            .where(*_real_scope(), Symbol.asset_type == "equity", LiveQuote.as_of >= latest - timedelta(hours=18),
                   LiveQuote.price >= min_price, LiveQuote.change_pct.is_not(None), func.coalesce(LiveQuote.volume, 0) >= 10_000))
    if exchange:
        stmt = stmt.where(Symbol.exchange == exchange)
    if kind == "gainers":
        stmt = stmt.order_by(LiveQuote.change_pct.desc())
    elif kind == "losers":
        stmt = stmt.order_by(LiveQuote.change_pct.asc())
    else:
        stmt = stmt.order_by(func.coalesce(LiveQuote.value_traded, LiveQuote.volume * LiveQuote.price).desc())
    return {"as_of": latest.isoformat(), "items": [symbol_out(s) | {"quote": qsvc.quote_out(s, lq)}
                                                   for s, lq in db.execute(stmt.limit(limit)).all()]}


@router.get("/sector-list")
def sector_list(db: DB, _: CurrentUser) -> list[dict]:
    rows = db.execute(select(Symbol.sector, func.count(Symbol.id)).where(*_real_scope(), Symbol.asset_type == "equity", Symbol.sector != "")
                      .group_by(Symbol.sector).order_by(func.count(Symbol.id).desc())).all()
    return [{"sector": s, "count": int(n)} for s, n in rows]


@router.get("/intraday")
def intraday(db: DB, user: CurrentUser, symbol_id: int, range: str = Query("1d", pattern="^(1d|5d|1mo)$")) -> dict:
    s = get_symbol(db, user, symbol_id)
    if s.is_demo or s.exchange.startswith("USER-"):
        return {"available": False, "reason": "Intraday data exists only for real listed symbols", "bars": []}
    if not get_settings().live_quotes_enabled:
        return {"available": False, "reason": "Live quotes are disabled on this server (LIVE_QUOTES_ENABLED=false)", "bars": []}
    interval = {"1d": "5m", "5d": "15m", "1mo": "1h"}[range]
    try:
        data = qsvc.intraday_series(s, range, interval)
    except ProviderError as e:
        return {"available": False, "reason": f"Intraday provider unavailable: {e}", "bars": []}
    return {"available": True, "symbol": symbol_out(s)} | data


def news_item(a: NewsArticle, status: str | None, label: str | None, score: float | None = None) -> dict:
    return {"id": a.id, "title": a.title, "summary": a.body[:300], "publisher": a.publisher, "url": a.url,
            "published_at": a.published_at.isoformat() if a.published_at else None, "first_seen_at": a.first_seen_at.isoformat(),
            "credibility_status": status, "sentiment": label, "polarity": score, "source_key": a.source_key, "is_demo": a.is_demo}


def _news_rows(db: DB, stmt: Any, limit: int) -> list[dict]:
    rows = db.execute(stmt.add_columns(CredibilityAssessment.status, SentimentAssessment.label, SentimentAssessment.polarity)
                      .outerjoin(CredibilityAssessment, CredibilityAssessment.article_id == NewsArticle.id)
                      .outerjoin(SentimentAssessment, SentimentAssessment.article_id == NewsArticle.id)
                      .order_by(func.coalesce(NewsArticle.published_at, NewsArticle.first_seen_at).desc(), CredibilityAssessment.id.desc())
                      .limit(limit * 4)).all()
    seen: set[int] = set()
    out = []
    for a, st, lab, pol in rows:
        if a.id in seen:
            continue
        seen.add(a.id)
        out.append(news_item(a, st, lab, pol))
        if len(out) >= limit:
            break
    return out


@router.get("/symbols/{symbol_id}/news")
def symbol_news(symbol_id: int, db: DB, user: CurrentUser, limit: int = Query(30, ge=1, le=100), refresh: bool = True) -> dict:
    """Stored news for a company or index. A background refresh is queued when the cache is older than 20 minutes."""
    s = get_symbol(db, user, symbol_id)
    refreshing = False
    if refresh and not s.is_demo and not s.exchange.startswith("USER-") and get_settings().live_quotes_enabled and needs_refresh(s):
        ref = f"news:{s.id}"
        running = db.scalar(select(Job.id).where(Job.job_type == "company_news", Job.resource_ref == ref,
                                                 Job.status.in_(["queued", "running"])).limit(1))
        if running is None:
            enqueue(db, "company_news", {"symbol_id": s.id}, user_id=None, title=f"News for {s.ticker}", resource_ref=ref)
            db.commit()
        refreshing = True
    stmt = select(NewsArticle).join(ArticleTicker, ArticleTicker.article_id == NewsArticle.id).where(ArticleTicker.symbol_id == s.id)
    return {"symbol": symbol_out(s), "refreshing": refreshing, "checked_at": s.news_checked_at.isoformat() if s.news_checked_at else None,
            "items": _news_rows(db, stmt, limit),
            "note": "Headlines from public feeds, each scored for sentiment and credibility. Open the source to read the full article."}


@router.get("/news")
def market_news(db: DB, _: CurrentUser, limit: int = Query(30, ge=1, le=100), scope: str = Query("market", pattern="^(market|all)$")) -> dict:
    """Latest real (non-demo) market news: publisher feeds plus index headlines."""
    stmt = select(NewsArticle).where(NewsArticle.is_demo.is_(False), NewsArticle.uploaded_by.is_(None))
    if scope == "market":
        idx = select(ArticleTicker.article_id).join(Symbol, Symbol.id == ArticleTicker.symbol_id).where(Symbol.asset_type == "index")
        stmt = stmt.where(or_(NewsArticle.source_key.in_(["rss", "newsapi"]), NewsArticle.id.in_(idx)))
    return {"items": _news_rows(db, stmt, limit)}


# ------------------------------------------------------------------------------- admin: universe & EOD
@router.post("/universe/sync", response_model=JobRef, status_code=202)
def universe_sync(db: DB, user: User = Depends(require_role("admin"))) -> JobRef:
    job = enqueue(db, "universe_sync", {"eod_sessions": 5}, user_id=user.id, title="Sync NSE/BSE listed companies",
                  resource_ref="source:exchange_master")
    db.commit()
    return JobRef(job_id=job.id, status=job.status)


@router.post("/eod/import", response_model=JobRef, status_code=202)
def eod_import(body: dict, db: DB, user: User = Depends(require_role("admin"))) -> JobRef:
    n = max(1, min(int(body.get("sessions", 1)), 60))
    job = enqueue(db, "eod_import", {"sessions": n}, user_id=user.id, title=f"Import official closes ({n} session(s))",
                  resource_ref="source:exchange_eod")
    db.commit()
    return JobRef(job_id=job.id, status=job.status)


async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read(get_settings().upload_limit() + 1)
    if len(data) > get_settings().upload_limit():
        raise AppError("File too large", status_code=413, code="too_large")
    if not data:
        raise AppError("Empty file", status_code=422)
    return data


@router.post("/universe/upload")
async def universe_upload(db: DB, kind: str = Form(..., pattern="^(nse|bse)$"), file: UploadFile = File(...),
                          user: User = Depends(require_role("admin"))) -> dict:
    """Upload NSE ``EQUITY_L.csv`` / ``SME_EQUITY_L.csv`` or the BSE scrip list (CSV or JSON) when the server cannot reach the exchanges."""
    data = await _read_upload(file)
    try:
        rows = ex.parse_nse_equity_list(data) if kind == "nse" else ex.parse_bse_scrip_list(data)
    except (ProviderError, ValueError) as e:
        raise AppError(f"Could not parse file: {e}", status_code=422, code="parse_error")
    res = sync_universe(db, rows if kind == "nse" else None, rows if kind == "bse" else None)
    audit(db, "market.universe.upload", user_id=user.id, details={"kind": kind, "rows": len(rows)} | res)
    db.commit()
    return {"rows": len(rows)} | res


@router.post("/eod/upload")
async def eod_upload(db: DB, exchange: str = Form(..., pattern="^(NSE|BSE)$"), file: UploadFile = File(...),
                     user: User = Depends(require_role("admin"))) -> dict:
    """Upload an official NSE/BSE bhavcopy (CSV or the exchange's ZIP)."""
    data = await _read_upload(file)
    try:
        rows = ex.parse_bhavcopy(data, exchange)
    except Exception as e:  # corrupt zip / CSV errors are user input problems, reported as 422
        raise AppError(f"Could not parse bhavcopy: {e}", status_code=422, code="parse_error")
    res = import_bhavcopy(db, rows)
    audit(db, "market.eod.upload", user_id=user.id, details=res)
    db.commit()
    return res
