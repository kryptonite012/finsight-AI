"""Durable DB-backed job queue (works on PostgreSQL and SQLite).

* Jobs are claimed atomically with a compare-and-set UPDATE (``WHERE status='queued'``), so two workers can
  never run the same job.
* Progress is reported by the handler itself (no fabricated progress), persisted on the job row and emitted as
  an SSE event, throttled to one write per ~0.5 s.
* Cancellation is cooperative: handlers poll ``should_cancel()``.
* A heartbeat lets a restarted worker mark jobs orphaned by a crashed worker as failed.
"""

from __future__ import annotations

import logging
import time
from contextvars import ContextVar
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.events import emit_event
from app.db.base import utcnow
from app.db.session import session_scope
from app.models import Job

log = logging.getLogger(__name__)
TERMINAL = {"succeeded", "failed", "cancelled"}
# Set per request on serverless hosts (app.serverless), which run the request's queued jobs after its response.
enqueue_marker: ContextVar[dict[str, bool] | None] = ContextVar("enqueue_marker", default=None)


def enqueue(db: Session, job_type: str, payload: dict[str, Any], *, user_id: int | None, title: str = "", resource_ref: str = "") -> Job:
    job = Job(job_type=job_type, payload=payload, user_id=user_id, title=title or job_type, resource_ref=resource_ref, status="queued")
    db.add(job)
    db.flush()
    emit_event(db, user_id, "job", _job_event(job))
    marker = enqueue_marker.get()
    if marker is not None:
        marker["queued"] = True
    return job


def _job_event(job: Job) -> dict[str, Any]:
    return {"id": job.id, "type": job.job_type, "status": job.status, "progress": round(job.progress, 4), "stage": job.stage,
            "title": job.title, "resource_ref": job.resource_ref, "error": job.error}


def claim_next(worker_id: str) -> int | None:
    with session_scope() as db:
        candidates = db.scalars(select(Job.id).where(Job.status == "queued").order_by(Job.created_at, Job.id).limit(5)).all()
        for jid in candidates:
            now = utcnow()
            res = db.execute(
                update(Job).where(Job.id == jid, Job.status == "queued")
                .values(status="running", worker_id=worker_id, started_at=now, heartbeat_at=now, attempts=Job.attempts + 1)
            )
            if res.rowcount == 1:
                job = db.get(Job, jid)
                if job is not None:
                    emit_event(db, job.user_id, "job", _job_event(job))
                return jid
    return None


def recover_stale_jobs() -> int:
    timeout = get_settings().job_heartbeat_timeout_seconds
    cutoff = utcnow() - timedelta(seconds=timeout)
    n = 0
    with session_scope() as db:
        for job in db.scalars(select(Job).where(Job.status == "running", Job.heartbeat_at < cutoff)).all():
            job.status = "failed"
            job.error = f"Worker lost: no heartbeat for more than {timeout}s (worker {job.worker_id})"
            job.finished_at = utcnow()
            emit_event(db, job.user_id, "job", _job_event(job))
            n += 1
    if n:
        log.warning("Marked %d orphaned job(s) as failed", n)
    return n


class JobContext:
    def __init__(self, job_id: int, user_id: int | None, payload: dict[str, Any]):
        self.job_id = job_id
        self.user_id = user_id
        self.payload = payload
        self._last_write = 0.0
        self._cancel_cache = (0.0, False)

    def progress(self, fraction: float, stage: str = "", *, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._last_write < 0.5:
            return
        self._last_write = now
        with session_scope() as db:
            job = db.get(Job, self.job_id)
            if job is None:
                return
            job.progress = float(max(0.0, min(1.0, fraction)))
            job.stage = stage[:200]
            job.heartbeat_at = utcnow()
            emit_event(db, job.user_id, "job", _job_event(job))

    def should_cancel(self) -> bool:
        now = time.time()
        if now - self._cancel_cache[0] < 1.0:
            return self._cancel_cache[1]
        with session_scope() as db:
            flag = bool(db.scalar(select(Job.cancel_requested).where(Job.id == self.job_id)))
        self._cancel_cache = (now, flag)
        return flag


def finish(job_id: int, status: str, *, result: dict[str, Any] | None = None, error: str | None = None) -> None:
    with session_scope() as db:
        job = db.get(Job, job_id)
        if job is None:
            return
        job.status = status
        job.finished_at = utcnow()
        job.heartbeat_at = utcnow()
        if status == "succeeded":
            job.progress = 1.0
            job.stage = "completed"
        if result is not None:
            job.result = result
        if error:
            job.error = error[:4000]
        emit_event(db, job.user_id, "job", _job_event(job))
