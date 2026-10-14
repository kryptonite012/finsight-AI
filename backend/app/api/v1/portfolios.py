from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DB, CurrentUser, Page, owned
from app.api.v1.auth import ensure_preferences
from app.api.v1.market import get_symbol
from app.core.errors import AppError, Conflict, NotFound
from app.core.events import audit
from app.models import (
    ArticleTicker,
    CredibilityAssessment,
    Holding,
    NewsArticle,
    Portfolio,
    PortfolioDecision,
    PortfolioValuation,
    SimulatedOrder,
    Symbol,
    Trade,
)
from app.services.portfolio import paper
from app.services.portfolio.costs import compute_charges, list_schedules, load_schedules
from app.services.portfolio.recommend import generate

router = APIRouter(tags=["portfolio"])
SIMULATED = "SIMULATED — paper trading only, no broker connectivity"


class PortfolioIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    initial_capital: float = Field(1_000_000, gt=1000, le=1e11)
    data_mode: Literal["demo", "real"] = "demo"
    cost_schedule: str = Field("in_equity_delivery", max_length=60)
    max_position_weight: float = Field(0.25, gt=0, le=1)
    cash_reserve: float = Field(0.0, ge=0, lt=1)
    benchmark_symbol_id: int | None = None


class PortfolioPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    description: str | None = Field(None, max_length=500)
    max_position_weight: float | None = Field(None, gt=0, le=1)
    cash_reserve: float | None = Field(None, ge=0, lt=1)
    cost_schedule: str | None = Field(None, max_length=60)


def p_out(db: DB, p: Portfolio, with_valuation: bool = True) -> dict:
    out = {"id": p.id, "name": p.name, "description": p.description, "initial_capital": p.initial_capital, "cash": round(p.cash, 2),
           "data_mode": p.data_mode, "cost_schedule": p.cost_schedule, "max_position_weight": p.max_position_weight,
           "cash_reserve": p.cash_reserve, "benchmark_symbol_id": p.benchmark_symbol_id, "reset_count": p.reset_count,
           "created_at": p.created_at.isoformat(), "label": SIMULATED}
    if with_valuation:
        out["valuation"] = paper.valuation(db, p)
    return out


def get_p(db: DB, user, pid: int) -> Portfolio:  # type: ignore[no-untyped-def]
    return owned(db.get(Portfolio, pid), user, "portfolio")


@router.get("/portfolios")
def list_portfolios(db: DB, user: CurrentUser) -> list[dict]:
    ps = list(db.scalars(select(Portfolio).where(Portfolio.user_id == user.id).order_by(Portfolio.id)))
    for p in ps:
        _live(db, p)
    return [p_out(db, p) for p in ps]


@router.post("/portfolios", status_code=201)
def create_portfolio(body: PortfolioIn, db: DB, user: CurrentUser) -> dict:
    if body.cost_schedule not in load_schedules() or body.cost_schedule.startswith("__"):
        raise AppError(f"Unknown cost schedule '{body.cost_schedule}'", status_code=422, code="validation_error")
    if db.scalar(select(Portfolio.id).where(Portfolio.user_id == user.id, Portfolio.name == body.name.strip())):
        raise Conflict("A portfolio with this name already exists")
    bench = body.benchmark_symbol_id
    if bench is None:
        bench = db.scalar(select(Symbol.id).where(Symbol.asset_type == "index", Symbol.is_demo.is_(body.data_mode == "demo")).limit(1))
    else:
        b = get_symbol(db, user, bench)
        if b.asset_type != "index":
            raise AppError("benchmark must be an index symbol", status_code=422, code="validation_error")
    p = Portfolio(user_id=user.id, name=body.name.strip(), description=body.description, initial_capital=body.initial_capital, cash=body.initial_capital,
                  data_mode=body.data_mode, cost_schedule=body.cost_schedule, max_position_weight=body.max_position_weight,
                  cash_reserve=body.cash_reserve, benchmark_symbol_id=bench)
    db.add(p)
    db.flush()
    paper.snapshot(db, p, note="created")
    audit(db, "portfolio.create", user_id=user.id, resource_type="portfolio", resource_id=p.id, details={"capital": p.initial_capital})
    db.commit()
    return p_out(db, p)


@router.get("/portfolios/cost-schedules")
def cost_schedules(_: CurrentUser) -> list[dict]:
    return list_schedules()


@router.get("/portfolios/{pid}")
def get_portfolio(pid: int, db: DB, user: CurrentUser) -> dict:
    p = get_p(db, user, pid)
    _live(db, p)
    return p_out(db, p)


@router.patch("/portfolios/{pid}")
def patch_portfolio(pid: int, body: PortfolioPatch, db: DB, user: CurrentUser) -> dict:
    p = get_p(db, user, pid)
    data = body.model_dump(exclude_unset=True)
    if "cost_schedule" in data and (data["cost_schedule"] not in load_schedules() or data["cost_schedule"].startswith("__")):
        raise AppError("Unknown cost schedule", status_code=422, code="validation_error")
    for k, v in data.items():
        setattr(p, k, v)
    audit(db, "portfolio.update", user_id=user.id, resource_type="portfolio", resource_id=pid, details=data)
    db.commit()
    return p_out(db, p)


@router.delete("/portfolios/{pid}", status_code=204)
def delete_portfolio(pid: int, db: DB, user: CurrentUser) -> None:
    p = get_p(db, user, pid)
    db.delete(p)
    audit(db, "portfolio.delete", user_id=user.id, resource_type="portfolio", resource_id=pid)
    db.commit()


@router.get("/portfolios/{pid}/holdings")
def holdings(pid: int, db: DB, user: CurrentUser) -> dict:
    p = get_p(db, user, pid)
    _live(db, p)
    return paper.valuation(db, p)


class OrderIn(BaseModel):
    symbol_id: int
    side: Literal["BUY", "SELL"]
    quantity: int = Field(gt=0, le=10_000_000)
    order_type: Literal["MARKET", "LIMIT", "SL"] = "MARKET"
    limit_price: float | None = Field(None, gt=0, le=1e7)
    trigger_price: float | None = Field(None, gt=0, le=1e7)
    note: str = Field(default="", max_length=500)


def _live(db: DB, p: Portfolio) -> None:
    """Refresh quotes of held / pending symbols and fill resting orders before reporting a real-data portfolio."""
    if p.data_mode != "real":
        return
    from app.api.v1.market import refresh_live

    ids = {h.symbol_id for h in db.scalars(select(Holding).where(Holding.portfolio_id == p.id))}
    ids |= set(db.scalars(select(SimulatedOrder.symbol_id).where(SimulatedOrder.portfolio_id == p.id, SimulatedOrder.status == "open")))
    if ids:
        refresh_live(db, list(db.scalars(select(Symbol).where(Symbol.id.in_(ids)))))
    if paper.evaluate_open_orders(db, p.id):
        db.commit()


def order_out(db: DB, o: SimulatedOrder) -> dict:
    t = db.scalar(select(Trade).where(Trade.order_id == o.id))
    s = db.get(Symbol, o.symbol_id)
    return {"id": o.id, "ticker": s.ticker if s else "?", "symbol_id": o.symbol_id, "side": o.side, "quantity": o.quantity, "status": o.status,
            "order_type": o.order_type, "limit_price": o.limit_price, "trigger_price": o.trigger_price,
            "closed_at": o.closed_at.isoformat() if o.closed_at else None,
            "reject_reason": o.reject_reason, "source": o.source, "note": o.note, "decision_at": o.decision_at.isoformat(),
            "price_date": o.price_date.isoformat() if o.price_date else None, "simulated": True,
            "trade": None if t is None else {"price": t.price, "reference_price": t.reference_price, "price_basis": t.price_basis,
                                             "gross_value": t.gross_value, "charges": t.charges, "total_charges": t.total_charges,
                                             "net_cash_flow": t.net_cash_flow, "realized_pnl": t.realized_pnl,
                                             "cost_schedule_version": t.cost_schedule_version, "executed_at": t.executed_at.isoformat()}}


@router.post("/portfolios/{pid}/orders", status_code=201)
def place(pid: int, body: OrderIn, db: DB, user: CurrentUser) -> dict:
    p = get_p(db, user, pid)
    s = get_symbol(db, user, body.symbol_id)
    if p.data_mode == "real":
        from app.api.v1.market import refresh_live

        refresh_live(db, [s])
    o = paper.place_order(db, p, s, body.side, body.quantity, source="manual", note=body.note, order_type=body.order_type,
                          limit_price=body.limit_price, trigger_price=body.trigger_price)
    audit(db, "portfolio.order", user_id=user.id, resource_type="portfolio", resource_id=pid,
          details={"symbol": s.ticker, "side": body.side, "qty": body.quantity, "type": body.order_type, "status": o.status,
                   "reason": o.reject_reason},
          outcome="failure" if o.status == "rejected" else "success")
    db.commit()
    return order_out(db, o)


@router.post("/portfolios/{pid}/orders/{oid}/cancel")
def cancel(pid: int, oid: int, db: DB, user: CurrentUser) -> dict:
    get_p(db, user, pid)
    o = db.get(SimulatedOrder, oid)
    if o is None or o.portfolio_id != pid:
        raise NotFound("order not found")
    paper.cancel_order(db, o)
    audit(db, "portfolio.order.cancel", user_id=user.id, resource_type="portfolio", resource_id=pid, details={"order_id": oid})
    db.commit()
    return order_out(db, o)


@router.get("/portfolios/{pid}/orders")
def orders(pid: int, db: DB, user: CurrentUser, page: Page = Depends(),
           status: Literal["filled", "rejected", "open", "cancelled"] | None = None) -> dict:
    _live(db, get_p(db, user, pid))
    stmt = select(SimulatedOrder).where(SimulatedOrder.portfolio_id == pid)
    if status:
        stmt = stmt.where(SimulatedOrder.status == status)
    return page.apply(db, stmt.order_by(SimulatedOrder.id.desc()), lambda o: order_out(db, o))


@router.get("/portfolios/{pid}/history")
def history(pid: int, db: DB, user: CurrentUser) -> dict:
    p = get_p(db, user, pid)
    vals = db.scalars(select(PortfolioValuation).where(PortfolioValuation.portfolio_id == pid).order_by(PortfolioValuation.valued_at)).all()
    costs = db.execute(select(Trade.charges).where(Trade.portfolio_id == pid)).scalars().all()
    breakdown: dict[str, float] = {}
    for ch in costs:
        for k, v in ch.items():
            if isinstance(v, int | float) and k != "total":
                breakdown[k] = round(breakdown.get(k, 0.0) + v, 2)
    return {"valuations": [{"at": v.valued_at.isoformat(), "price_date": v.price_date.isoformat() if v.price_date else None, "cash": v.cash,
                            "holdings_value": v.holdings_value, "total_value": v.total_value, "benchmark_value": v.benchmark_value, "note": v.note}
                           for v in vals],
            "hypothetical_backvalued": {"label": "Hypothetical: current holdings and cash marked to past closes (not realised performance)",
                                        "series": paper.backvalued_history(db, p)},
            "cost_breakdown": breakdown, "total_costs": round(p.total_costs, 2), "realized_pnl": round(p.realized_pnl, 2)}


class ResetIn(BaseModel):
    confirm: Literal["RESET"]


@router.post("/portfolios/{pid}/reset")
def reset(pid: int, body: ResetIn, db: DB, user: CurrentUser) -> dict:
    p = get_p(db, user, pid)
    paper.reset_portfolio(db, p)
    audit(db, "portfolio.reset", user_id=user.id, resource_type="portfolio", resource_id=pid)
    db.commit()
    return p_out(db, p)


class RebalanceIn(BaseModel):
    weights: dict[int, float]
    note: str = Field(default="", max_length=300)


@router.post("/portfolios/{pid}/rebalance")
def rebalance(pid: int, body: RebalanceIn, db: DB, user: CurrentUser) -> dict:
    p = get_p(db, user, pid)
    for sid in body.weights:
        get_symbol(db, user, sid)
    os_ = paper.rebalance_to_weights(db, p, body.weights, source="rebalance", note=body.note)
    audit(db, "portfolio.rebalance", user_id=user.id, resource_type="portfolio", resource_id=pid, details={"orders": len(os_)})
    db.commit()
    return {"orders": [order_out(db, o) for o in os_], "portfolio": p_out(db, p)}


@router.get("/portfolios/{pid}/cost-preview")
def cost_preview(pid: int, db: DB, user: CurrentUser, symbol_id: int, side: Literal["BUY", "SELL"], quantity: int = Query(gt=0, le=10_000_000)) -> dict:
    p = get_p(db, user, pid)
    s = get_symbol(db, user, symbol_id)
    if p.data_mode == "real":
        from app.api.v1.market import refresh_live

        refresh_live(db, [s])
    px = paper.latest_price(db, s)
    if px is None:
        raise AppError("No price available", status_code=409, code="no_price")
    exec_px = px[0] * (1 + paper.SLIPPAGE_BPS / 1e4 if side == "BUY" else 1 - paper.SLIPPAGE_BPS / 1e4)
    ch = compute_charges(side, exec_px * quantity, px[1], p.cost_schedule)
    return {"reference_price": px[0], "price_date": px[1].isoformat(), "price_basis": px[2], "execution_price": round(exec_px, 4),
            "gross_value": round(exec_px * quantity, 2), "charges": ch.as_dict(), "slippage_bps": paper.SLIPPAGE_BPS}


# ------------------------------------------------------------------------------- decisions
def decision_out(d: PortfolioDecision, full: bool = False) -> dict:
    out = {"id": d.id, "strategy": d.strategy, "model_name": d.model_name, "model_version": d.model_version, "backtest_id": d.backtest_id,
           "portfolio_id": d.portfolio_id, "decision_at": d.decision_at.isoformat(), "data_cutoff": d.data_cutoff.isoformat(),
           "execution_date": d.execution_date.isoformat() if d.execution_date else None, "gate": d.gate, "turnover": d.turnover,
           "estimated_costs": d.estimated_costs, "rationale": d.rationale, "is_demo": d.is_demo, "executed_weights": d.executed_weights,
           "proposed_weights": d.proposed_weights, "label": "Simulated research output — not investment advice"}
    if full:
        out |= {"previous_weights": d.previous_weights, "gated_weights": d.gated_weights, "constraints_applied": d.constraints_applied,
                "features": d.features, "sentiment": d.sentiment, "explanation": d.explanation, "evidence_article_ids": d.evidence_article_ids}
    return out


@router.get("/decisions")
def list_decisions(db: DB, user: CurrentUser, page: Page = Depends(), backtest_id: int | None = None, portfolio_id: int | None = None,
                   strategy: str | None = Query(None, max_length=60), gated_only: bool = False) -> dict:
    stmt = select(PortfolioDecision).where(PortfolioDecision.user_id == user.id)
    if backtest_id:
        stmt = stmt.where(PortfolioDecision.backtest_id == backtest_id)
    if portfolio_id:
        stmt = stmt.where(PortfolioDecision.portfolio_id == portfolio_id)
    if strategy:
        stmt = stmt.where(PortfolioDecision.strategy == strategy)
    rows = page.apply(db, stmt.order_by(PortfolioDecision.decision_at.desc(), PortfolioDecision.id.desc()), decision_out)
    if gated_only:
        rows["items"] = [r for r in rows["items"] if (r["gate"] or {}).get("multiplier", 1) < 1]
    return rows


@router.get("/decisions/{did}")
def get_decision(did: int, db: DB, user: CurrentUser) -> dict:
    d = owned(db.get(PortfolioDecision, did), user, "decision")
    out = decision_out(d, full=True)
    arts = []
    for aid in d.evidence_article_ids:
        a = db.get(NewsArticle, aid)
        if a is None or (a.uploaded_by and a.uploaded_by != user.id):
            continue
        ca = db.scalar(select(CredibilityAssessment).where(CredibilityAssessment.article_id == aid, CredibilityAssessment.as_of <= d.data_cutoff)
                       .order_by(CredibilityAssessment.as_of.desc()).limit(1))
        tks = [t for (t,) in db.execute(select(Symbol.ticker).join(ArticleTicker, ArticleTicker.symbol_id == Symbol.id).where(ArticleTicker.article_id == aid))]
        arts.append({"id": a.id, "title": a.title, "publisher": a.publisher, "url": a.url, "first_seen_at": a.first_seen_at.isoformat(),
                     "tickers": tks, "status_at_decision": ca.status if ca else None, "evidence_status_at_decision": ca.evidence_status if ca else None,
                     "is_demo": a.is_demo})
    out["evidence_articles"] = arts
    out["trace"] = ["market data <= close of decision day", "news first_seen <= 15:30 IST cutoff", "credibility assessment as_of <= cutoff",
                    "policy proposal", "credibility gate", "constraints", "next-open execution with modelled costs"]
    return out


class GenerateIn(BaseModel):
    portfolio_id: int
    model_version_id: int | None = None


@router.post("/decisions/generate", status_code=201)
def generate_decision(body: GenerateIn, db: DB, user: CurrentUser) -> dict:
    p = get_p(db, user, body.portfolio_id)
    prefs = ensure_preferences(db, user).settings
    try:
        d = generate(db, p, prefs, body.model_version_id)
    except ValueError as e:
        raise AppError(str(e), status_code=422, code="cannot_generate")
    audit(db, "decision.generate", user_id=user.id, resource_type="decision", resource_id=d.id)
    db.commit()
    return get_decision(d.id, db, user)


class ApplyIn(BaseModel):
    confirm: Literal[True]


@router.post("/decisions/{did}/apply")
def apply_decision(did: int, body: ApplyIn, db: DB, user: CurrentUser) -> dict:
    d = owned(db.get(PortfolioDecision, did), user, "decision")
    if d.portfolio_id is None:
        raise AppError("Backtest decisions are historical and cannot be applied", status_code=409, code="not_applicable")
    p = get_p(db, user, d.portfolio_id)
    tick = {s.ticker: s.id for s in db.scalars(select(Symbol).where(Symbol.ticker.in_([k for k in d.executed_weights if k != "CASH"]),
                                                                   Symbol.is_demo.is_(p.data_mode == "demo")))}
    weights = {tick[k]: v for k, v in d.executed_weights.items() if k != "CASH" and k in tick}
    if not weights and sum(v for k, v in d.executed_weights.items() if k != "CASH") > 0:
        raise NotFound("decision symbols not found")
    os_ = paper.rebalance_to_weights(db, p, weights, source="ai_decision", note=f"decision #{did}")
    audit(db, "decision.apply", user_id=user.id, resource_type="decision", resource_id=did, details={"orders": len(os_)})
    db.commit()
    return {"orders": [order_out(db, o) for o in os_], "portfolio": p_out(db, p)}

