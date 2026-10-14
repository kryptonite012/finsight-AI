"""Indian equity market session clock (NSE/BSE cash market, Asia/Kolkata).

Normal session: pre-open 09:00–09:15, continuous trading 09:15–15:30, Monday–Friday. Exchange holidays come from
the ``market_holidays`` table (exchange ``NSE``), which administrators maintain from the official NSE circular.
Special sessions (e.g. Muhurat trading) are not modelled.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import MarketHoliday

IST = ZoneInfo("Asia/Kolkata")
PRE_OPEN = time(9, 0)
OPEN = time(9, 15)
CLOSE = time(15, 30)


def now_ist() -> datetime:
    return datetime.now(IST)


def holidays(db: Session | None, start: date, end: date) -> dict[date, str]:
    if db is None:
        return {}
    rows = db.execute(select(MarketHoliday.holiday_date, MarketHoliday.description)
                      .where(MarketHoliday.exchange == "NSE", MarketHoliday.holiday_date >= start, MarketHoliday.holiday_date <= end)).all()
    return {d: desc for d, desc in rows}


def is_trading_day(d: date, hol: dict[date, str]) -> bool:
    return d.weekday() < 5 and d not in hol


def market_status(db: Session | None, at: datetime | None = None) -> dict[str, Any]:
    t = (at or now_ist()).astimezone(IST)
    hol = holidays(db, t.date() - timedelta(days=10), t.date() + timedelta(days=15))
    today = t.date()
    trading_today = is_trading_day(today, hol)
    if not trading_today:
        state = "holiday" if today in hol else "closed"
    elif t.time() < PRE_OPEN:
        state = "closed"
    elif t.time() < OPEN:
        state = "pre_open"
    elif t.time() < CLOSE:
        state = "open"
    else:
        state = "closed"
    nxt = today if trading_today and t.time() < OPEN else today + timedelta(days=1)
    while not is_trading_day(nxt, hol):
        nxt += timedelta(days=1)
    last = today if trading_today and t.time() >= OPEN else today - timedelta(days=1)
    while not is_trading_day(last, hol):
        last -= timedelta(days=1)
    labels = {"open": "Market open", "pre_open": "Pre-open session", "closed": "Market closed", "holiday": f"Holiday: {hol.get(today, '')}"}
    return {
        "state": state,
        "label": labels[state],
        "is_open": state == "open",
        "now_ist": t.isoformat(timespec="seconds"),
        "session": {"pre_open": "09:00", "open": "09:15", "close": "15:30", "timezone": "Asia/Kolkata"},
        "next_open": datetime.combine(nxt, OPEN, IST).isoformat(),
        "last_session_date": last.isoformat(),
        "holiday_calendar_loaded": bool(hol) or _any_holidays(db),
    }


def _any_holidays(db: Session | None) -> bool:
    return bool(db and db.scalar(select(MarketHoliday.id).where(MarketHoliday.exchange == "NSE").limit(1)))


def last_completed_session(db: Session | None, at: datetime | None = None) -> date:
    """Most recent trading day whose session has closed (whose bhavcopy can exist)."""
    t = (at or now_ist()).astimezone(IST)
    hol = holidays(db, t.date() - timedelta(days=15), t.date())
    d = t.date() if t.time() >= CLOSE else t.date() - timedelta(days=1)
    while not is_trading_day(d, hol):
        d -= timedelta(days=1)
    return d


def recent_sessions(db: Session | None, n: int, at: datetime | None = None) -> list[date]:
    d = last_completed_session(db, at)
    hol = holidays(db, d - timedelta(days=n * 2 + 20), d)
    out: list[date] = []
    while len(out) < n:
        if is_trading_day(d, hol):
            out.append(d)
        d -= timedelta(days=1)
    return out
