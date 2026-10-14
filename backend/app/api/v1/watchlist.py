from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DB, CurrentUser, owned
from app.api.v1.market import _quote, get_symbol, refresh_live, symbol_out
from app.core.errors import Conflict, NotFound
from app.core.events import audit
from app.models import (
    ArticleTicker,
    CredibilityAssessment,
    MarketPrice,
    NewsArticle,
    SentimentAssessment,
    Symbol,
    Watchlist,
    WatchlistItem,
)

router = APIRouter(prefix="/watchlists", tags=["watchlist"])


class WatchlistIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ItemIn(BaseModel):
    symbol_id: int
    note: str = Field(default="", max_length=500)


@router.get("")
def list_watchlists(db: DB, user: CurrentUser) -> list[dict]:
    wls = db.scalars(select(Watchlist).where(Watchlist.user_id == user.id).order_by(Watchlist.id)).all()
    return [{"id": w.id, "name": w.name, "count": len(w.items), "created_at": w.created_at.isoformat()} for w in wls]


@router.post("", status_code=201)
def create_watchlist(body: WatchlistIn, db: DB, user: CurrentUser) -> dict:
    if db.scalar(select(Watchlist.id).where(Watchlist.user_id == user.id, Watchlist.name == body.name.strip())):
        raise Conflict("A watchlist with this name already exists")
    w = Watchlist(user_id=user.id, name=body.name.strip())
    db.add(w)
    db.flush()
    audit(db, "watchlist.create", user_id=user.id, resource_type="watchlist", resource_id=w.id)
    db.commit()
    return {"id": w.id, "name": w.name, "count": 0}


@router.delete("/{wid}", status_code=204)
def delete_watchlist(wid: int, db: DB, user: CurrentUser) -> None:
    w = owned(db.get(Watchlist, wid), user, "watchlist")
    db.delete(w)
    audit(db, "watchlist.delete", user_id=user.id, resource_type="watchlist", resource_id=wid)
    db.commit()


@router.post("/{wid}/items", status_code=201)
def add_item(wid: int, body: ItemIn, db: DB, user: CurrentUser) -> dict:
    w = owned(db.get(Watchlist, wid), user, "watchlist")
    s = get_symbol(db, user, body.symbol_id)
    if db.scalar(select(WatchlistItem.id).where(WatchlistItem.watchlist_id == w.id, WatchlistItem.symbol_id == s.id)):
        raise Conflict(f"{s.ticker} is already in this watchlist")
    it = WatchlistItem(watchlist_id=w.id, symbol_id=s.id, note=body.note)
    db.add(it)
    db.commit()
    return {"id": it.id, "symbol": symbol_out(s)}


@router.delete("/{wid}/items/{item_id}", status_code=204)
def remove_item(wid: int, item_id: int, db: DB, user: CurrentUser) -> None:
    w = owned(db.get(Watchlist, wid), user, "watchlist")
    it = db.get(WatchlistItem, item_id)
    if it is None or it.watchlist_id != w.id:
        raise NotFound("item not found")
    db.delete(it)
    db.commit()


@router.get("/{wid}/overview")
def overview(wid: int, db: DB, user: CurrentUser) -> dict:
    w = owned(db.get(Watchlist, wid), user, "watchlist")
    refresh_live(db, [s for it in w.items if (s := db.get(Symbol, it.symbol_id)) is not None])
    rows = []
    for it in w.items:
        s = get_symbol(db, user, it.symbol_id)
        q = _quote(db, s)
        spark = [c for (c,) in db.execute(select(MarketPrice.close).where(MarketPrice.symbol_id == s.id)
                                           .order_by(MarketPrice.trade_date.desc()).limit(30)).all()][::-1]
        latest = db.execute(select(NewsArticle.id, NewsArticle.title, NewsArticle.first_seen_at)
                            .join(ArticleTicker, ArticleTicker.article_id == NewsArticle.id)
                            .where(ArticleTicker.symbol_id == s.id).order_by(NewsArticle.first_seen_at.desc()).limit(1)).first()
        cred = sent = None
        if latest:
            ca = db.scalar(select(CredibilityAssessment).where(CredibilityAssessment.article_id == latest.id).order_by(CredibilityAssessment.id.desc()).limit(1))
            sa = db.scalar(select(SentimentAssessment).where(SentimentAssessment.article_id == latest.id).order_by(SentimentAssessment.id.desc()).limit(1))
            cred = ca.status if ca else None
            sent = {"label": sa.label, "polarity": round(sa.polarity, 3)} if sa else None
        rows.append({"item_id": it.id, "note": it.note, "quote": q, "sparkline": [round(c, 4) for c in spark if c is not None],
                     "latest_news": {"id": latest.id, "title": latest.title, "first_seen_at": latest.first_seen_at.isoformat()} if latest else None,
                     "credibility_status": cred, "sentiment": sent})
    return {"id": w.id, "name": w.name, "items": rows}
