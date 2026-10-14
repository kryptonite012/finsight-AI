from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime


class Dataset(IdMixin, TimestampMixin, Base):
    """User-uploaded or system dataset. Raw file is stored on disk and never modified."""

    __tablename__ = "datasets"

    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(30))  # ohlcv | news | labeled_news | generic
    original_filename: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    columns: Mapped[list] = mapped_column(default=list)
    column_mapping: Mapped[dict] = mapped_column(default=dict)
    validation: Mapped[dict] = mapped_column(default=dict)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    description: Mapped[str] = mapped_column(String(1000), default="")
    origin: Mapped[str] = mapped_column(String(30), default="user_upload")  # user_upload | demo | provider_export


class CleaningJob(IdMixin, TimestampMixin, Base):
    __tablename__ = "cleaning_jobs"

    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    config: Mapped[dict] = mapped_column(default=dict)
    summary: Mapped[dict] = mapped_column(default=dict)
    column_quality: Mapped[dict] = mapped_column(default=dict)
    charts: Mapped[dict] = mapped_column(default=dict)
    validated_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    cleaned_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    pipeline_version: Mapped[str] = mapped_column(String(40), default="")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class CleaningAuditRecord(IdMixin, Base):
    """One flagged or corrected value. ``action`` distinguishes 'flagged' from 'corrected'."""

    __tablename__ = "cleaning_audit_records"

    cleaning_job_id: Mapped[int] = mapped_column(ForeignKey("cleaning_jobs.id", ondelete="CASCADE"), index=True)
    row_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    row_key: Mapped[str] = mapped_column(String(120), default="")
    column: Mapped[str] = mapped_column(String(120), default="")
    issue: Mapped[str] = mapped_column(String(60))
    severity: Mapped[str] = mapped_column(String(10))  # info | warning | error
    action: Mapped[str] = mapped_column(String(20))  # flagged | corrected | rejected | merged
    original_value: Mapped[str | None] = mapped_column(String(500), nullable=True)
    corrected_value: Mapped[str | None] = mapped_column(String(500), nullable=True)
    method: Mapped[str] = mapped_column(String(80), default="")
    reason: Mapped[str] = mapped_column(String(500), default="")
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    pipeline_version: Mapped[str] = mapped_column(String(40), default="")
