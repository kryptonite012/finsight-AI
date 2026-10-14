"""Live-market maintenance, run by the worker's scheduler thread every ~15 seconds (LIVE_MARKET_SCHEDULER).

  * universe      : sync NSE/BSE listed companies when the universe is empty/small, then daily
  * official EOD  : import bhavcopies for completed sessions that are missing (after ~18:15 IST, retried hourly)
  * live quotes   : while the market is open, refresh indices and every symbol someone holds, watches or has a
                    resting order on (bounded by LIVE_REFRESH_MAX_SYMBOLS), then fill triggered LIMIT/SL orders
  * market news   : index headlines every GOOGLE_NEWS interval; publisher RSS feeds on their own interval

Heavy work is queued as jobs (deduplicated); only the bounded quote refresh runs inline.
"""

from __future__ import annotations

import logging
import time
from datetime import time as dtime
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.base import utcnow
from app.db.session import session_scope
from app.models import (
    AlertRule,
    DataSource,
    Holding,
    Job,
    MarketPrice,
    Portfolio,
    SimulatedOrder,
    Symbol,
    WatchlistItem,
)
from app.services.ingestion.service import sources_config
from app.services.market_data.quotes import refresh_quotes
from app.services.market_data.session import IST, market_status, recent_sessions
from app.services.portfolio.paper import evaluate_open_orders
from app.workers.queue import enqueue

log = logging.getLogger("finsight.live")
_last: dict[str, float] = {}
EOD_READY = dtime(18, 15)  # bhavcopies are usually published between 17:00 and 19:00 IST


def _every(key: str, seconds: float) -> bool:
    now = time.monotonic()
    if now - _last.get(key, -1e9) >= seconds:
        _last[key] = now
        return True
    return False


def _enqueue_once(db: Any, job_type: str, payload: dict[str, Any], title: str, ref: str, min_gap: timedelta) -> bool:
    recent = db.scalar(select(Job.id).where(Job.job_type == job_type, Job.resource_ref == ref,
                                            (Job.status.in_(["queued", "running"])) | (Job.created_at > utcnow() - min_gap)).limit(1))
    if recent is not None:
        return False
    enqueue(db, job_type, payload, user_id=None, title=title, resource_ref=ref)
    return True


def _poll_minutes(key: str, default: int) -> int:
    return int(sources_config().get("polling", {}).get(f"{key}_minutes", default))


def active_symbol_ids(db: Any, cap: int) -> list[int]:
    """Indices first, then symbols with resting orders, holdings in real portfolios, and watchlists."""
    ids: list[int] = list(db.scalars(select(Symbol.id).where(Symbol.asset_type == "index", Symbol.is_demo.is_(False),
                                                              Symbol.is_active.is_(True))))
    for q in (
        select(SimulatedOrder.symbol_id).where(SimulatedOrder.status == "open"),
        select(Holding.symbol_id).join(Portfolio, Portfolio.id == Holding.portfolio_id).where(Portfolio.data_mode == "real"),
        select(WatchlistItem.symbol_id),
        select(AlertRule.symbol_id).where(AlertRule.enabled.is_(True), AlertRule.symbol_id.is_not(None),
                                          AlertRule.alert_type.in_(["price_above", "price_below", "price_move_pct"])),
    ):
        for sid in db.scalars(q.distinct()):
            if sid not in ids:
                ids.append(sid)
    return ids[:cap]


def live_market_tick() -> None:
    s = get_settings()
    with session_scope() as db:
        st = market_status(db)
        # 1. universe ----------------------------------------------------------------------------------
        if _every("universe", 600):
            n = db.scalar(select(func.count(Symbol.id)).where(Symbol.is_demo.is_(False), Symbol.asset_type == "equity",
                                                              Symbol.exchange.in_(["NSE", "BSE"]))) or 0
            gap = timedelta(hours=6) if n < 1000 else timedelta(minutes=_poll_minutes("exchange_master", 1440))
            _enqueue_once(db, "universe_sync", {"eod_sessions": 5 if n < 1000 else 0}, "Sync NSE/BSE listed companies",
                          "source:exchange_master", gap)
        # 2. official end-of-day --------------------------------------------------------------------------
        if _every("eod", 300):
            have = db.scalar(select(func.max(MarketPrice.trade_date)).where(MarketPrice.provider.in_(["nse_bhavcopy", "bse_bhavcopy"])))
            last = recent_sessions(db, 1)[0]
            now_ist = utcnow().astimezone(IST)
            ready = last < now_ist.date() or now_ist.time() >= EOD_READY
            if ready and (have is None or have < last):
                missing = len([d for d in recent_sessions(db, 10) if have is None or d > have])
                _enqueue_once(db, "eod_import", {"sessions": max(1, min(missing, 10))}, "Import official closes (bhavcopy)",
                              "source:exchange_eod", timedelta(minutes=60))
        # 3. market news -----------------------------------------------------------------------------------
        if _every("market_news", 60):
            _enqueue_once(db, "market_news", {}, "Market & index headlines", "source:google_news",
                          timedelta(minutes=_poll_minutes("google_news", 15)))
            rss = db.scalar(select(DataSource).where(DataSource.key == "rss"))
            if rss and rss.enabled:
                _enqueue_once(db, "news_poll", {"provider": "rss"}, "Poll publisher RSS feeds", "source:rss",
                              timedelta(minutes=max(rss.poll_interval_minutes, 5)))
    # 4. quotes + resting orders (inline, bounded) --------------------------------------------------------
    if not s.live_quotes_enabled:
        return
    near_session = st["state"] in ("open", "pre_open")
    if _every("quotes", 20 if near_session else 900):
        with session_scope() as db:
            ids = active_symbol_ids(db, s.live_refresh_max_symbols)
            syms = list(db.scalars(select(Symbol).where(Symbol.id.in_(ids)))) if ids else []
            for i in range(0, len(syms), 60):
                refresh_quotes(db, syms[i:i + 60], market_open=near_session, limit=60)
            filled = evaluate_open_orders(db)
            if filled:
                log.info("filled %d resting simulated order(s)", filled)
