"""Universe sync (every listed NSE/BSE equity + indices) and end-of-day import from official bhavcopies.

Identity: one ``Symbol`` per company. A company listed on both exchanges is stored once under its NSE symbol
(``exchange="NSE"``) with ``bse_code`` set and ``listed_on=["NSE","BSE"]``; BSE-only companies use
``exchange="BSE"`` and their BSE scrip id. Companies are matched across exchanges by ISIN.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import DataSource, LiveQuote, MarketPrice, Symbol
from app.services.ingestion.http import ProviderError
from app.services.market_data import exchanges as ex
from app.services.market_data.indices import index_catalogue
from app.services.market_data.session import CLOSE, IST, recent_sessions

log = logging.getLogger(__name__)
Progress = Callable[[float, str], None] | None

_SUFFIX = re.compile(r"\s*\b(limited|ltd\.?|ltd|pvt\.?)\s*$", re.I)
_SMALL = {"and", "of", "the", "&"}
_KEEP_UPPER = {"IT", "NBFC", "BSE", "NSE", "HDFC", "ICICI", "SBI", "LIC", "ITC", "NTPC", "ONGC", "IDBI", "IDFC", "IRCTC",
               "IRFC", "BHEL", "GAIL", "MRF", "ACC", "UPL", "PVR", "DLF", "JSW", "TVS", "MMTC", "NMDC", "HFCL", "RBL", "KPIT",
               "LT", "AU", "IIFL", "CESC", "SJVN", "NHPC", "BEML", "HUDCO", "IREDA", "KEC", "KEI", "ABB", "BASF", "SKF", "3M"}


def clean_name(name: str) -> str:
    """Display name without the legal suffix; ALL-CAPS BSE names are title-cased (keeping known acronyms)."""
    n = re.sub(r"\s+", " ", name or "").strip().rstrip(".,")
    if n.isupper():
        words = []
        for w in n.split(" "):
            core = w.strip("().,-")
            if core in _KEEP_UPPER or (len(core) <= 3 and not core.isalpha()):
                words.append(w)
            elif core.lower() in _SMALL and words:
                words.append(w.lower())
            else:
                words.append(w.capitalize())
        n = " ".join(words)
    return _SUFFIX.sub("", n).strip() or n


def _real_symbols(db: Session) -> list[Symbol]:
    return list(db.scalars(select(Symbol).where(Symbol.is_demo.is_(False), Symbol.exchange.in_(["NSE", "BSE"]))))


def ensure_indices(db: Session) -> list[Symbol]:
    existing = {(s.ticker, s.exchange): s for s in db.scalars(select(Symbol).where(Symbol.asset_type == "index", Symbol.is_demo.is_(False)))}
    out = []
    for d in index_catalogue():
        s = existing.get((d.ticker, d.exchange))
        if s is None:
            s = Symbol(ticker=d.ticker, exchange=d.exchange, name=d.name, asset_type="index", is_demo=False, currency="INR")
            db.add(s)
        s.name, s.sector, s.provider_symbol, s.is_active = d.name, "Index", d.provider_symbol, True
        s.aliases = [d.name, d.news_query]
        s.industry = d.group
        out.append(s)
    db.flush()
    return out


def sync_universe(db: Session, nse: list[ex.ListedCompany] | None, bse: list[ex.ListedCompany] | None,
                  progress: Progress = None) -> dict[str, Any]:
    """Upsert companies from the exchange masters. Deactivation of delisted names only happens on a full sync
    (both lists present), so a partial outage never hides valid companies."""
    syms = _real_symbols(db)
    by_isin = {s.isin: s for s in syms if s.isin and s.asset_type == "equity"}
    by_key = {(s.exchange, s.ticker): s for s in syms}
    by_code = {s.bse_code: s for s in syms if s.bse_code}
    created = updated = 0

    def touch(s: Symbol, exchange: str) -> None:
        if exchange not in (s.listed_on or []):
            s.listed_on = sorted({*(s.listed_on or []), exchange})

    for c in nse or []:
        if c.series and c.series not in ex.NSE_EQUITY_SERIES:
            continue
        s = (by_isin.get(c.isin) if c.isin else None) or by_key.get(("NSE", c.ticker))
        if s is not None and s.exchange == "BSE":  # previously BSE-only, now known on NSE: promote to the NSE identity
            if ("NSE", c.ticker) in by_key and by_key[("NSE", c.ticker)] is not s:
                s = by_key[("NSE", c.ticker)]
            else:
                by_key.pop((s.exchange, s.ticker), None)
                s.exchange, s.ticker = "NSE", c.ticker
                by_key[("NSE", c.ticker)] = s
        name = clean_name(c.name)
        if s is None:
            s = Symbol(ticker=c.ticker, exchange="NSE", name=name, asset_type="equity", is_demo=False, currency="INR",
                       aliases=[name], index_memberships=[], listed_on=[])
            db.add(s)
            by_key[("NSE", c.ticker)] = s
            created += 1
        else:
            updated += 1
            if name and s.name != name and not s.index_memberships:
                s.name = name
            if name not in (s.aliases or []):
                s.aliases = [*(s.aliases or []), name][:6]
        s.isin = c.isin or s.isin
        s.series = c.series
        s.provider_symbol = f"{c.ticker}.NS"
        s.is_active = True
        touch(s, "NSE")
        if c.isin:
            by_isin[c.isin] = s
    db.flush()
    if progress:
        progress(0.5, f"NSE list applied ({created} new)")

    for c in bse or []:
        s = by_isin.get(c.isin) if c.isin else None
        if s is None:
            s = by_code.get(c.bse_code) or by_key.get(("BSE", c.ticker))
        industry = c.industry.strip()
        if s is not None:
            s.bse_code = c.bse_code
            touch(s, "BSE")
            if industry and not s.sector:
                s.sector = industry
            if s.exchange == "BSE":
                s.is_active = True
                s.provider_symbol = f"{c.bse_code}.BO"
                s.series = c.series
            updated += 1
        else:
            ticker = c.ticker if ("BSE", c.ticker) not in by_key else c.bse_code or c.ticker
            name = clean_name(c.name)
            s = Symbol(ticker=ticker, exchange="BSE", name=name, asset_type="equity", is_demo=False, currency="INR",
                       aliases=[name], index_memberships=[], listed_on=["BSE"], isin=c.isin, bse_code=c.bse_code,
                       series=c.series, sector=industry, provider_symbol=f"{c.bse_code}.BO")
            db.add(s)
            by_key[("BSE", ticker)] = s
            by_code[c.bse_code] = s
            if c.isin:
                by_isin[c.isin] = s
            created += 1
        s.is_active = True
    db.flush()
    deactivated = 0
    if nse and bse:
        live_isins = {c.isin for c in [*nse, *bse] if c.isin}
        live_keys = {("NSE", c.ticker) for c in nse} | {("BSE", c.ticker) for c in bse} | {("BSE", c.bse_code) for c in bse}
        for s in _real_symbols(db):
            if s.asset_type == "equity" and s.is_active and s.isin not in live_isins and (s.exchange, s.ticker) not in live_keys:
                s.is_active = False
                deactivated += 1
    ensure_indices(db)
    total = db.scalar(select(func.count(Symbol.id)).where(Symbol.is_demo.is_(False), Symbol.is_active.is_(True),
                                                          Symbol.asset_type == "equity", Symbol.exchange.in_(["NSE", "BSE"])))
    return {"created": created, "updated": updated, "deactivated": deactivated, "active_equities": int(total or 0)}


def run_universe_sync(db: Session, progress: Progress = None) -> dict[str, Any]:
    t0 = time.perf_counter()
    errors: list[str] = []
    nse = bse = None
    try:
        nse = ex.fetch_nse_equity_list()
    except ProviderError as e:
        errors.append(f"NSE: {e}")
    if progress:
        progress(0.25, "NSE list fetched" if nse else "NSE list unavailable")
    try:
        bse = ex.fetch_bse_scrip_list()
    except ProviderError as e:
        errors.append(f"BSE: {e}")
    if not nse and not bse:
        _record(db, "exchange_master", False, "; ".join(errors), 0, t0)
        raise ProviderError("Could not download either exchange master list. " + "; ".join(errors)
                            + ". Upload EQUITY_L.csv / the BSE scrip list from Data Sources instead.")
    res = sync_universe(db, nse, bse, progress)
    res["errors"] = errors
    _record(db, "exchange_master", True, f"{res['active_equities']} active equities ({res['created']} new)"
            + (f"; warnings: {'; '.join(errors)}" if errors else ""), res["created"], t0)
    return res


# ------------------------------------------------------------------------------------------- EOD
def import_bhavcopy(db: Session, rows: list[ex.EodRow]) -> dict[str, Any]:
    """Store official closes for every matched company and refresh its quote if the close is newer."""
    if not rows:
        return {"inserted": 0, "matched": 0, "unmatched": 0}
    exchange = rows[0].exchange
    provider = f"{exchange.lower()}_bhavcopy"
    syms = [s for s in _real_symbols(db) if s.asset_type == "equity"]
    by_isin = {s.isin: s for s in syms if s.isin}
    by_nse = {s.ticker: s for s in syms if s.exchange == "NSE"}
    by_bse = {s.bse_code: s for s in syms if s.bse_code}
    dates = sorted({r.trade_date for r in rows})
    have = {(sid, d) for sid, d in db.execute(select(MarketPrice.symbol_id, MarketPrice.trade_date)
                                               .where(MarketPrice.trade_date.in_(dates))).all()}
    quotes = {q.symbol_id: q for q in db.scalars(select(LiveQuote))}
    now = utcnow()
    inserted = matched = unmatched = 0
    for r in rows:
        s = by_isin.get(r.isin) if r.isin else None
        if s is None:
            s = by_nse.get(r.ticker) if exchange == "NSE" else by_bse.get(r.ticker)
        if s is None:
            unmatched += 1
            continue
        if exchange == "BSE" and s.exchange == "NSE" and (s.id, r.trade_date) in have:
            continue  # NSE close already stored for this dual-listed company
        matched += 1
        if (s.id, r.trade_date) not in have:
            db.add(MarketPrice(symbol_id=s.id, trade_date=r.trade_date, open=r.open, high=r.high, low=r.low, close=r.close,
                               adj_close=None, volume=r.volume, currency="INR", provider=provider, retrieved_at=now,
                               adjustment_status="unadjusted", quality_flags=[], is_demo=False))
            have.add((s.id, r.trade_date))
            inserted += 1
        close_at = datetime.combine(r.trade_date, CLOSE, IST)
        lq = quotes.get(s.id)
        if lq is None:
            lq = LiveQuote(symbol_id=s.id, price=r.close, as_of=close_at, retrieved_at=now, source=provider, kind="eod")
            db.add(lq)
            quotes[s.id] = lq
        elif lq.as_of > close_at:
            continue
        change = (r.close - r.prev_close) if r.close is not None and r.prev_close else None
        lq.price, lq.open, lq.high, lq.low, lq.prev_close, lq.volume = r.close, r.open, r.high, r.low, r.prev_close, r.volume
        lq.change, lq.change_pct = change, (change / r.prev_close if change is not None and r.prev_close else None)
        lq.value_traded = r.value
        lq.as_of, lq.retrieved_at, lq.source, lq.kind = close_at, now, provider, "eod"
    db.flush()
    return {"exchange": exchange, "dates": [d.isoformat() for d in dates], "inserted": inserted, "matched": matched, "unmatched": unmatched}


def run_eod_import(db: Session, days: list[date] | None = None, sessions: int = 1, progress: Progress = None) -> dict[str, Any]:
    days = days or recent_sessions(db, sessions)
    t0 = time.perf_counter()
    results: list[dict[str, Any]] = []
    errors: list[str] = []
    steps = len(days) * 2
    for i, d in enumerate(sorted(days)):
        for j, exch in enumerate(("NSE", "BSE")):
            try:
                results.append(import_bhavcopy(db, ex.fetch_bhavcopy(exch, d)))
            except ProviderError as e:
                errors.append(f"{exch} {d.isoformat()}: {e}")
            if progress:
                progress((i * 2 + j + 1) / steps, f"{exch} {d.isoformat()}")
    inserted = sum(r["inserted"] for r in results)
    ok = bool(results)
    _record(db, "exchange_eod", ok, f"{inserted} official closes stored for {len(days)} session(s)"
            + (f"; {len(errors)} files unavailable: {'; '.join(errors)[:600]}" if errors else ""), inserted, t0)
    if not ok:
        raise ProviderError("No bhavcopy could be downloaded: " + "; ".join(errors)[:800])
    return {"inserted": inserted, "files": results, "errors": errors}


def _record(db: Session, key: str, ok: bool, msg: str, n: int, t0: float) -> None:
    from app.services.ingestion.service import _record_failure, _record_success, sync_sources

    ds = db.scalar(select(DataSource).where(DataSource.key == key))
    if ds is None:
        sync_sources(db)
        ds = db.scalar(select(DataSource).where(DataSource.key == key))
    if ds is None:
        return
    ms = int((time.perf_counter() - t0) * 1000)
    ds.last_attempt_at = utcnow()
    if ok:
        _record_success(db, ds, n, ms, msg)
    else:
        _record_failure(db, ds, msg, ms)
