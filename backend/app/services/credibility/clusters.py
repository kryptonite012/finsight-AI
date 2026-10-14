"""Misinformation clusters (research paper, Section 3.8 alerts view): bursts of low-credibility items about one stock
within a short window — the early signature of a pump. Point-in-time: each article's latest assessment is used."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import ArticleTicker, CredibilityAssessment, NewsArticle, SentimentAssessment, Symbol


def misinformation_clusters(db: Session, *, hours: float = 48, min_items: int = 3, theta: float = 0.5, demo: bool | None = None,
                            symbol_id: int | None = None, now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or utcnow()
    since = now - timedelta(hours=hours)
    q = (select(ArticleTicker.symbol_id, NewsArticle.id, NewsArticle.title, NewsArticle.first_seen_at, NewsArticle.publisher)
         .join(NewsArticle, NewsArticle.id == ArticleTicker.article_id)
         .where(NewsArticle.first_seen_at >= since, NewsArticle.first_seen_at <= now))
    if demo is not None:
        q = q.where(NewsArticle.is_demo.is_(demo))
    if symbol_id is not None:
        q = q.where(ArticleTicker.symbol_id == symbol_id)
    rows = db.execute(q).all()
    if not rows:
        return []
    ids = list({r[1] for r in rows})
    conf: dict[int, tuple[float, str]] = {}
    for aid, c, status in db.execute(select(CredibilityAssessment.article_id, CredibilityAssessment.aggregate_confidence,
                                            CredibilityAssessment.status).where(CredibilityAssessment.article_id.in_(ids))
                                     .order_by(CredibilityAssessment.as_of, CredibilityAssessment.id)):
        conf[aid] = (c, status)  # last wins = latest assessment
    pol = {aid: p for aid, p in db.execute(select(SentimentAssessment.article_id, SentimentAssessment.polarity)
                                            .where(SentimentAssessment.article_id.in_(ids)))}
    by_sym: dict[int, list[Any]] = {}
    for sid, aid, title, seen, pub in rows:
        by_sym.setdefault(sid, []).append((aid, title, seen, pub))
    out = []
    for sid, items in by_sym.items():
        low = [it for it in items if it[0] in conf and conf[it[0]][0] < theta]
        if len(low) < min_items:
            continue
        sym = db.get(Symbol, sid)
        low.sort(key=lambda it: it[2])
        positive = sum(1 for it in low if pol.get(it[0], 0) > 0.1)
        out.append({
            "symbol_id": sid, "ticker": sym.ticker if sym else "?", "name": sym.name if sym else "", "is_demo": bool(sym and sym.is_demo),
            "market_cap_bucket": sym.market_cap_bucket if sym else None,
            "low_credibility_items": len(low), "total_items": len(items),
            "share_low": round(len(low) / len(items), 3),
            "mean_credibility": round(sum(conf[it[0]][0] for it in low) / len(low), 3),
            "positive_tone_share": round(positive / len(low), 3),
            "distinct_publishers": len({it[3] for it in low}),
            "first_seen": low[0][2].isoformat(), "last_seen": low[-1][2].isoformat(),
            "pump_signature": positive / len(low) >= 0.6,
            "items": [{"article_id": it[0], "title": it[1][:200], "publisher": it[3], "first_seen_at": it[2].isoformat(),
                       "credibility": round(conf[it[0]][0], 3), "status": conf[it[0]][1]} for it in low[-8:]],
        })
    out.sort(key=lambda c: (-c["low_credibility_items"], c["mean_credibility"]))
    return out
