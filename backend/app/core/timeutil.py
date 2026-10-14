"""Timezone helpers. Canonical storage is UTC; Indian-market decision times use Asia/Kolkata."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MARKET_OPEN_IST = time(9, 15)
MARKET_CLOSE_IST = time(15, 30)


def ist_datetime(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=IST)


def decision_cutoff(d: date) -> datetime:
    """Information cutoff for a daily decision made after the close of trading day ``d`` (IST)."""
    return ist_datetime(d, MARKET_CLOSE_IST).astimezone(UTC)


def ensure_aware(dt: datetime, assume: ZoneInfo | None = None) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=assume or UTC)
    return dt


def to_utc(dt: datetime) -> datetime:
    return ensure_aware(dt).astimezone(UTC)


def days_ago(n: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=n)
