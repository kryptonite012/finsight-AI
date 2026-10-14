"""Worker process: ``python -m app.workers.runner``.

Runs ``WORKER_CONCURRENCY`` job slots (threads) in a separate OS process from the API, so long-running
training/backtests never block request handlers. Also runs the optional scheduler (provider polling and
alert evaluation) and recovers jobs orphaned by a crashed worker.
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
from datetime import timedelta

from sqlalchemy import select

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.base import utcnow
from app.db.session import session_scope
from app.models import DataSource, Job
from app.services.alerts import evaluate_all
from app.workers.handlers import HANDLERS, JobCancelled, audit_job
from app.workers.live_market import live_market_tick
from app.workers.queue import JobContext, claim_next, enqueue, finish, recover_stale_jobs

log = logging.getLogger("finsight.worker")
QUIET_JOBS = {"company_news", "market_news"}  # frequent background refreshes: only failures are audited
_stop = threading.Event()


def run_job(job_id: int) -> None:
    with session_scope() as db:
        job = db.get(Job, job_id)
        job_type, payload, user_id = job.job_type, dict(job.payload), job.user_id
    handler = HANDLERS.get(job_type)
    ctx = JobContext(job_id, user_id, payload)
    if handler is None:
        finish(job_id, "failed", error=f"No handler for job type '{job_type}'")
        return
    t0 = time.time()
    try:
        log.info("job %s (%s) started", job_id, job_type)
        result = handler(ctx)
        finish(job_id, "succeeded", result=result)
        if job_type not in QUIET_JOBS:
            audit_job(job_type, job_id, user_id, "succeeded", {"seconds": round(time.time() - t0, 2)})
        log.info("job %s succeeded in %.1fs", job_id, time.time() - t0)
    except JobCancelled:
        finish(job_id, "cancelled", error="Cancelled by user")
        audit_job(job_type, job_id, user_id, "cancelled", {})
    except Exception as e:  # report real failures; never mark them successful
        log.exception("job %s failed", job_id)
        finish(job_id, "failed", error=f"{type(e).__name__}: {e}")
        audit_job(job_type, job_id, user_id, "failed", {"error": str(e)[:500]})


def _slot(worker_id: str) -> None:
    poll = get_settings().worker_poll_seconds
    while not _stop.is_set():
        try:
            jid = claim_next(worker_id)
        except Exception:
            log.exception("claim failed")
            jid = None
        if jid is None:
            _stop.wait(poll)
            continue
        run_job(jid)


def _scheduler() -> None:
    s = get_settings()
    last_alerts = 0.0
    while not _stop.is_set():
        try:
            recover_stale_jobs()
            now = time.time()
            if now - last_alerts > 60:
                last_alerts = now
                with session_scope() as db:
                    evaluate_all(db)
            if s.scheduler_enabled:
                with session_scope() as db:
                    for ds in db.scalars(select(DataSource).where(DataSource.enabled.is_(True), DataSource.configured.is_(True),
                                                                  DataSource.category.in_(["news", "social", "evidence"]))):
                        due = ds.last_attempt_at is None or ds.last_attempt_at < utcnow() - timedelta(minutes=ds.poll_interval_minutes)
                        if due and not db.scalar(select(Job.id).where(Job.job_type == "news_poll", Job.status.in_(["queued", "running"]),
                                                                       Job.resource_ref == f"source:{ds.key}").limit(1)):
                            enqueue(db, "news_poll", {"provider": ds.key}, user_id=None, title=f"Scheduled poll: {ds.name}",
                                    resource_ref=f"source:{ds.key}")
        except Exception:
            log.exception("scheduler iteration failed")
        if s.live_market_scheduler:
            try:
                live_market_tick()
            except Exception:
                log.exception("live market tick failed")
        _stop.wait(15)


def main() -> None:
    s = get_settings()
    configure_logging(s.log_level, s.log_json)
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    log.info("worker %s starting with %d slot(s)", worker_id, s.worker_concurrency)
    recover_stale_jobs()

    def _sig(*_: object) -> None:
        log.info("worker stopping (finishing current jobs)...")
        _stop.set()

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)
    threads = [threading.Thread(target=_slot, args=(worker_id,), daemon=True, name=f"slot-{i}") for i in range(max(1, s.worker_concurrency))]
    threads.append(threading.Thread(target=_scheduler, daemon=True, name="scheduler"))
    for t in threads:
        t.start()
    while not _stop.is_set():
        _stop.wait(1)
    for t in threads:
        t.join(timeout=30)


if __name__ == "__main__":
    main()
