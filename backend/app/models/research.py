from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime


class ModelVersion(IdMixin, TimestampMixin, Base):
    """Registry entry for any model (sentiment, credibility, RL policy).

    ``provenance`` is one of: pretrained_downloaded | trained_by_project | heuristic | rule_based.
    A model is only labelled 'trained_by_project' when this platform produced its artifact.
    """

    __tablename__ = "model_versions"
    __table_args__ = (UniqueConstraint("name", "version"),)

    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(80))
    family: Mapped[str] = mapped_column(String(30))  # credibility | sentiment | rl_ppo | rl_dqn | nli
    version: Mapped[str] = mapped_column(String(80))
    provenance: Mapped[str] = mapped_column(String(30))
    lifecycle: Mapped[str] = mapped_column(String(30), default="registered")
    # registered | loaded | trained | evaluated | approved | retired | failed
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    artifact_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    artifact_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    training_data: Mapped[str] = mapped_column(String(300), default="")
    training_data_is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    config: Mapped[dict] = mapped_column(default=dict)
    metrics: Mapped[dict] = mapped_column(default=dict)
    notes: Mapped[str] = mapped_column(Text, default="")
    training_run_id: Mapped[int | None] = mapped_column(ForeignKey("training_runs.id", use_alter=True), nullable=True)


class TrainingRun(IdMixin, TimestampMixin, Base):
    __tablename__ = "training_runs"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"), nullable=True)
    family: Mapped[str] = mapped_column(String(30))
    algorithm: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    config: Mapped[dict] = mapped_column(default=dict)
    seed: Mapped[int] = mapped_column(Integer, default=42)
    curves: Mapped[dict] = mapped_column(default=dict)
    metrics: Mapped[dict] = mapped_column(default=dict)
    logs: Mapped[list] = mapped_column(default=list)
    hardware: Mapped[dict] = mapped_column(default=dict)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    model_version_id: Mapped[int | None] = mapped_column(ForeignKey("model_versions.id"), nullable=True)


class Backtest(IdMixin, TimestampMixin, Base):
    __tablename__ = "backtests"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    experiment_id: Mapped[int | None] = mapped_column(ForeignKey("experiments.id", ondelete="SET NULL"), nullable=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    config: Mapped[dict] = mapped_column(default=dict)
    data_mode: Mapped[str] = mapped_column(String(10), default="demo")
    seed: Mapped[int] = mapped_column(Integer, default=42)
    code_version: Mapped[str] = mapped_column(String(80), default="")
    summary: Mapped[dict] = mapped_column(default=dict)
    statistics: Mapped[dict] = mapped_column(default=dict)
    folds: Mapped[list] = mapped_column(default=list)
    warnings: Mapped[list] = mapped_column(default=list)
    logs: Mapped[list] = mapped_column(default=list)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class BacktestMetric(IdMixin, Base):
    __tablename__ = "backtest_metrics"
    __table_args__ = (UniqueConstraint("backtest_id", "strategy", "metric"),)

    backtest_id: Mapped[int] = mapped_column(ForeignKey("backtests.id", ondelete="CASCADE"), index=True)
    strategy: Mapped[str] = mapped_column(String(60))
    metric: Mapped[str] = mapped_column(String(60))
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    ci_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    ci_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    note: Mapped[str] = mapped_column(String(300), default="")


class BacktestSeries(IdMixin, Base):
    __tablename__ = "backtest_series"
    __table_args__ = (Index("ix_bseries_bt_strategy", "backtest_id", "strategy"),)

    backtest_id: Mapped[int] = mapped_column(ForeignKey("backtests.id", ondelete="CASCADE"))
    strategy: Mapped[str] = mapped_column(String(60))
    trade_date: Mapped[date] = mapped_column(Date)
    value: Mapped[float] = mapped_column(Float)
    daily_return: Mapped[float] = mapped_column(Float)
    drawdown: Mapped[float] = mapped_column(Float)
    exposure: Mapped[float] = mapped_column(Float)
    cash_weight: Mapped[float] = mapped_column(Float)
    turnover: Mapped[float] = mapped_column(Float)
    costs: Mapped[float] = mapped_column(Float)
    gate: Mapped[float | None] = mapped_column(Float, nullable=True)
    weights: Mapped[dict] = mapped_column(default=dict)


class BacktestTrade(IdMixin, Base):
    __tablename__ = "backtest_trades"
    __table_args__ = (Index("ix_btrade_bt_strategy", "backtest_id", "strategy"),)

    backtest_id: Mapped[int] = mapped_column(ForeignKey("backtests.id", ondelete="CASCADE"))
    strategy: Mapped[str] = mapped_column(String(60))
    decision_date: Mapped[date] = mapped_column(Date)
    execution_date: Mapped[date] = mapped_column(Date)
    ticker: Mapped[str] = mapped_column(String(40))
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[int] = mapped_column(Integer)
    price: Mapped[float] = mapped_column(Float)
    gross_value: Mapped[float] = mapped_column(Float)
    charges: Mapped[dict] = mapped_column(default=dict)
    total_charges: Mapped[float] = mapped_column(Float)


class Experiment(IdMixin, TimestampMixin, Base):
    __tablename__ = "experiments"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    hypothesis: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(20), default="active")
    trial_count: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str] = mapped_column(Text, default="")


class Report(IdMixin, TimestampMixin, Base):
    __tablename__ = "reports"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(30))  # research | backtest | cleaning | credibility
    status: Mapped[str] = mapped_column(String(20), default="ready")
    source_ids: Mapped[dict] = mapped_column(default=dict)
    content: Mapped[dict] = mapped_column(default=dict)
    pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    data_classification: Mapped[str] = mapped_column(String(30), default="demo")  # demo | real | mixed


class DatasetRegistryEntry(IdMixin, TimestampMixin, Base):
    """Research dataset registry (Financial PhraseBank, FakeNewsNet, LIAR, ...).

    Records status honestly; nothing here is auto-downloaded unless the adapter supports it.
    """

    __tablename__ = "dataset_registry"

    key: Mapped[str] = mapped_column(String(60), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    task: Mapped[str] = mapped_column(String(60))
    source_url: Mapped[str] = mapped_column(String(500), default="")
    license_terms: Mapped[str] = mapped_column(String(300), default="")
    scope_note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(30), default="not_downloaded")
    time_coverage: Mapped[str] = mapped_column(String(100), default="")
    schema_info: Mapped[dict] = mapped_column(default=dict)
    labeling_method: Mapped[str] = mapped_column(String(300), default="")
    local_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    research_target: Mapped[str] = mapped_column(String(300), default="")
    evaluation: Mapped[dict] = mapped_column(default=dict)
    as_of: Mapped[date | None] = mapped_column(Date, nullable=True)
