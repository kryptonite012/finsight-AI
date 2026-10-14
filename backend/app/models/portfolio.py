from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime


class Portfolio(IdMixin, TimestampMixin, Base):
    """Simulated paper portfolio. No broker connectivity exists anywhere in this codebase."""

    __tablename__ = "portfolios"
    __table_args__ = (UniqueConstraint("user_id", "name"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(500), default="")
    base_currency: Mapped[str] = mapped_column(String(3), default="INR")
    initial_capital: Mapped[float] = mapped_column(Float)
    cash: Mapped[float] = mapped_column(Float)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    total_costs: Mapped[float] = mapped_column(Float, default=0.0)
    cost_schedule: Mapped[str] = mapped_column(String(60), default="in_equity_delivery")
    max_position_weight: Mapped[float] = mapped_column(Float, default=0.25)
    cash_reserve: Mapped[float] = mapped_column(Float, default=0.0)
    benchmark_symbol_id: Mapped[int | None] = mapped_column(ForeignKey("symbols.id"), nullable=True)
    data_mode: Mapped[str] = mapped_column(String(10), default="demo")  # demo | real
    reset_count: Mapped[int] = mapped_column(Integer, default=0)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False)


class Holding(IdMixin, TimestampMixin, Base):
    __tablename__ = "holdings"
    __table_args__ = (UniqueConstraint("portfolio_id", "symbol_id"),)

    portfolio_id: Mapped[int] = mapped_column(ForeignKey("portfolios.id", ondelete="CASCADE"), index=True)
    symbol_id: Mapped[int] = mapped_column(ForeignKey("symbols.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    avg_cost: Mapped[float] = mapped_column(Float)  # includes allocated buy-side charges


class SimulatedOrder(IdMixin, TimestampMixin, Base):
    __tablename__ = "simulated_orders"

    portfolio_id: Mapped[int] = mapped_column(ForeignKey("portfolios.id", ondelete="CASCADE"), index=True)
    symbol_id: Mapped[int] = mapped_column(ForeignKey("symbols.id"))
    side: Mapped[str] = mapped_column(String(4))  # BUY | SELL
    quantity: Mapped[int] = mapped_column(Integer)
    order_type: Mapped[str] = mapped_column(String(10), default="MARKET")  # MARKET | LIMIT | SL (stop-loss market)
    status: Mapped[str] = mapped_column(String(20))  # filled | rejected | open | cancelled
    limit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    trigger_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    reject_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    decision_at: Mapped[datetime] = mapped_column(UTCDateTime())
    price_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual | rebalance | ai_decision
    note: Mapped[str] = mapped_column(String(500), default="")


class Trade(IdMixin, Base):
    __tablename__ = "trades"

    portfolio_id: Mapped[int] = mapped_column(ForeignKey("portfolios.id", ondelete="CASCADE"), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("simulated_orders.id", ondelete="CASCADE"))
    symbol_id: Mapped[int] = mapped_column(ForeignKey("symbols.id"))
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[int] = mapped_column(Integer)
    price: Mapped[float] = mapped_column(Float)  # execution price after slippage
    reference_price: Mapped[float] = mapped_column(Float)
    price_basis: Mapped[str] = mapped_column(String(160))  # e.g. "latest available close (demo)"
    gross_value: Mapped[float] = mapped_column(Float)
    charges: Mapped[dict] = mapped_column(default=dict)
    total_charges: Mapped[float] = mapped_column(Float)
    net_cash_flow: Mapped[float] = mapped_column(Float)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    cost_schedule_version: Mapped[str] = mapped_column(String(60))
    executed_at: Mapped[datetime] = mapped_column(UTCDateTime())


class PortfolioValuation(IdMixin, Base):
    __tablename__ = "portfolio_valuations"
    __table_args__ = (Index("ix_valuation_portfolio_at", "portfolio_id", "valued_at"),)

    portfolio_id: Mapped[int] = mapped_column(ForeignKey("portfolios.id", ondelete="CASCADE"))
    valued_at: Mapped[datetime] = mapped_column(UTCDateTime())
    price_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    cash: Mapped[float] = mapped_column(Float)
    holdings_value: Mapped[float] = mapped_column(Float)
    total_value: Mapped[float] = mapped_column(Float)
    benchmark_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    note: Mapped[str] = mapped_column(String(200), default="")


class PortfolioDecision(IdMixin, Base):
    """Fully traceable decision record (from backtests or the paper portfolio's AI Decisions page)."""

    __tablename__ = "portfolio_decisions"
    __table_args__ = (Index("ix_decision_backtest_at", "backtest_id", "decision_at"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    backtest_id: Mapped[int | None] = mapped_column(ForeignKey("backtests.id", ondelete="CASCADE"), nullable=True)
    portfolio_id: Mapped[int | None] = mapped_column(ForeignKey("portfolios.id", ondelete="CASCADE"), nullable=True)
    strategy: Mapped[str] = mapped_column(String(60))
    model_name: Mapped[str] = mapped_column(String(80))
    model_version: Mapped[str] = mapped_column(String(80))
    decision_at: Mapped[datetime] = mapped_column(UTCDateTime())
    data_cutoff: Mapped[datetime] = mapped_column(UTCDateTime())
    execution_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    previous_weights: Mapped[dict] = mapped_column(default=dict)
    proposed_weights: Mapped[dict] = mapped_column(default=dict)
    gated_weights: Mapped[dict] = mapped_column(default=dict)
    executed_weights: Mapped[dict] = mapped_column(default=dict)
    gate: Mapped[dict] = mapped_column(default=dict)
    constraints_applied: Mapped[list] = mapped_column(default=list)
    features: Mapped[dict] = mapped_column(default=dict)
    sentiment: Mapped[dict] = mapped_column(default=dict)
    evidence_article_ids: Mapped[list] = mapped_column(default=list)
    estimated_costs: Mapped[float] = mapped_column(Float, default=0.0)
    turnover: Mapped[float] = mapped_column(Float, default=0.0)
    explanation: Mapped[dict] = mapped_column(default=dict)
    rationale: Mapped[str] = mapped_column(Text, default="")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    step_index: Mapped[int] = mapped_column(Integer, default=0)
