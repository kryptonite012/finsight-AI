"""Market data endpoints. Indicator formulas (all computed on adjusted closes, backward-looking):

  SMA_n   = mean(close[t-n+1..t])
  EMA_n   = alpha*close_t + (1-alpha)*EMA_{t-1}, alpha = 2/(n+1)
  RSI_14  = 100 - 100/(1 + avg_gain_14/avg_loss_14) (Wilder smoothing)
  VOL_20  = std(daily returns over 20 days) * sqrt(252)
  RET_1d  = close_t/close_{t-1} - 1
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd
from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select

from app.api.deps import DB, CurrentUser, Page, require_role
from app.core.errors import NotFound
from app.models import CorporateAction, CredibilityAssessment, MarketPrice, NewsArticle, Symbol, User
from app.models.news import ArticleTicker, SentimentAssessment
from app.schemas.common import JobRef
from app.services.backtesting.data import build_sentiment
from app.services.ingestion.universe import NIFTY50, NIFTY50_SNAPSHOT_DATE
from app.services.sentiment.aggregation import AggregationParams
from app.workers.queue import enqueue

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
            "provider_symbol": s.provider_symbol}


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
        stmt = stmt.where(select(MarketPrice.id).where(MarketPrice.symbol_id == Symbol.id).exists())
    stmt = stmt.order_by(Symbol.is_demo.desc(), Symbol.asset_type.desc(), Symbol.ticker)
    return page.apply(db, stmt, symbol_out)


def _quote(db: DB, s: Symbol) -> dict[str, Any]:
    rows = db.execute(select(MarketPrice).where(MarketPrice.symbol_id == s.id, MarketPrice.close.is_not(None))
                      .order_by(MarketPrice.trade_date.desc()).limit(2)).scalars().all()
    if not rows:
        return {"symbol": symbol_out(s), "available": False, "reason": "no price data imported"}
    last = rows[0]
    prev = rows[1] if len(rows) > 1 else None
    change = (last.close / prev.close - 1) if prev and prev.close else None
    return {"symbol": symbol_out(s), "available": True, "price": last.close, "trade_date": last.trade_date.isoformat(),
            "previous_close": prev.close if prev else None, "change_pct": change, "volume": last.volume, "provider": last.provider,
            "retrieved_at": last.retrieved_at.isoformat(), "currency": last.currency,
            "freshness": "synthetic (demo)" if last.is_demo else ("user upload" if s.exchange.startswith("USER-") else "end-of-day / delayed"),
            "is_demo": last.is_demo}


@router.get("/quotes")
def quotes(db: DB, user: CurrentUser, symbol_ids: str = Query(..., max_length=500)) -> list[dict]:
    ids = [int(x) for x in symbol_ids.split(",") if x.strip().isdigit()][:50]
    return [_quote(db, get_symbol(db, user, i)) for i in ids]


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
    rows = db.execute(select(MarketPrice).where(MarketPrice.symbol_id == s.id, MarketPrice.trade_date >= start - timedelta(days=120),
                                                MarketPrice.trade_date <= end).order_by(MarketPrice.trade_date)).scalars().all()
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
