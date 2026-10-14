"""Intraday quotes, intraday series and daily history from the Yahoo Finance chart endpoint.

Freshness and labelling:
  * Yahoo quotes for NSE/BSE are unofficial and may be delayed. Every quote carries its exchange timestamp
    (``as_of``) and the time this system fetched it (``retrieved_at``); the UI shows both.
  * Official end-of-day closes come from the exchange bhavcopies (see ``eod.py``) and are labelled ``eod``.
  * Nothing is interpolated or invented. A symbol the provider cannot serve is reported as unavailable.

Quotes are cached in the ``live_quotes`` table. A request only refetches symbols whose cached quote is older than
the freshness budget (shorter while the market is open), and the per-request fan-out is bounded.

For commercial use, replace this provider with a licensed real-time feed (see docs/DATA_SOURCES.md); the rest of
the platform only depends on ``LiveQuote`` rows.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import LiveQuote, MarketPrice, Symbol
from app.services.ingestion.http import ProviderError, http_get
from app.services.market_data.exchanges import BROWSER_UA
from app.services.market_data.session import IST

log = logging.getLogger(__name__)

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
SOURCE = "yahoo_chart"
HISTORY_PROVIDER = "yahoo_chart"
MAX_FETCH_PER_CALL = 60
CONCURRENCY = 8
OPEN_TTL_SECONDS = 20
CLOSED_TTL_SECONDS = 15 * 60

_series_cache: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}
_cache_lock = threading.Lock()


@dataclass
class QuoteData:
    price: float
    prev_close: float | None
    open: float | None
    high: float | None
    low: float | None
    volume: float | None
    as_of: datetime
    week52_high: float | None
    week52_low: float | None
    currency: str


def provider_symbol(s: Symbol) -> str:
    if s.provider_symbol:
        return s.provider_symbol
    if s.exchange == "BSE" and s.bse_code:
        return f"{s.bse_code}.BO"
    return f"{s.ticker}.NS"


def _f(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None


def fetch_chart(sym: str, range_: str = "1d", interval: str = "5m", client: httpx.Client | None = None) -> dict[str, Any]:
    resp = http_get(CHART_URL.format(sym=sym), params={"range": range_, "interval": interval, "includePrePost": "false"},
                    headers={"User-Agent": BROWSER_UA, "Accept": "application/json"}, timeout=8, retries=1, client=client)
    try:
        data = resp.json()
    except ValueError as e:
        raise ProviderError(f"non-JSON chart response for {sym}") from e
    chart = data.get("chart") or {}
    if chart.get("error"):
        raise ProviderError(f"{sym}: {(chart['error'] or {}).get('description', 'provider error')}")
    res = chart.get("result") or []
    if not res:
        raise ProviderError(f"{sym}: no chart result")
    return res[0]


def parse_quote(result: dict[str, Any]) -> QuoteData:
    meta = result.get("meta") or {}
    price = _f(meta.get("regularMarketPrice"))
    ts = meta.get("regularMarketTime")
    if price is None or not ts:
        raise ProviderError(f"{meta.get('symbol', '?')}: quote has no price")
    q = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    opens = [x for x in (q.get("open") or []) if x is not None]
    prev = _f(meta.get("previousClose")) or _f(meta.get("chartPreviousClose"))
    return QuoteData(
        price=price, prev_close=prev, open=_f(opens[0]) if opens else None,
        high=_f(meta.get("regularMarketDayHigh")), low=_f(meta.get("regularMarketDayLow")),
        volume=_f(meta.get("regularMarketVolume")), as_of=datetime.fromtimestamp(int(ts), UTC),
        week52_high=_f(meta.get("fiftyTwoWeekHigh")), week52_low=_f(meta.get("fiftyTwoWeekLow")),
        currency=str(meta.get("currency") or "INR"),
    )


def parse_series(result: dict[str, Any]) -> list[dict[str, Any]]:
    ts = result.get("timestamp") or []
    q = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    adj = ((result.get("indicators") or {}).get("adjclose") or [{}])[0].get("adjclose") or []

    def at(arr: list[Any] | None, i: int) -> float | None:
        return _f(arr[i]) if arr and i < len(arr) else None

    out = []
    for i, t in enumerate(ts):
        c = at(q.get("close"), i)
        if c is None:
            continue
        out.append({"t": int(t), "open": at(q.get("open"), i), "high": at(q.get("high"), i), "low": at(q.get("low"), i),
                    "close": c, "volume": at(q.get("volume"), i), "adj_close": at(adj, i)})
    return out


# ------------------------------------------------------------------------------------- quote cache
def _ttl(market_open: bool) -> int:
    return OPEN_TTL_SECONDS if market_open else CLOSED_TTL_SECONDS


def _store(db: Session, s: Symbol, q: QuoteData) -> LiveQuote:
    lq = db.scalar(select(LiveQuote).where(LiveQuote.symbol_id == s.id))
    if lq is None:
        lq = LiveQuote(symbol_id=s.id, price=q.price, as_of=q.as_of, retrieved_at=utcnow(), source=SOURCE)
        db.add(lq)
    elif lq.kind == "eod" and lq.as_of > q.as_of:
        lq.retrieved_at = utcnow()  # official close is newer than the provider's quote; keep it
        return lq
    change = (q.price - q.prev_close) if q.prev_close else None
    lq.price, lq.prev_close, lq.open, lq.high, lq.low, lq.volume = q.price, q.prev_close, q.open, q.high, q.low, q.volume
    lq.change = change
    lq.change_pct = (change / q.prev_close) if change is not None and q.prev_close else None
    lq.week52_high, lq.week52_low = q.week52_high, q.week52_low
    lq.value_traded = None
    lq.as_of, lq.retrieved_at, lq.source, lq.kind = q.as_of, utcnow(), SOURCE, "delayed"
    return lq


def refresh_quotes(db: Session, symbols: list[Symbol], *, market_open: bool, force: bool = False,
                   limit: int = MAX_FETCH_PER_CALL) -> dict[str, Any]:
    """Refetch stale quotes for real (non-demo, non-upload) symbols. Returns counts and per-symbol errors."""
    real = [s for s in symbols if not s.is_demo and not s.exchange.startswith("USER-")]
    if not real:
        return {"fetched": 0, "errors": {}}
    cached = {lq.symbol_id: lq for lq in db.scalars(select(LiveQuote).where(LiveQuote.symbol_id.in_([s.id for s in real])))}
    cutoff = utcnow() - timedelta(seconds=_ttl(market_open))
    stale = [s for s in real if force or s.id not in cached or cached[s.id].retrieved_at < cutoff][:limit]
    if not stale:
        return {"fetched": 0, "errors": {}}
    results: dict[int, QuoteData | str] = {}

    with httpx.Client(timeout=8, follow_redirects=True) as client:
        def work(s: Symbol) -> tuple[int, QuoteData | str]:
            try:
                return s.id, parse_quote(fetch_chart(provider_symbol(s), "1d", "5m", client))
            except ProviderError as e:
                return s.id, str(e)

        with ThreadPoolExecutor(max_workers=min(CONCURRENCY, len(stale))) as ex:
            for sid, r in ex.map(work, stale):
                results[sid] = r
    errors: dict[int, str] = {}
    by_id = {s.id: s for s in stale}
    for sid, r in results.items():
        if isinstance(r, str):
            errors[sid] = r
        else:
            _store(db, by_id[sid], r)
    db.flush()
    if errors:
        log.info("quote refresh: %d ok, %d failed (e.g. %s)", len(results) - len(errors), len(errors), next(iter(errors.values())))
    return {"fetched": len(results) - len(errors), "errors": errors}


def quote_out(s: Symbol, lq: LiveQuote | None) -> dict[str, Any]:
    base = {"symbol_id": s.id, "ticker": s.ticker, "name": s.name, "exchange": s.exchange, "asset_type": s.asset_type,
            "sector": s.sector, "is_demo": s.is_demo}
    if lq is None:
        return base | {"available": False}
    delay = (lq.retrieved_at - lq.as_of).total_seconds()
    return base | {
        "available": True, "price": lq.price, "prev_close": lq.prev_close, "open": lq.open, "high": lq.high, "low": lq.low,
        "change": lq.change, "change_pct": lq.change_pct, "volume": lq.volume, "value_traded": lq.value_traded,
        "week52_high": lq.week52_high, "week52_low": lq.week52_low, "as_of": lq.as_of.isoformat(),
        "retrieved_at": lq.retrieved_at.isoformat(), "source": lq.source, "kind": lq.kind,
        "freshness": "official end-of-day close" if lq.kind == "eod" else
                     f"intraday, unofficial (exchange time {lq.as_of.astimezone(IST).strftime('%d %b %H:%M')} IST)",
        "age_seconds": max(0, int(delay)),
    }


# ------------------------------------------------------------------------------------- series
def intraday_series(s: Symbol, range_: str = "1d", interval: str = "5m") -> dict[str, Any]:
    """Intraday bars, cached in-process for 30 s per (symbol, range, interval)."""
    key = (provider_symbol(s), range_, interval)
    now = time.monotonic()
    with _cache_lock:
        hit = _series_cache.get(key)
        if hit and now - hit[0] < 30:
            return hit[1]
    res = fetch_chart(key[0], range_, interval)
    q = parse_quote(res)
    out = {"bars": parse_series(res), "quote": q.__dict__ | {"as_of": q.as_of.isoformat()},
           "interval": interval, "range": range_, "source": SOURCE, "label": "Intraday, unofficial and possibly delayed"}
    with _cache_lock:
        if len(_series_cache) > 2000:
            _series_cache.clear()
        _series_cache[key] = (now, out)
    return out


def backfill_daily_history(db: Session, s: Symbol, range_: str = "5y") -> int:
    """Insert missing daily bars from the provider (dates already stored from any provider are kept as is)."""
    res = fetch_chart(provider_symbol(s), range_, "1d")
    have = {d for (d,) in db.execute(select(MarketPrice.trade_date).where(MarketPrice.symbol_id == s.id)).all()}
    now = utcnow()
    n = 0
    today_ist = datetime.now(IST).date()
    for b in parse_series(res):
        d: date = datetime.fromtimestamp(b["t"], IST).date()
        if d in have or d >= today_ist:  # today's bar is still forming; the bhavcopy provides the official close
            continue
        have.add(d)
        db.add(MarketPrice(symbol_id=s.id, trade_date=d, open=b["open"], high=b["high"], low=b["low"], close=b["close"],
                           adj_close=b["adj_close"], volume=b["volume"], currency=s.currency or "INR", provider=HISTORY_PROVIDER,
                           retrieved_at=now, adjustment_status="raw+adj_close" if b["adj_close"] else "unadjusted",
                           quality_flags=[], is_demo=False))
        n += 1
    s.history_checked_at = now
    db.flush()
    return n
