"""Alert evaluation and delivery.

Condition alerts (price/credibility/sentiment/drawdown/provider) are evaluated periodically by the worker and
on demand. Event alerts (backtest/training completion, model failure) are fired from job handlers.
Delivery channels: ``in_app`` (always available). ``email`` is recorded as *skipped* unless SMTP is configured —
the delivery history states this honestly rather than pretending a message was sent.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.events import notify
from app.db.base import utcnow
from app.models import (
    AlertEvent,
    AlertRule,
    ArticleTicker,
    CredibilityAssessment,
    DataSource,
    LiveQuote,
    MarketPrice,
    NewsArticle,
    Portfolio,
    SentimentAssessment,
    Symbol,
)
from app.services.market_data.session import IST
from app.services.portfolio.paper import valuation

CONDITION_TYPES = {"price_above", "price_below", "price_move_pct", "credibility_change", "misinformation_cluster", "sentiment_shift",
                   "drawdown", "provider_failure"}
EVENT_TYPES = {"backtest_complete", "training_complete", "model_failure"}
ALERT_TYPES = CONDITION_TYPES | EVENT_TYPES


def _deliver(db: Session, rule: AlertRule, message: str, value: float | None, link: str | None = None) -> AlertEvent:
    now = utcnow()
    delivery = []
    for ch in rule.channels or ["in_app"]:
        if ch == "in_app":
            notify(db, rule.user_id, f"Alert: {rule.name}", message, kind="alert", severity="warning", link=link or "/app/alerts")
            delivery.append({"channel": "in_app", "status": "delivered", "at": now.isoformat()})
        else:
            delivery.append({"channel": ch, "status": "skipped", "at": now.isoformat(), "error": f"{ch} delivery is not configured on this server"})
    ev = AlertEvent(rule_id=rule.id, user_id=rule.user_id, triggered_at=now, message=message[:500], value=value, delivery=delivery)
    db.add(ev)
    rule.last_triggered_at = now
    return ev


def _cooling(rule: AlertRule) -> bool:
    return bool(rule.last_triggered_at and rule.last_triggered_at > utcnow() - timedelta(minutes=rule.cooldown_minutes))


def _last_two_closes(db: Session, symbol_id: int) -> list[tuple[Any, float]]:
    rows = db.execute(select(MarketPrice.trade_date, MarketPrice.close).where(MarketPrice.symbol_id == symbol_id, MarketPrice.close.is_not(None))
                      .order_by(MarketPrice.trade_date.desc()).limit(2)).all()
    return [(d, c) for d, c in rows]


def evaluate_rule(db: Session, rule: AlertRule) -> AlertEvent | None:
    if not rule.enabled or rule.alert_type not in CONDITION_TYPES or _cooling(rule):
        return None
    t = rule.alert_type
    sym = db.get(Symbol, rule.symbol_id) if rule.symbol_id else None
    if t in ("price_above", "price_below", "price_move_pct") and sym:
        rows = _last_two_closes(db, sym.id)
        verb = "closed at"
        link = f"/app/market?symbol={sym.id}" if sym.is_demo else f"/app/stocks/{sym.id}"
        lq = None if sym.is_demo else db.scalar(select(LiveQuote).where(LiveQuote.symbol_id == sym.id))
        if lq is not None and (not rows or lq.as_of.astimezone(IST).date() > rows[0][0]):
            # intraday: compare the latest quote against the previous close; fires at most once per session
            prev = [(lq.as_of.astimezone(IST).date(), lq.prev_close)] if lq.prev_close else []
            rows = [(lq.as_of.astimezone(IST).date(), lq.price), *prev]
            verb = f"traded at (quote {lq.as_of.astimezone(IST).strftime('%H:%M')} IST)" if lq.kind != "eod" else "closed at"
        if not rows:
            return None
        d, c = rows[0]
        state_key = f"{t}:{d.isoformat()}"
        if rule.state.get("last_fired_key") == state_key:
            return None
        tag = " (synthetic demo price)" if sym.is_demo else ""
        if t == "price_above" and rule.threshold is not None and c >= rule.threshold:
            rule.state = {**rule.state, "last_fired_key": state_key}
            return _deliver(db, rule, f"{sym.ticker} {verb} {c:,.2f} on {d} (>= {rule.threshold:,.2f}){tag}", c, link)
        if t == "price_below" and rule.threshold is not None and c <= rule.threshold:
            rule.state = {**rule.state, "last_fired_key": state_key}
            return _deliver(db, rule, f"{sym.ticker} {verb} {c:,.2f} on {d} (<= {rule.threshold:,.2f}){tag}", c, link)
        if t == "price_move_pct" and len(rows) == 2 and rule.threshold:
            r = c / rows[1][1] - 1
            if abs(r) * 100 >= rule.threshold:
                rule.state = {**rule.state, "last_fired_key": state_key}
                return _deliver(db, rule, f"{sym.ticker} moved {r:+.2%} on {d} (threshold ±{rule.threshold}%){tag}", r * 100, link)
    if t == "credibility_change" and sym:
        last_id = int(rule.state.get("last_assessment_id", 0))
        q = (select(CredibilityAssessment, NewsArticle.title).join(NewsArticle, NewsArticle.id == CredibilityAssessment.article_id)
             .join(ArticleTicker, ArticleTicker.article_id == NewsArticle.id)
             .where(ArticleTicker.symbol_id == sym.id, CredibilityAssessment.id > last_id,
                    CredibilityAssessment.status.in_(["contradicted", "suspect"])).order_by(CredibilityAssessment.id))
        hits = db.execute(q).all()
        max_id = db.scalar(select(func.max(CredibilityAssessment.id))) or 0
        rule.state = {**rule.state, "last_assessment_id": int(max_id)}
        if hits and last_id:
            ca, title = hits[-1]
            return _deliver(db, rule, f"{len(hits)} new {sym.ticker} item(s) assessed as suspect/contradicted, e.g. '{title[:90]}'", float(len(hits)),
                            f"/app/news?article={ca.article_id}")
    if t == "misinformation_cluster":
        from app.services.credibility.clusters import misinformation_clusters

        clusters = misinformation_clusters(db, hours=48, min_items=int(rule.threshold or 3), symbol_id=sym.id if sym else None)
        fired = set(rule.state.get("fired", []))
        new = [c for c in clusters if f"{c['symbol_id']}:{c['first_seen'][:13]}" not in fired]
        if new:
            c = new[0]
            rule.state = {**rule.state, "fired": [*list(fired)[-200:], *(f"{x['symbol_id']}:{x['first_seen'][:13]}" for x in new)]}
            tone = " with mostly positive tone (pump signature)" if c["pump_signature"] else ""
            return _deliver(db, rule, f"{c['low_credibility_items']} low-credibility items about {c['ticker']} in 48 h{tone}",
                            float(c["low_credibility_items"]), f"/app/credibility?cluster={c['symbol_id']}")
    if t == "sentiment_shift" and sym and rule.threshold:
        rows = db.execute(select(SentimentAssessment.polarity).join(ArticleTicker, ArticleTicker.article_id == SentimentAssessment.article_id)
                          .where(ArticleTicker.symbol_id == sym.id).order_by(SentimentAssessment.id.desc()).limit(10)).scalars().all()
        if len(rows) >= 4:
            recent, prior = sum(rows[:3]) / 3, sum(rows[3:]) / len(rows[3:])
            if abs(recent - prior) >= rule.threshold and rule.state.get("last_value") != round(recent, 3):
                rule.state = {**rule.state, "last_value": round(recent, 3)}
                return _deliver(db, rule, f"{sym.ticker} average news polarity shifted {prior:+.2f} → {recent:+.2f}", recent - prior)
    if t == "drawdown" and rule.portfolio_id and rule.threshold:
        p = db.get(Portfolio, rule.portfolio_id)
        if p and p.user_id == rule.user_id:
            v = valuation(db, p)
            dd = v["total_value"] / p.initial_capital - 1
            if dd * 100 <= -abs(rule.threshold) and not rule.state.get("breached"):
                rule.state = {**rule.state, "breached": True}
                return _deliver(db, rule, f"Portfolio '{p.name}' is {dd:.2%} below initial capital (threshold -{abs(rule.threshold)}%)", dd * 100,
                                f"/app/portfolio?id={p.id}")
            if dd * 100 > -abs(rule.threshold):
                rule.state = {**rule.state, "breached": False}
    if t == "provider_failure":
        down = db.scalars(select(DataSource).where(DataSource.status == "down")).all()
        keys = sorted(d.key for d in down)
        if keys and keys != rule.state.get("down"):
            rule.state = {**rule.state, "down": keys}
            return _deliver(db, rule, f"Data provider(s) down: {', '.join(keys)}", float(len(keys)), "/app/data-sources")
        if not keys:
            rule.state = {**rule.state, "down": []}
    return None


def evaluate_all(db: Session, user_id: int | None = None) -> int:
    q = select(AlertRule).where(AlertRule.enabled.is_(True), AlertRule.alert_type.in_(CONDITION_TYPES))
    if user_id:
        q = q.where(AlertRule.user_id == user_id)
    n = 0
    for rule in db.scalars(q).all():
        if evaluate_rule(db, rule):
            n += 1
    return n


def fire_event_alerts(db: Session, user_id: int, alert_type: str, message: str, link: str | None = None) -> None:
    for rule in db.scalars(select(AlertRule).where(AlertRule.user_id == user_id, AlertRule.alert_type == alert_type, AlertRule.enabled.is_(True))):
        _deliver(db, rule, message, None, link)
