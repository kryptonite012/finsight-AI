"""Paper (simulated) portfolio accounting. Orders are SIMULATED and never sent to any broker.

Fill model:
  * Reference price = the most recent price *already observed* by the system (never a price from the future):
    the latest intraday quote when it is newer than the last stored daily close, otherwise that close.
    Demo portfolios always use synthetic closes. The price basis (source, timestamp) is stored on every trade.
  * MARKET orders fill immediately at the reference price adjusted by slippage.
  * LIMIT orders fill when the reference price reaches the limit (BUY at or below, SELL at or above); the fill
    price never crosses the limit. Non-marketable limits rest as ``open`` until filled or cancelled.
  * SL (stop-loss market) orders trigger when the price crosses the trigger (SELL at or below, BUY at or above)
    and then fill like a market order.
  * Resting orders are only evaluated against quotes observed *after* the order was placed.
Quotes may be delayed, so simulated fills can differ from what a real order would get — this is disclosed.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.base import utcnow
from app.models import (
    Holding,
    LiveQuote,
    MarketPrice,
    Portfolio,
    PortfolioValuation,
    SimulatedOrder,
    Symbol,
    Trade,
)
from app.services.portfolio.costs import compute_charges

SLIPPAGE_BPS = 5.0


class OrderRejected(AppError):
    status_code = 422
    code = "order_rejected"


def latest_price(db: Session, symbol: Symbol, as_of: date | None = None, *, with_time: bool = False) -> Any:
    """(price, date, basis[, observed_at]) of the latest price already observed, or None.

    With ``as_of`` (backtests / historical valuation) only stored daily closes up to that date are used.
    """
    q = select(MarketPrice).where(MarketPrice.symbol_id == symbol.id, MarketPrice.close.is_not(None))
    if as_of:
        q = q.where(MarketPrice.trade_date <= as_of)
    mp = db.scalar(q.order_by(MarketPrice.trade_date.desc()).limit(1))
    out: tuple[float, date, str, datetime | None] | None = None
    if mp is not None and mp.close is not None:
        basis = "synthetic DEMO close" if mp.is_demo else f"end-of-day close from {mp.provider}"
        out = (float(mp.close), mp.trade_date, basis, None)
    if as_of is None and not symbol.is_demo:
        lq = db.scalar(select(LiveQuote).where(LiveQuote.symbol_id == symbol.id))
        if lq is not None:
            from app.services.market_data.session import IST

            qd = lq.as_of.astimezone(IST).date()
            if out is None or qd >= out[1]:
                basis = (f"official close ({lq.source})" if lq.kind == "eod" else
                         f"intraday quote at {lq.as_of.astimezone(IST).strftime('%H:%M')} IST ({lq.source}, may be delayed)")
                out = (float(lq.price), qd, basis, lq.as_of)
    if out is None:
        return None
    return out if with_time else out[:3]


def _check_symbol(portfolio: Portfolio, symbol: Symbol) -> None:
    if portfolio.data_mode == "demo" and not symbol.is_demo:
        raise OrderRejected("Demo portfolios can only trade synthetic DEMO symbols (no mixing of synthetic and real data)")
    if portfolio.data_mode == "real" and symbol.is_demo:
        raise OrderRejected("Real-data portfolios cannot trade synthetic DEMO symbols")
    if symbol.exchange.startswith("USER-") and symbol.exchange != f"USER-{portfolio.user_id}":
        raise OrderRejected("Symbol not accessible")
    if symbol.asset_type != "equity":
        raise OrderRejected("Only equities can be traded (indices are benchmarks)")


ORDER_TYPES = ("MARKET", "LIMIT", "SL")


def place_order(db: Session, portfolio: Portfolio, symbol: Symbol, side: str, quantity: int, *, source: str = "manual",
                note: str = "", order_type: str = "MARKET", limit_price: float | None = None,
                trigger_price: float | None = None) -> SimulatedOrder:
    side = side.upper()
    order_type = (order_type or "MARKET").upper()
    now = utcnow()
    order = SimulatedOrder(portfolio_id=portfolio.id, symbol_id=symbol.id, side=side, quantity=int(quantity), status="rejected",
                           decision_at=now, source=source, note=note[:500], order_type=order_type,
                           limit_price=limit_price if order_type == "LIMIT" else None,
                           trigger_price=trigger_price if order_type == "SL" else None)
    db.add(order)

    def reject(reason: str) -> SimulatedOrder:
        order.reject_reason = reason
        order.closed_at = now
        db.flush()
        return order

    if side not in ("BUY", "SELL"):
        return reject("side must be BUY or SELL")
    if order_type not in ORDER_TYPES:
        return reject(f"order type must be one of {', '.join(ORDER_TYPES)}")
    if quantity <= 0 or quantity != int(quantity):
        return reject("quantity must be a positive whole number of shares")
    if order_type == "LIMIT" and not (limit_price and limit_price > 0):
        return reject("a LIMIT order needs a positive limit price")
    if order_type == "SL" and not (trigger_price and trigger_price > 0):
        return reject("a stop-loss order needs a positive trigger price")
    try:
        _check_symbol(portfolio, symbol)
    except OrderRejected as e:
        return reject(e.message)
    px = latest_price(db, symbol)
    if px is None:
        return reject("no available price for this symbol")
    ref, pdate, basis = px
    if side == "SELL":
        holding = db.scalar(select(Holding).where(Holding.portfolio_id == portfolio.id, Holding.symbol_id == symbol.id))
        if holding is None or holding.quantity < quantity:
            return reject(f"cannot sell {quantity}; holding {holding.quantity if holding else 0} (short selling is disabled)")
    if order_type != "MARKET" and not _triggered(order, ref):
        order.status = "open"
        order.price_date = pdate
        db.flush()
        return order
    return _execute(db, portfolio, symbol, order, ref, pdate, basis)


def _triggered(order: SimulatedOrder, price: float) -> bool:
    if order.order_type == "LIMIT":
        return price <= order.limit_price if order.side == "BUY" else price >= order.limit_price  # type: ignore[operator]
    if order.order_type == "SL":
        return price >= order.trigger_price if order.side == "BUY" else price <= order.trigger_price  # type: ignore[operator]
    return True


def _execute(db: Session, portfolio: Portfolio, symbol: Symbol, order: SimulatedOrder, ref: float, pdate: date,
             basis: str) -> SimulatedOrder:
    now = utcnow()
    side, quantity = order.side, order.quantity
    order.price_date = pdate

    def reject(reason: str) -> SimulatedOrder:
        order.status = "rejected"
        order.reject_reason = reason
        order.closed_at = now
        db.flush()
        return order

    holding = db.scalar(select(Holding).where(Holding.portfolio_id == portfolio.id, Holding.symbol_id == symbol.id))
    exec_px = ref * (1 + SLIPPAGE_BPS / 1e4) if side == "BUY" else ref * (1 - SLIPPAGE_BPS / 1e4)
    if order.order_type == "LIMIT" and order.limit_price:
        exec_px = min(exec_px, order.limit_price) if side == "BUY" else max(exec_px, order.limit_price)
    gross = exec_px * quantity
    ch = compute_charges(side, gross, pdate, portfolio.cost_schedule)
    realized = 0.0
    if side == "BUY":
        total = gross + ch.total
        if total > portfolio.cash + 1e-6:
            return reject(f"insufficient cash: need {total:,.2f}, available {portfolio.cash:,.2f} (no leverage)")
        port_value = portfolio.cash + _holding_value(db, portfolio)
        new_qty = (holding.quantity if holding else 0) + quantity
        if port_value > 0 and new_qty * ref / port_value > portfolio.max_position_weight + 1e-9:
            return reject(f"position would exceed max position weight {portfolio.max_position_weight:.0%}")
        if (portfolio.cash - total) < portfolio.cash_reserve * port_value - 1e-6:
            return reject(f"order would breach the {portfolio.cash_reserve:.0%} cash reserve")
        portfolio.cash -= total
        if holding is None:
            holding = Holding(portfolio_id=portfolio.id, symbol_id=symbol.id, quantity=quantity, avg_cost=total / quantity)
            db.add(holding)
        else:
            holding.avg_cost = (holding.avg_cost * holding.quantity + total) / (holding.quantity + quantity)
            holding.quantity += quantity
        cash_flow = -total
    else:
        if holding is None or holding.quantity < quantity:
            return reject(f"cannot sell {quantity}; holding {holding.quantity if holding else 0} (short selling is disabled)")
        proceeds = gross - ch.total
        realized = proceeds - holding.avg_cost * quantity
        portfolio.cash += proceeds
        portfolio.realized_pnl += realized
        holding.quantity -= quantity
        if holding.quantity == 0:
            db.delete(holding)
        cash_flow = proceeds
    portfolio.total_costs += ch.total
    order.status = "filled"
    order.closed_at = now
    db.flush()
    kind = (f"LIMIT {order.limit_price:g} · " if order.order_type == "LIMIT" else
            f"SL trigger {order.trigger_price:g} · " if order.order_type == "SL" else "")
    db.add(Trade(portfolio_id=portfolio.id, order_id=order.id, symbol_id=symbol.id, side=side, quantity=quantity, price=round(exec_px, 4),
                 reference_price=ref, price_basis=f"{kind}{basis} of {pdate.isoformat()} + {SLIPPAGE_BPS:g} bps slippage"[:160],
                 gross_value=round(gross, 2), charges=ch.as_dict(), total_charges=ch.total, net_cash_flow=round(cash_flow, 2),
                 realized_pnl=round(realized, 2), cost_schedule_version=ch.schedule_version, executed_at=now))
    if portfolio.cash < -1e-6:
        raise RuntimeError("accounting invariant violated: negative cash")
    db.flush()
    snapshot(db, portfolio, note=f"{side} {quantity} {symbol.ticker}")
    return order


def cancel_order(db: Session, order: SimulatedOrder) -> SimulatedOrder:
    if order.status != "open":
        raise OrderRejected(f"only open orders can be cancelled (this one is {order.status})")
    order.status = "cancelled"
    order.closed_at = utcnow()
    db.flush()
    return order


def evaluate_open_orders(db: Session, portfolio_id: int | None = None) -> int:
    """Fill resting LIMIT / SL orders whose condition is met by a price observed after the order was placed."""
    q = select(SimulatedOrder).where(SimulatedOrder.status == "open")
    if portfolio_id is not None:
        q = q.where(SimulatedOrder.portfolio_id == portfolio_id)
    filled = 0
    for o in db.scalars(q.order_by(SimulatedOrder.id)).all():
        sym = db.get(Symbol, o.symbol_id)
        p = db.get(Portfolio, o.portfolio_id)
        if sym is None or p is None:
            continue
        px = latest_price(db, sym, with_time=True)
        if px is None:
            continue
        ref, pdate, basis, observed = px
        if observed is None or observed <= o.decision_at or not _triggered(o, ref):
            continue
        _execute(db, p, sym, o, ref, pdate, basis)
        filled += o.status == "filled"
    return filled


def _holding_value(db: Session, portfolio: Portfolio) -> float:
    total = 0.0
    for h in db.scalars(select(Holding).where(Holding.portfolio_id == portfolio.id)):
        sym = db.get(Symbol, h.symbol_id)
        px = latest_price(db, sym) if sym else None
        total += h.quantity * (px[0] if px else h.avg_cost)
    return total


def valuation(db: Session, portfolio: Portfolio) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    hv = 0.0
    latest_date = None
    for h in db.scalars(select(Holding).where(Holding.portfolio_id == portfolio.id)):
        sym = db.get(Symbol, h.symbol_id)
        px = latest_price(db, sym) if sym else None
        price = px[0] if px else None
        mv = h.quantity * price if price is not None else None
        hv += mv or 0.0
        latest_date = max(latest_date, px[1]) if latest_date and px else (px[1] if px else latest_date)
        rows.append({"symbol_id": h.symbol_id, "ticker": sym.ticker if sym else "?", "name": sym.name if sym else "", "quantity": h.quantity,
                     "avg_cost": round(h.avg_cost, 4), "price": price, "price_date": px[1].isoformat() if px else None,
                     "market_value": None if mv is None else round(mv, 2),
                     "unrealized_pnl": None if mv is None else round(mv - h.avg_cost * h.quantity, 2), "is_demo": bool(sym and sym.is_demo)})
    total = portfolio.cash + hv
    for r in rows:
        r["weight"] = round((r["market_value"] or 0) / total, 5) if total > 0 else 0.0
    unreal = sum(r["unrealized_pnl"] or 0 for r in rows)
    return {"cash": round(portfolio.cash, 2), "holdings_value": round(hv, 2), "total_value": round(total, 2),
            "initial_capital": portfolio.initial_capital, "total_return": total / portfolio.initial_capital - 1 if portfolio.initial_capital else None,
            "realized_pnl": round(portfolio.realized_pnl, 2), "unrealized_pnl": round(unreal, 2), "total_costs": round(portfolio.total_costs, 2),
            "cash_weight": round(portfolio.cash / total, 5) if total > 0 else 1.0, "exposure": round(hv / total, 5) if total > 0 else 0.0,
            "holdings": sorted(rows, key=lambda r: -(r["market_value"] or 0)), "price_date": latest_date.isoformat() if latest_date else None}


def snapshot(db: Session, portfolio: Portfolio, note: str = "") -> PortfolioValuation:
    v = valuation(db, portfolio)
    bench = None
    if portfolio.benchmark_symbol_id:
        b = db.get(Symbol, portfolio.benchmark_symbol_id)
        px = latest_price(db, b) if b else None
        bench = px[0] if px else None
    pv = PortfolioValuation(portfolio_id=portfolio.id, valued_at=utcnow(), price_date=date.fromisoformat(v["price_date"]) if v["price_date"] else None,
                            cash=v["cash"], holdings_value=v["holdings_value"], total_value=v["total_value"], benchmark_value=bench, note=note[:200])
    db.add(pv)
    db.flush()
    return pv


def rebalance_to_weights(db: Session, portfolio: Portfolio, weights: dict[int, float], *, source: str = "rebalance", note: str = "") -> list[SimulatedOrder]:
    """Move toward target weights (symbol_id -> weight, remainder cash). Sells first, then buys within cash."""
    if any(w < 0 for w in weights.values()) or sum(weights.values()) > 1 + 1e-6:
        raise OrderRejected("weights must be long-only and sum to at most 1")
    v = valuation(db, portfolio)
    total = v["total_value"]
    current = {h["symbol_id"]: h for h in v["holdings"]}
    orders: list[SimulatedOrder] = []
    plan = []
    for sid in set(current) | set(weights):
        sym = db.get(Symbol, sid)
        if sym is None:
            continue
        px = latest_price(db, sym)
        if px is None:
            continue
        target_qty = math.floor(weights.get(sid, 0.0) * total / (px[0] * (1 + 0.0025)))
        delta = target_qty - (current[sid]["quantity"] if sid in current else 0)
        if delta != 0:
            plan.append((delta, sym))
    for delta, sym in sorted(plan, key=lambda x: x[0]):
        orders.append(place_order(db, portfolio, sym, "SELL" if delta < 0 else "BUY", abs(delta), source=source, note=note))
    return orders


def reset_portfolio(db: Session, portfolio: Portfolio) -> None:
    for model in (Trade, SimulatedOrder, Holding, PortfolioValuation):
        db.execute(delete(model).where(model.portfolio_id == portfolio.id))
    portfolio.cash = portfolio.initial_capital
    portfolio.realized_pnl = 0.0
    portfolio.total_costs = 0.0
    portfolio.reset_count += 1
    db.flush()
    snapshot(db, portfolio, note="reset")


def backvalued_history(db: Session, portfolio: Portfolio, days: int = 180) -> list[dict[str, Any]]:
    """Hypothetical: current holdings + current cash marked to past closes (labelled as hypothetical in the UI)."""
    hs = list(db.scalars(select(Holding).where(Holding.portfolio_id == portfolio.id)))
    if not hs:
        return []
    series: dict[date, float] = {}
    counts: dict[date, int] = {}
    for h in hs:
        rows = db.execute(select(MarketPrice.trade_date, MarketPrice.close).where(MarketPrice.symbol_id == h.symbol_id)
                          .order_by(MarketPrice.trade_date.desc()).limit(days)).all()
        for d, c in rows:
            if c is not None:
                series[d] = series.get(d, portfolio.cash) + h.quantity * c
                counts[d] = counts.get(d, 0) + 1
    series = {d: v for d, v in series.items() if counts[d] == len(hs)}
    return [{"date": d.isoformat(), "value": round(v, 2)} for d, v in sorted(series.items())]


def now_utc() -> datetime:
    return datetime.now(UTC)
