from __future__ import annotations

import asyncio
import json
import secrets
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, text

from app.api.deps import DB, CurrentUser, Page, owned, require_role
from app.api.v1.news import NewsFilters, _tickers, article_row, filtered_stmt
from app.api.v1.portfolios import decision_out
from app.core import ratelimit
from app.core.config import get_settings
from app.core.errors import AppError, NotFound
from app.core.events import audit, notify
from app.db.base import utcnow
from app.db.session import session_scope
from app.models import (
    AlertEvent,
    AlertRule,
    AppEvent,
    AuditLog,
    CredibilityAssessment,
    DataSource,
    DataSourceLog,
    Job,
    MarketPrice,
    ModelVersion,
    NewsArticle,
    Notification,
    Portfolio,
    PortfolioDecision,
    PortfolioValuation,
    SupportMessage,
    SupportTicket,
    Symbol,
    User,
)
from app.schemas.common import JobRef
from app.services.alerts import ALERT_TYPES, evaluate_all
from app.services.ingestion.service import freshness, provider_registry, sync_sources, test_source
from app.services.portfolio.paper import valuation
from app.services.sentiment.models import sentiment_status
from app.services.support.knowledge import ARTICLES, assistant_answer, search
from app.workers.queue import enqueue

router = APIRouter(tags=["system"])


# ------------------------------------------------------------------------------- health
@router.get("/health")
def health() -> dict:
    s = get_settings()
    return {"status": "ok", "app": s.app_name, "version": s.app_version, "env": s.app_env, "demo_mode": s.demo_mode}


@router.get("/ready")
def ready(db: DB) -> dict:
    checks: dict[str, Any] = {}
    try:
        db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as e:  # pragma: no cover
        checks["database"] = f"error: {type(e).__name__}"
    from app.core.ratelimit import backend_name

    checks["rate_limiter"] = backend_name()
    hb = db.scalar(select(func.max(Job.heartbeat_at)))
    running = db.scalar(select(func.count(Job.id)).where(Job.status == "running")) or 0
    queued = db.scalar(select(func.count(Job.id)).where(Job.status == "queued")) or 0
    checks["jobs"] = {"running": running, "queued": queued, "last_heartbeat": hb.isoformat() if hb else None}
    ok = checks["database"] == "ok"
    if not ok:
        raise AppError("not ready", status_code=503, code="not_ready", details=checks)
    return {"status": "ready", "checks": checks}


@router.get("/metrics", response_class=PlainTextResponse)
def metrics(db: DB) -> str:
    lines = ["# HELP finsight_jobs Jobs by type and status", "# TYPE finsight_jobs gauge"]
    for t, st, n in db.execute(select(Job.job_type, Job.status, func.count()).group_by(Job.job_type, Job.status)):
        lines.append(f'finsight_jobs{{type="{t}",status="{st}"}} {n}')
    lines += ["# TYPE finsight_news_articles gauge", f"finsight_news_articles {db.scalar(select(func.count(NewsArticle.id))) or 0}"]
    lines += ["# TYPE finsight_price_bars gauge", f"finsight_price_bars {db.scalar(select(func.count(MarketPrice.id))) or 0}"]
    for k, st in db.execute(select(DataSource.key, DataSource.status)):
        lines.append(f'finsight_source_up{{source="{k}"}} {1 if st == "ok" else 0}')
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------- data sources
def source_out(ds: DataSource) -> dict:
    return {"key": ds.key, "name": ds.name, "category": ds.category, "description": ds.description, "enabled": ds.enabled,
            "requires_credentials": ds.requires_credentials, "configured": ds.configured, "status": ds.status, "cadence": ds.cadence,
            "poll_interval_minutes": ds.poll_interval_minutes, "last_attempt_at": ds.last_attempt_at.isoformat() if ds.last_attempt_at else None,
            "last_success_at": ds.last_success_at.isoformat() if ds.last_success_at else None, "last_error": ds.last_error,
            "consecutive_failures": ds.consecutive_failures, "circuit_open_until": ds.circuit_open_until.isoformat() if ds.circuit_open_until else None,
            "rate_limit_info": ds.rate_limit_info, "records_ingested": ds.records_ingested, "terms_note": ds.terms_note, "freshness": freshness(ds),
            "capabilities": [c for c in ("fetch_history", "fetch_news", "fetch_evidence") if hasattr(provider_registry().get(ds.key), c)]}


@router.get("/data-sources/status")
def sources(db: DB, _: CurrentUser) -> list[dict]:
    out = [source_out(d) for d in sync_sources(db)]
    db.commit()
    return out


@router.post("/data-sources/{key}/test")
def test(key: str, db: DB, user: CurrentUser) -> dict:
    ratelimit.check(f"srctest:{user.id}", 20, 300)
    if key not in provider_registry():
        raise NotFound("unknown data source")
    res = test_source(db, key)
    audit(db, "datasource.test", user_id=user.id, resource_type="data_source", resource_id=key, details={"ok": res["ok"]})
    db.commit()
    return res


@router.post("/data-sources/{key}/poll", response_model=JobRef, status_code=202)
def poll(key: str, db: DB, user: User = Depends(require_role("admin", "analyst"))) -> JobRef:
    p = provider_registry().get(key)
    if p is None or not (hasattr(p, "fetch_news") or hasattr(p, "fetch_evidence")):
        raise AppError("This source does not support news/evidence polling", status_code=422, code="unsupported")
    job = enqueue(db, "news_poll", {"provider": key}, user_id=user.id, title=f"Poll {p.info.name}", resource_ref=f"source:{key}")
    db.commit()
    return JobRef(job_id=job.id, status=job.status)


@router.get("/data-sources/{key}/logs")
def source_logs(key: str, db: DB, _: CurrentUser, limit: int = Query(50, ge=1, le=500)) -> list[dict]:
    ds = db.scalar(select(DataSource).where(DataSource.key == key))
    if ds is None:
        raise NotFound("unknown data source")
    return [{"at": lg.at.isoformat(), "level": lg.level, "message": lg.message, "records": lg.records, "duration_ms": lg.duration_ms}
            for lg in db.scalars(select(DataSourceLog).where(DataSourceLog.source_id == ds.id).order_by(DataSourceLog.id.desc()).limit(limit))]


@router.post("/system/demo/load", response_model=JobRef, status_code=202)
def load_demo(db: DB, user: CurrentUser) -> JobRef:
    has_demo = db.scalar(select(Symbol.id).where(Symbol.is_demo.is_(True)).limit(1)) is not None
    if has_demo and user.role not in ("admin", "analyst"):
        raise AppError("Demo data is already loaded", status_code=409, code="already_loaded")
    running = db.scalar(select(Job.id).where(Job.job_type == "load_demo", Job.status.in_(["queued", "running"])).limit(1))
    if running:
        return JobRef(job_id=running, status="running")
    job = enqueue(db, "load_demo", {}, user_id=user.id, title="Load synthetic demo dataset")
    db.commit()
    return JobRef(job_id=job.id, status=job.status)


@router.get("/system/status")
def system_status(db: DB, _: CurrentUser) -> dict:
    demo_last = db.scalar(select(func.max(MarketPrice.trade_date)).where(MarketPrice.is_demo.is_(True)))
    real_last = db.scalar(select(func.max(MarketPrice.trade_date)).where(MarketPrice.is_demo.is_(False)))
    from app.services.reinforcement_learning.agents import rl_available

    ok, why = rl_available()
    return {"demo_data_loaded": demo_last is not None, "demo_last_date": demo_last.isoformat() if demo_last else None,
            "real_data_loaded": real_last is not None, "real_last_date": real_last.isoformat() if real_last else None,
            "demo_mode": get_settings().demo_mode, "sentiment_model": sentiment_status(), "rl": {"available": ok, "status": why},
            "external_requirements": {
                "Listed companies (NSE + BSE)": "exchange master lists (network, or admin upload of the official files)",
                "Official end-of-day prices": "NSE/BSE bhavcopies (network, or admin upload)",
                "Intraday quotes & charts": "Yahoo Finance chart API (network; unofficial, may be delayed)",
                "Company & market news": "Google News RSS + publisher RSS feeds (network), NewsAPI/Reddit (API keys)",
                "FinBERT sentiment": "transformers + torch + model weights (network once, or pre-cached)",
                "Regulatory evidence": "SEC EDGAR (User-Agent) or authorised NSE/BSE/SEBI dataset uploads",
                "Works offline": "demo data, cleaning, credibility baseline, portfolios, backtests, RL training (CPU), reports, support desk"}}


# ------------------------------------------------------------------------------- overview
@router.get("/dashboard/overview")
def overview(db: DB, user: CurrentUser, portfolio_id: int | None = None) -> dict:
    status = system_status(db, user)
    pf = None
    q = select(Portfolio).where(Portfolio.user_id == user.id)
    p = db.get(Portfolio, portfolio_id) if portfolio_id else db.scalar(q.order_by(Portfolio.id).limit(1))
    if p and p.user_id == user.id:
        v = valuation(db, p)
        vals = db.scalars(select(PortfolioValuation).where(PortfolioValuation.portfolio_id == p.id).order_by(PortfolioValuation.valued_at)).all()
        series = [x.total_value for x in vals]
        peak, mdd = 0.0, 0.0
        for x in series:
            peak = max(peak, x)
            mdd = min(mdd, x / peak - 1 if peak else 0)
        daily = 0.0
        for h in v["holdings"]:
            rows = db.execute(select(MarketPrice.close).where(MarketPrice.symbol_id == h["symbol_id"]).order_by(MarketPrice.trade_date.desc()).limit(2)).scalars().all()
            if len(rows) == 2 and rows[0] and rows[1]:
                daily += h["quantity"] * (rows[0] - rows[1])
        bench_ret = None
        bvals = [x.benchmark_value for x in vals if x.benchmark_value]
        if len(bvals) >= 1 and vals[-1].benchmark_value:
            bench_ret = vals[-1].benchmark_value / bvals[0] - 1
        pf = {"id": p.id, "name": p.name, "data_mode": p.data_mode, "valuation": v, "daily_change": round(daily, 2),
              "daily_change_pct": daily / (v["total_value"] - daily) if v["total_value"] - daily > 0 else None,
              "max_drawdown_recorded": mdd if len(series) > 1 else None, "benchmark_return_since_inception": bench_ret,
              "price_basis": "synthetic demo closes" if p.data_mode == "demo" else "delayed end-of-day closes"}
    decisions = [decision_out(d) for d in db.scalars(select(PortfolioDecision).where(PortfolioDecision.user_id == user.id)
                                                     .order_by(PortfolioDecision.id.desc()).limit(5))]
    news = {}
    for label, statuses in (("verified", ["verified", "likely_credible"]), ("unverified", ["unverified", "suspect", "contradicted"])):
        rows = db.execute(filtered_stmt(db, user, NewsFilters(**_nf_defaults())).where(CredibilityAssessment.status.in_(statuses)).limit(5)).all()
        tk = _tickers(db, [r[0].id for r in rows])
        news[label] = [article_row(a, ca, sa, tk.get(a.id, [])) for a, ca, sa in rows]
    srcs = [{"key": d.key, "name": d.name, "status": d.status, "configured": d.configured, "freshness": freshness(d)}
            for d in db.scalars(select(DataSource).order_by(DataSource.category, DataSource.key))]
    jobs = [{"id": j.id, "type": j.job_type, "title": j.title, "status": j.status, "progress": j.progress, "stage": j.stage}
            for j in db.scalars(select(Job).where(Job.user_id == user.id, Job.status.in_(["queued", "running"])).order_by(Job.id.desc()).limit(10))]
    alerts = [{"id": a.id, "message": a.message, "triggered_at": a.triggered_at.isoformat(), "acknowledged": a.acknowledged}
              for a in db.scalars(select(AlertEvent).where(AlertEvent.user_id == user.id).order_by(AlertEvent.id.desc()).limit(5))]
    audits = [{"at": a.at.isoformat(), "action": a.action, "outcome": a.outcome, "resource": f"{a.resource_type}:{a.resource_id}"}
              for a in db.scalars(select(AuditLog).where(AuditLog.user_id == user.id).order_by(AuditLog.id.desc()).limit(6))]
    models = [{"name": m.name, "version": m.version, "family": m.family, "lifecycle": m.lifecycle, "active": m.is_active}
              for m in db.scalars(select(ModelVersion).where(or_(ModelVersion.user_id == user.id, ModelVersion.user_id.is_(None)))
                                  .order_by(ModelVersion.id.desc()).limit(5))]
    return {"system": status, "portfolio": pf, "decisions": decisions, "news": news, "sources": srcs, "jobs": jobs, "alerts": alerts,
            "audit": audits, "models": models}


def _nf_defaults() -> dict:
    return {"q": "", "symbol_id": None, "publisher": None, "date_from": None, "date_to": None, "cred_min": None, "cred_max": None,
            "sentiment": None, "status": None, "evidence_status": None, "demo": None, "duplicates": "hide", "saved_only": False, "sort": "newest"}


# ------------------------------------------------------------------------------- SSE events
@router.get("/events/stream")
async def stream(request: Request, user: CurrentUser) -> StreamingResponse:
    """Server-Sent Events of genuine application events (job progress written by workers, notifications)."""
    uid = user.id
    last_header = request.headers.get("last-event-id")
    serverless = get_settings().serverless
    retry_ms = get_settings().serverless_events_retry_ms if serverless else 3000

    def latest_id() -> int:
        with session_scope() as db:
            return int(db.scalar(select(func.max(AppEvent.id))) or 0)

    def fetch(after: int) -> list[tuple[int, str, dict]]:
        with session_scope() as db:
            rows = db.execute(select(AppEvent.id, AppEvent.event_type, AppEvent.payload).where(
                AppEvent.id > after, or_(AppEvent.user_id == uid, AppEvent.user_id.is_(None))).order_by(AppEvent.id).limit(200)).all()
            return [(r[0], r[1], r[2]) for r in rows]

    async def gen():  # type: ignore[no-untyped-def]
        last = int(last_header) if last_header and last_header.isdigit() else await run_in_threadpool(latest_id)
        # `id:` makes the client resume from here on reconnect, even when no event arrived in between.
        yield f"retry: {retry_ms}\nid: {last}\nevent: hello\ndata: {json.dumps({'last_id': last})}\n\n"
        if serverless:
            # Serverless hosts bill open connections and cut them at the time limit: answer the poll and close.
            # The client reconnects after `retry` with Last-Event-ID, so no event is missed.
            for eid, et, payload in await run_in_threadpool(fetch, last):
                yield f"id: {eid}\nevent: {et}\ndata: {json.dumps(payload, default=str)}\n\n"
            return
        idle = 0
        while not await request.is_disconnected():
            events = await run_in_threadpool(fetch, last)
            for eid, et, payload in events:
                last = eid
                yield f"id: {eid}\nevent: {et}\ndata: {json.dumps(payload, default=str)}\n\n"
            idle = 0 if events else idle + 1
            if idle and idle % 15 == 0:
                yield ": keep-alive\n\n"
            await asyncio.sleep(1.0)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------------------- notifications
@router.get("/notifications")
def notifications(db: DB, user: CurrentUser, page: Page = Depends(), unread_only: bool = False) -> dict:
    q = select(Notification).where(Notification.user_id == user.id)
    if unread_only:
        q = q.where(Notification.read_at.is_(None))
    res = page.apply(db, q.order_by(Notification.id.desc()), lambda n: {
        "id": n.id, "kind": n.kind, "severity": n.severity, "title": n.title, "body": n.body, "link": n.link,
        "read": n.read_at is not None, "created_at": n.created_at.isoformat()})
    res["unread"] = db.scalar(select(func.count(Notification.id)).where(Notification.user_id == user.id, Notification.read_at.is_(None))) or 0
    return res


@router.post("/notifications/{nid}/read")
def read_notification(nid: int, db: DB, user: CurrentUser) -> dict:
    n = owned(db.get(Notification, nid), user, "notification")
    n.read_at = n.read_at or utcnow()
    db.commit()
    return {"id": nid, "read": True}


@router.post("/notifications/read-all")
def read_all(db: DB, user: CurrentUser) -> dict:
    n = 0
    for x in db.scalars(select(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))):
        x.read_at = utcnow()
        n += 1
    db.commit()
    return {"marked": n}


# ------------------------------------------------------------------------------- alerts
class AlertIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    alert_type: str
    symbol_id: int | None = None
    portfolio_id: int | None = None
    threshold: float | None = None
    channels: list[Literal["in_app", "email"]] = Field(default_factory=lambda: ["in_app"])
    enabled: bool = True
    cooldown_minutes: int = Field(60, ge=0, le=10080)


def alert_out(r: AlertRule) -> dict:
    from sqlalchemy.orm import object_session

    sess = object_session(r)
    sym = sess.get(Symbol, r.symbol_id) if sess is not None and r.symbol_id else None
    return {"id": r.id, "name": r.name, "alert_type": r.alert_type, "symbol_id": r.symbol_id, "ticker": sym.ticker if sym else None, "portfolio_id": r.portfolio_id, "threshold": r.threshold,
            "channels": r.channels, "enabled": r.enabled, "cooldown_minutes": r.cooldown_minutes,
            "last_triggered_at": r.last_triggered_at.isoformat() if r.last_triggered_at else None, "created_at": r.created_at.isoformat()}


def _validate_alert(db: DB, user: User, body: AlertIn) -> None:
    if body.alert_type not in ALERT_TYPES:
        raise AppError(f"alert_type must be one of {sorted(ALERT_TYPES)}", status_code=422, code="validation_error")
    needs_symbol = body.alert_type in ("price_above", "price_below", "price_move_pct", "credibility_change", "sentiment_shift")
    # misinformation_cluster: symbol optional (all stocks when omitted); threshold = minimum items in 48 h
    if needs_symbol:
        from app.api.v1.market import get_symbol

        if not body.symbol_id:
            raise AppError("symbol_id is required for this alert type", status_code=422, code="validation_error")
        get_symbol(db, user, body.symbol_id)
    if body.alert_type in ("price_above", "price_below", "price_move_pct", "sentiment_shift", "drawdown") and body.threshold is None:
        raise AppError("threshold is required for this alert type", status_code=422, code="validation_error")
    if body.alert_type == "drawdown":
        if not body.portfolio_id:
            raise AppError("portfolio_id is required for drawdown alerts", status_code=422, code="validation_error")
        owned(db.get(Portfolio, body.portfolio_id), user, "portfolio")


@router.get("/alerts")
def list_alerts(db: DB, user: CurrentUser) -> dict:
    rules = [alert_out(r) for r in db.scalars(select(AlertRule).where(AlertRule.user_id == user.id).order_by(AlertRule.id.desc()))]
    events = [{"id": e.id, "rule_id": e.rule_id, "triggered_at": e.triggered_at.isoformat(), "message": e.message, "value": e.value,
               "delivery": e.delivery, "acknowledged": e.acknowledged}
              for e in db.scalars(select(AlertEvent).where(AlertEvent.user_id == user.id).order_by(AlertEvent.id.desc()).limit(200))]
    return {"rules": rules, "events": events, "types": sorted(ALERT_TYPES)}


@router.post("/alerts", status_code=201)
def create_alert(body: AlertIn, db: DB, user: CurrentUser) -> dict:
    _validate_alert(db, user, body)
    r = AlertRule(user_id=user.id, **body.model_dump())
    db.add(r)
    db.flush()
    audit(db, "alert.create", user_id=user.id, resource_type="alert", resource_id=r.id, details={"type": body.alert_type})
    db.commit()
    return alert_out(r)


@router.put("/alerts/{aid}")
def update_alert(aid: int, body: AlertIn, db: DB, user: CurrentUser) -> dict:
    r = owned(db.get(AlertRule, aid), user, "alert")
    _validate_alert(db, user, body)
    for k, v in body.model_dump().items():
        setattr(r, k, v)
    db.commit()
    return alert_out(r)


@router.delete("/alerts/{aid}", status_code=204)
def delete_alert(aid: int, db: DB, user: CurrentUser) -> None:
    db.delete(owned(db.get(AlertRule, aid), user, "alert"))
    db.commit()


@router.post("/alerts/evaluate")
def evaluate_now(db: DB, user: CurrentUser) -> dict:
    ratelimit.check(f"alerteval:{user.id}", 20, 300)
    n = evaluate_all(db, user.id)
    db.commit()
    return {"triggered": n}


@router.post("/alerts/events/{eid}/ack")
def ack(eid: int, db: DB, user: CurrentUser) -> dict:
    e = owned(db.get(AlertEvent, eid), user, "alert event")
    e.acknowledged = True
    db.commit()
    return {"id": eid, "acknowledged": True}


# ------------------------------------------------------------------------------- audit
@router.get("/audit-logs")
def audit_logs(db: DB, user: CurrentUser, page: Page = Depends(), action: str | None = Query(None, max_length=80),
               outcome: Literal["success", "failure"] | None = None, all_users: bool = False) -> dict:
    q = select(AuditLog)
    if not (all_users and user.role == "admin"):
        q = q.where(AuditLog.user_id == user.id)
    if action:
        q = q.where(AuditLog.action.like(f"{action}%"))
    if outcome:
        q = q.where(AuditLog.outcome == outcome)
    return page.apply(db, q.order_by(AuditLog.id.desc()), lambda a: {
        "id": a.id, "at": a.at.isoformat(), "user_id": a.user_id, "action": a.action, "resource_type": a.resource_type,
        "resource_id": a.resource_id, "details": a.details, "ip": a.ip, "request_id": a.request_id, "outcome": a.outcome})


# ------------------------------------------------------------------------------- support
@router.get("/support/articles")
def kb(q: str = Query("", max_length=200)) -> list[dict]:
    return search(q, 20) if q else [{**a, "score": None} for a in ARTICLES]


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


@router.post("/support/assistant")
def assistant(body: AskIn, request: Request) -> dict:
    ratelimit.check(f"assistant:{request.client.host if request.client else ''}", 60, 600)
    return assistant_answer(body.question)


class TicketIn(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    category: Literal["account", "data", "models", "portfolio", "bug", "feature", "other"]
    priority: Literal["low", "normal", "high"] = "normal"
    message: str = Field(min_length=5, max_length=10000)


def ticket_out(db: DB, t: SupportTicket, with_messages: bool = False, include_internal: bool = False) -> dict:
    out = {"id": t.id, "reference": t.reference, "subject": t.subject, "category": t.category, "priority": t.priority, "status": t.status,
           "satisfaction": t.satisfaction, "created_at": t.created_at.isoformat(), "updated_at": t.updated_at.isoformat(), "user_id": t.user_id}
    if with_messages:
        q = select(SupportMessage).where(SupportMessage.ticket_id == t.id)
        if not include_internal:
            q = q.where(SupportMessage.is_internal.is_(False))
        out["messages"] = [{"id": m.id, "author_role": m.author_role, "body": m.body, "created_at": m.created_at.isoformat(), "internal": m.is_internal}
                           for m in db.scalars(q.order_by(SupportMessage.id))]
    return out


def _get_ticket(db: DB, user: User, tid: int) -> SupportTicket:
    t = db.get(SupportTicket, tid)
    if t is None or (t.user_id != user.id and user.role != "admin"):
        raise NotFound("ticket not found")
    return t


@router.get("/support/tickets")
def my_tickets(db: DB, user: CurrentUser, page: Page = Depends(), scope: Literal["mine", "all"] = "mine",
               status: Literal["open", "pending", "resolved", "closed"] | None = None) -> dict:
    q = select(SupportTicket)
    if scope == "mine" or user.role != "admin":
        q = q.where(SupportTicket.user_id == user.id)
    if status:
        q = q.where(SupportTicket.status == status)
    return page.apply(db, q.order_by(SupportTicket.updated_at.desc()), lambda t: ticket_out(db, t))


@router.post("/support/tickets", status_code=201)
def create_ticket(body: TicketIn, db: DB, user: CurrentUser) -> dict:
    ratelimit.check(f"ticket:{user.id}", 10, 3600)
    ref = f"FS-{utcnow().strftime('%y%m')}-{secrets.token_hex(3).upper()}"
    t = SupportTicket(user_id=user.id, subject=body.subject, category=body.category, priority=body.priority, status="open", reference=ref)
    db.add(t)
    db.flush()
    db.add(SupportMessage(ticket_id=t.id, author_id=user.id, author_role="customer", body=body.message, created_at=utcnow()))
    kb_hit = assistant_answer(f"{body.subject} {body.message}")
    if kb_hit["answered"]:
        db.add(SupportMessage(ticket_id=t.id, author_id=None, author_role="assistant", created_at=utcnow(),
                              body=f"Automated help-center suggestion (not a human reply): {kb_hit['articles'][0]['title']} — "
                                   f"{kb_hit['articles'][0]['body'][:500]} A support team member will follow up."))
    for admin in db.scalars(select(User).where(User.role == "admin", User.id != user.id)):
        notify(db, admin.id, f"New support ticket {ref}", body.subject, kind="support", link=f"/app/support?ticket={t.id}")
    audit(db, "support.ticket_create", user_id=user.id, resource_type="ticket", resource_id=t.id)
    db.commit()
    return ticket_out(db, t, with_messages=True)


@router.get("/support/tickets/{tid}")
def get_ticket(tid: int, db: DB, user: CurrentUser) -> dict:
    t = _get_ticket(db, user, tid)
    return ticket_out(db, t, with_messages=True, include_internal=user.role == "admin")


class ReplyIn(BaseModel):
    body: str = Field(min_length=1, max_length=10000)
    internal: bool = False


@router.post("/support/tickets/{tid}/messages", status_code=201)
def reply(tid: int, body: ReplyIn, db: DB, user: CurrentUser) -> dict:
    t = _get_ticket(db, user, tid)
    if t.status == "closed":
        raise AppError("Ticket is closed; open a new ticket", status_code=409, code="closed")
    agent = user.role == "admin" and t.user_id != user.id
    db.add(SupportMessage(ticket_id=t.id, author_id=user.id, author_role="agent" if agent else "customer", body=body.body,
                          created_at=utcnow(), is_internal=body.internal and agent))
    t.status = "pending" if agent else "open"
    t.updated_at = utcnow()
    if agent and not body.internal:
        notify(db, t.user_id, f"Support replied to {t.reference}", body.body[:200], kind="support", link=f"/app/support?ticket={t.id}")
    db.commit()
    return ticket_out(db, t, with_messages=True, include_internal=user.role == "admin")


class TicketStatusIn(BaseModel):
    status: Literal["open", "pending", "resolved", "closed"] | None = None
    satisfaction: int | None = Field(None, ge=1, le=5)


@router.patch("/support/tickets/{tid}")
def update_ticket(tid: int, body: TicketStatusIn, db: DB, user: CurrentUser) -> dict:
    t = _get_ticket(db, user, tid)
    if body.status:
        if user.role != "admin" and body.status not in ("resolved", "closed", "open"):
            raise AppError("Customers can resolve, close or reopen tickets", status_code=403, code="forbidden")
        t.status = body.status
    if body.satisfaction is not None:
        if t.user_id != user.id:
            raise AppError("Only the requester can rate support", status_code=403, code="forbidden")
        t.satisfaction = body.satisfaction
    t.updated_at = utcnow()
    db.commit()
    return ticket_out(db, t, with_messages=True)


# ------------------------------------------------------------------------------- admin
@router.get("/admin/users")
def admin_users(db: DB, page: Page = Depends(), _: User = Depends(require_role("admin"))) -> dict:
    return page.apply(db, select(User).order_by(User.id), lambda u: {
        "id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role, "is_active": u.is_active, "is_demo": u.is_demo,
        "created_at": u.created_at.isoformat(), "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None})


class AdminUserPatch(BaseModel):
    role: Literal["user", "analyst", "admin"] | None = None
    is_active: bool | None = None


@router.patch("/admin/users/{uid}")
def admin_patch_user(uid: int, body: AdminUserPatch, db: DB, admin: User = Depends(require_role("admin"))) -> dict:
    u = db.get(User, uid)
    if u is None:
        raise NotFound("user not found")
    if u.id == admin.id and (body.role not in (None, "admin") or body.is_active is False):
        raise AppError("You cannot demote or disable yourself", status_code=409, code="self_change")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(u, k, v)
    audit(db, "admin.user_update", user_id=admin.id, resource_type="user", resource_id=uid, details=body.model_dump(exclude_unset=True))
    db.commit()
    return {"id": u.id, "role": u.role, "is_active": u.is_active}

