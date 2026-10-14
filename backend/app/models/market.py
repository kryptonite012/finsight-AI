from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, Float, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime


class Symbol(IdMixin, TimestampMixin, Base):
    __tablename__ = "symbols"
    __table_args__ = (UniqueConstraint("ticker", "exchange"),)

    ticker: Mapped[str] = mapped_column(String(40), index=True)
    exchange: Mapped[str] = mapped_column(String(20), default="NSE")
    name: Mapped[str] = mapped_column(String(200))
    sector: Mapped[str] = mapped_column(String(100), default="")
    industry: Mapped[str] = mapped_column(String(100), default="")
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    asset_type: Mapped[str] = mapped_column(String(20), default="equity")  # equity | index
    provider_symbol: Mapped[str] = mapped_column(String(60), default="")  # e.g. RELIANCE.NS on yfinance
    aliases: Mapped[list] = mapped_column(default=list)  # names used for entity linking
    index_memberships: Mapped[list] = mapped_column(default=list)  # e.g. ["NIFTY50"] (static list, see docs)
    market_cap_bucket: Mapped[str] = mapped_column(String(20), default="unknown")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Exchange master data (populated by the NSE/BSE universe sync; empty for demo/user symbols)
    isin: Mapped[str | None] = mapped_column(String(12), nullable=True, index=True)
    bse_code: Mapped[str | None] = mapped_column(String(12), nullable=True)
    series: Mapped[str] = mapped_column(String(10), default="")
    listed_on: Mapped[list] = mapped_column(default=list)  # e.g. ["NSE", "BSE"]
    news_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    history_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class LiveQuote(IdMixin, Base):
    """Latest known quote per symbol (one row per symbol), refreshed from intraday or end-of-day sources.

    ``as_of`` is the exchange timestamp of the price, ``retrieved_at`` when this system fetched it.
    ``kind`` is ``delayed`` (intraday, unofficial, typically delayed) or ``eod`` (official bhavcopy close).
    """

    __tablename__ = "live_quotes"
    __table_args__ = (Index("ix_live_quotes_change_pct", "change_pct"),)

    symbol_id: Mapped[int] = mapped_column(ForeignKey("symbols.id", ondelete="CASCADE"), unique=True)
    price: Mapped[float] = mapped_column(Float)
    open: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    prev_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    change: Mapped[float | None] = mapped_column(Float, nullable=True)
    change_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume: Mapped[float | None] = mapped_column(Float, nullable=True)
    value_traded: Mapped[float | None] = mapped_column(Float, nullable=True)
    week52_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    week52_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    as_of: Mapped[datetime] = mapped_column(UTCDateTime())
    retrieved_at: Mapped[datetime] = mapped_column(UTCDateTime())
    source: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(10), default="delayed")  # delayed | eod


class MarketPrice(IdMixin, Base):
    """Daily OHLCV bar. ``adj_close`` is provider-adjusted where available."""

    __tablename__ = "market_prices"
    __table_args__ = (
        UniqueConstraint("symbol_id", "trade_date", "provider"),
        Index("ix_market_prices_symbol_date", "symbol_id", "trade_date"),
    )

    symbol_id: Mapped[int] = mapped_column(ForeignKey("symbols.id", ondelete="CASCADE"))
    trade_date: Mapped[date] = mapped_column(Date)
    open: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    close: Mapped[float | None] = mapped_column(Float, nullable=True)
    adj_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume: Mapped[float | None] = mapped_column(Float, nullable=True)
    delivery_volume: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    provider: Mapped[str] = mapped_column(String(40))
    retrieved_at: Mapped[datetime] = mapped_column(UTCDateTime())
    adjustment_status: Mapped[str] = mapped_column(String(30), default="unadjusted")
    quality_flags: Mapped[list] = mapped_column(default=list)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, index=True)


class CorporateAction(IdMixin, Base):
    __tablename__ = "corporate_actions"
    __table_args__ = (UniqueConstraint("symbol_id", "ex_date", "action_type", "provider"),)

    symbol_id: Mapped[int] = mapped_column(ForeignKey("symbols.id", ondelete="CASCADE"), index=True)
    ex_date: Mapped[date] = mapped_column(Date)
    action_type: Mapped[str] = mapped_column(String(20))  # split | bonus | dividend
    ratio: Mapped[float | None] = mapped_column(Float, nullable=True)  # new shares per old share for split/bonus
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)  # cash per share for dividend
    description: Mapped[str] = mapped_column(String(300), default="")
    provider: Mapped[str] = mapped_column(String(40))
    retrieved_at: Mapped[datetime] = mapped_column(UTCDateTime())
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)


class MarketHoliday(IdMixin, Base):
    __tablename__ = "market_holidays"
    __table_args__ = (UniqueConstraint("exchange", "holiday_date"),)

    exchange: Mapped[str] = mapped_column(String(20))
    holiday_date: Mapped[date] = mapped_column(Date)
    description: Mapped[str] = mapped_column(String(200), default="")


class DataSource(IdMixin, TimestampMixin, Base):
    """Provider registry with health, freshness and circuit-breaker state."""

    __tablename__ = "data_sources"

    key: Mapped[str] = mapped_column(String(60), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(40))  # market | news | evidence | social | upload | demo
    description: Mapped[str] = mapped_column(String(500), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    requires_credentials: Mapped[bool] = mapped_column(Boolean, default=False)
    configured: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(30), default="unknown")  # ok|degraded|down|unconfigured|unknown|disabled
    cadence: Mapped[str] = mapped_column(String(60), default="daily")
    poll_interval_minutes: Mapped[int] = mapped_column(Integer, default=1440)
    last_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    circuit_open_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    rate_limit_info: Mapped[str] = mapped_column(String(200), default="")
    records_ingested: Mapped[int] = mapped_column(Integer, default=0)
    config: Mapped[dict] = mapped_column(default=dict)
    terms_note: Mapped[str] = mapped_column(String(500), default="")


class DataSourceLog(IdMixin, Base):
    __tablename__ = "data_source_logs"

    source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime())
    level: Mapped[str] = mapped_column(String(10))
    message: Mapped[str] = mapped_column(String(2000))
    records: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
