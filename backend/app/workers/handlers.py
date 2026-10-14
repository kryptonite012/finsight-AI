"""Job handlers. Each handler owns its DB transactions and reports genuine progress."""

from __future__ import annotations

import logging
import traceback
from collections.abc import Callable
from datetime import date
from typing import Any

from sqlalchemy import select

from app.core.events import audit, notify
from app.db.base import utcnow
from app.db.session import session_scope
from app.models import Backtest, CleaningJob, NewsArticle, Symbol, TrainingRun
from app.services.alerts import evaluate_all, fire_event_alerts
from app.services.backtesting.service import mark_started, run_backtest
from app.services.cleaning.service import run_cleaning
from app.services.credibility.pipeline import process_article
from app.services.ingestion.service import load_demo_dataset, run_market_import, run_news_poll, sync_sources
from app.workers.queue import JobContext

log = logging.getLogger(__name__)
Handler = Callable[[JobContext], dict[str, Any]]


class JobCancelled(Exception):
    pass


def h_load_demo(ctx: JobContext) -> dict[str, Any]:
    with session_scope() as db:
        sync_sources(db)
        res = load_demo_dataset(db, progress=ctx.progress)
    return res


def h_cleaning(ctx: JobContext) -> dict[str, Any]:
    cid = ctx.payload["cleaning_job_id"]
    with session_scope() as db:
        cj = db.get(CleaningJob, cid)
        cj.status = "running"
    try:
        with session_scope() as db:
            cj = db.get(CleaningJob, cid)
            summary = run_cleaning(db, cj, progress=ctx.progress)
            if ctx.user_id:
                notify(db, ctx.user_id, "Cleaning job completed", f"{summary.get('values_corrected', 0)} corrected, "
                       f"{summary.get('values_flagged_only', 0)} flagged", kind="job", link=f"/app/data-quality?job={cid}")
        return {"cleaning_job_id": cid, "rows_cleaned": summary.get("rows_cleaned")}
    except Exception as e:
        with session_scope() as db:
            cj = db.get(CleaningJob, cid)
            cj.status = "failed"
            cj.error = f"{type(e).__name__}: {e}"
        raise


def h_backtest(ctx: JobContext) -> dict[str, Any]:
    bid = ctx.payload["backtest_id"]
    with session_scope() as db:
        mark_started(db.get(Backtest, bid))

    def cancel() -> bool:
        if ctx.should_cancel():
            raise JobCancelled("backtest cancelled by user")
        return False

    try:
        with session_scope() as db:
            bt = db.get(Backtest, bid)
            run_backtest(db, bt, progress=ctx.progress, should_cancel=cancel)
            bt.status = "succeeded"
            bt.finished_at = utcnow()
            notify(db, bt.user_id, "Backtest completed", bt.name, kind="job", link=f"/app/backtests/{bid}")
            fire_event_alerts(db, bt.user_id, "backtest_complete", f"Backtest '{bt.name}' completed", f"/app/backtests/{bid}")
        return {"backtest_id": bid}
    except (JobCancelled, InterruptedError):
        with session_scope() as db:
            bt = db.get(Backtest, bid)
            bt.status = "cancelled"
            bt.finished_at = utcnow()
        raise JobCancelled("cancelled")
    except Exception as e:
        with session_scope() as db:
            bt = db.get(Backtest, bid)
            bt.status = "failed"
            bt.error = f"{type(e).__name__}: {e}"
            bt.finished_at = utcnow()
            bt.logs = [*bt.logs, traceback.format_exc()[-3000:]]
            notify(db, bt.user_id, "Backtest failed", str(e)[:300], kind="job", severity="error", link=f"/app/backtests/{bid}")
            fire_event_alerts(db, bt.user_id, "model_failure", f"Backtest '{bt.name}' failed: {str(e)[:200]}")
        raise


def h_training(ctx: JobContext) -> dict[str, Any]:
    rid = ctx.payload["training_run_id"]

    def cancel() -> bool:
        return ctx.should_cancel()

    try:
        with session_scope() as db:
            run = db.get(TrainingRun, rid)
            run.status = "running"
            run.started_at = utcnow()
            run.logs = [*run.logs, f"{utcnow().isoformat()} training started"]
        with session_scope() as db:
            run = db.get(TrainingRun, rid)
            if run.family == "credibility":
                from app.services.credibility.training import run_credibility_training

                mv = run_credibility_training(db, run, ctx.progress)
            else:
                from app.services.reinforcement_learning.agents import CancelledError
                from app.services.reinforcement_learning.training import run_rl_training

                try:
                    mv = run_rl_training(db, run, ctx.progress, cancel)
                except CancelledError as e:
                    raise JobCancelled(str(e)) from e
            run.status = "succeeded"
            run.finished_at = utcnow()
            run.logs = [*run.logs, f"{utcnow().isoformat()} completed; registered {mv.name}:{mv.version}"]
            notify(db, run.user_id, "Training completed", f"{mv.name} {mv.version} registered (lifecycle: evaluated)", kind="job",
                   link="/app/training")
            fire_event_alerts(db, run.user_id, "training_complete", f"Training run #{rid} completed: {mv.version}", "/app/training")
        return {"training_run_id": rid}
    except JobCancelled:
        with session_scope() as db:
            run = db.get(TrainingRun, rid)
            run.status = "cancelled"
            run.finished_at = utcnow()
        raise
    except Exception as e:
        with session_scope() as db:
            run = db.get(TrainingRun, rid)
            run.status = "failed"
            run.error = f"{type(e).__name__}: {e}"
            run.finished_at = utcnow()
            run.logs = [*run.logs, traceback.format_exc()[-3000:]]
            notify(db, run.user_id, "Training failed", str(e)[:300], kind="job", severity="error", link="/app/training")
            fire_event_alerts(db, run.user_id, "model_failure", f"Training run #{rid} failed: {str(e)[:200]}")
        raise


def h_market_import(ctx: JobContext) -> dict[str, Any]:
    p = ctx.payload
    with session_scope() as db:
        return run_market_import(db, p["provider"], p["tickers"], date.fromisoformat(p["start"]), date.fromisoformat(p["end"]), ctx.progress)


def h_news_poll(ctx: JobContext) -> dict[str, Any]:
    with session_scope() as db:
        return run_news_poll(db, ctx.payload["provider"], ctx.progress)


def h_reprocess_news(ctx: JobContext) -> dict[str, Any]:
    """Re-run sentiment + credibility (e.g. after activating a new credibility model)."""
    only_demo = ctx.payload.get("demo")
    with session_scope() as db:
        q = select(NewsArticle.id)
        if only_demo is not None:
            q = q.where(NewsArticle.is_demo.is_(bool(only_demo)))
        ids = list(db.scalars(q.order_by(NewsArticle.first_seen_at)))
    for i, aid in enumerate(ids):
        if i % 20 == 0:
            if ctx.should_cancel():
                raise JobCancelled("cancelled")
            ctx.progress(i / max(len(ids), 1), f"{i}/{len(ids)} articles")
        with session_scope() as db:
            a = db.get(NewsArticle, aid)
            syms = list(db.scalars(select(Symbol).where(Symbol.is_demo.is_(a.is_demo))))
            process_article(db, a, syms)
    return {"reprocessed": len(ids)}


def h_alerts(ctx: JobContext) -> dict[str, Any]:
    with session_scope() as db:
        return {"triggered": evaluate_all(db, ctx.payload.get("user_id"))}


def h_universe_sync(ctx: JobContext) -> dict[str, Any]:
    from app.services.ingestion.http import ProviderError
    from app.services.market_data.sync import run_eod_import, run_universe_sync

    with session_scope() as db:
        res = run_universe_sync(db, lambda f, m: ctx.progress(0.6 * f, m))
    n = int(ctx.payload.get("eod_sessions", 0))
    if n:
        try:
            with session_scope() as db:
                res["eod"] = run_eod_import(db, sessions=n, progress=lambda f, m: ctx.progress(0.6 + 0.4 * f, m))
        except ProviderError as e:  # prices can be imported later; the universe itself synced fine
            res["eod_error"] = str(e)[:500]
    return {k: v for k, v in res.items() if k != "eod"} | ({"eod_inserted": res["eod"]["inserted"]} if "eod" in res else {})


def h_eod_import(ctx: JobContext) -> dict[str, Any]:
    from app.services.market_data.sync import run_eod_import

    with session_scope() as db:
        res = run_eod_import(db, sessions=int(ctx.payload.get("sessions", 1)), progress=lambda f, m: ctx.progress(0.8 * f, m))
    with session_scope() as db:
        res["index_bars"] = _refresh_index_history(db)
    return {"inserted": res["inserted"], "errors": res["errors"][:10], "index_bars": res["index_bars"]}


def _refresh_index_history(db: Any) -> int:
    from app.services.ingestion.http import ProviderError
    from app.services.market_data.quotes import backfill_daily_history
    from app.services.market_data.sync import ensure_indices

    n = 0
    for s in ensure_indices(db):
        try:
            n += backfill_daily_history(db, s, "5y" if s.history_checked_at is None else "1mo")
        except ProviderError as e:
            log.info("index history %s unavailable: %s", s.ticker, e)
    return n


def h_company_news(ctx: JobContext) -> dict[str, Any]:
    from app.services.market_data.news import refresh_symbol_news

    with session_scope() as db:
        s = db.get(Symbol, ctx.payload["symbol_id"])
        if s is None:
            return {"skipped": "symbol not found"}
        return refresh_symbol_news(db, s)


def h_market_news(ctx: JobContext) -> dict[str, Any]:
    from app.services.market_data.news import refresh_market_news

    with session_scope() as db:
        return refresh_market_news(db, ctx.payload.get("tickers"))


HANDLERS: dict[str, Handler] = {
    "load_demo": h_load_demo,
    "cleaning": h_cleaning,
    "backtest": h_backtest,
    "training": h_training,
    "market_import": h_market_import,
    "news_poll": h_news_poll,
    "reprocess_news": h_reprocess_news,
    "evaluate_alerts": h_alerts,
    "universe_sync": h_universe_sync,
    "eod_import": h_eod_import,
    "company_news": h_company_news,
    "market_news": h_market_news,
}


def audit_job(job_type: str, job_id: int, user_id: int | None, outcome: str, details: dict[str, Any]) -> None:
    with session_scope() as db:
        audit(db, f"job.{job_type}.{outcome}", user_id=user_id, resource_type="job", resource_id=job_id, details=details,
              outcome="success" if outcome == "succeeded" else "failure")

