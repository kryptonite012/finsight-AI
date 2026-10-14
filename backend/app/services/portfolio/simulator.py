"""Daily-frequency execution simulator.

Timing convention (no look-ahead):
  * A decision for trading day ``t`` is made after the close of ``t`` using information available at the
    decision cutoff (15:30 IST for news; close prices of ``t`` and earlier for market data).
  * Orders execute at the **open of the next trading day** ``t+1`` with configurable slippage.
  * The portfolio is marked to market at the close of each day.

Accounting rules:
  * Long-only, whole shares, no leverage, cash can never become negative.
  * Sells execute before buys; buys are scaled down if cash (after charges) is insufficient.
  * Symbols without a valid open on the execution day are not traded ("no impossible fills").
  * Valuation of a symbol with a missing close uses the last observed close and is flagged as stale.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np

from app.services.portfolio.costs import compute_charges, proportional_cost_rate


@dataclass
class PricePanel:
    """Aligned daily price matrix: rows = trading days, columns = tickers. Prices are adjustment-consistent."""

    dates: list[date]
    tickers: list[str]
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    volume: np.ndarray
    is_demo: bool = False

    def __post_init__(self) -> None:
        n, m = len(self.dates), len(self.tickers)
        for name in ("open", "high", "low", "close", "volume"):
            arr = getattr(self, name)
            if arr.shape != (n, m):
                raise ValueError(f"{name} has shape {arr.shape}, expected {(n, m)}")
        # last observed close for stale valuation
        self.close_ffill = self.close.copy()
        for j in range(m):
            last = np.nan
            for i in range(n):
                if np.isnan(self.close_ffill[i, j]):
                    self.close_ffill[i, j] = last
                else:
                    last = self.close_ffill[i, j]

    def index_of(self, d: date) -> int:
        return self.dates.index(d)

    def slice(self, start: int, end: int) -> PricePanel:
        return PricePanel(
            self.dates[start:end], list(self.tickers), self.open[start:end], self.high[start:end],
            self.low[start:end], self.close[start:end], self.volume[start:end], self.is_demo,
        )


@dataclass
class TradeRecord:
    decision_date: date
    execution_date: date
    ticker: str
    side: str
    quantity: int
    price: float
    reference_price: float
    gross_value: float
    charges: dict[str, Any]
    total_charges: float


@dataclass
class RebalanceResult:
    trades: list[TradeRecord] = field(default_factory=list)
    total_costs: float = 0.0
    turnover: float = 0.0
    skipped: list[dict[str, Any]] = field(default_factory=list)


class ExecutionSimulator:
    def __init__(
        self,
        panel: PricePanel,
        initial_capital: float,
        cost_schedule: str = "in_equity_delivery",
        slippage_bps: float = 5.0,
        cost_multiplier: float = 1.0,
        min_trade_fraction: float = 0.001,
        record_trades: bool = True,
        spread_bps: float = 0.0,
        impact_eta: float = 0.0,
    ) -> None:
        """Execution costs follow paper Eq. 17: statutory charges (cost schedule) + half the quoted spread
        (``spread_bps`` round trip) + square-root market impact ``impact_eta * sqrt(traded value / ADV)``
        on top of ``slippage_bps``. ADV is the mean close x volume over the 20 sessions before the decision."""
        if initial_capital <= 0:
            raise ValueError("initial_capital must be positive")
        self.panel = panel
        self.initial_capital = float(initial_capital)
        self.cost_schedule = cost_schedule
        self.slippage = slippage_bps / 10_000.0
        self.cost_multiplier = cost_multiplier
        self.half_spread = spread_bps / 2 / 10_000.0
        self.impact_eta = impact_eta
        self.min_trade_fraction = min_trade_fraction
        self.record_trades = record_trades
        self.reset()

    def reset(self) -> None:
        self.shares = np.zeros(len(self.panel.tickers), dtype=np.int64)
        self.cash = self.initial_capital
        self.total_costs = 0.0
        self.n_trades = 0
        self.peak_value = self.initial_capital
        self.trade_log: list[TradeRecord] = []

    # ------------------------------------------------------------------ valuation
    def value_at_close(self, i: int) -> tuple[float, list[str]]:
        px = self.panel.close_ffill[i]
        stale = [
            self.panel.tickers[j]
            for j in np.nonzero(self.shares)[0]
            if np.isnan(self.panel.close[i, j])
        ]
        holdings = float(np.nansum(self.shares * np.nan_to_num(px, nan=0.0)))
        return self.cash + holdings, stale

    def weights_at_close(self, i: int) -> np.ndarray:
        value, _ = self.value_at_close(i)
        px = np.nan_to_num(self.panel.close_ffill[i], nan=0.0)
        if value <= 0:
            return np.zeros(len(self.panel.tickers))
        return self.shares * px / value

    # ------------------------------------------------------------------ execution
    def rebalance(self, decision_idx: int, target_weights: np.ndarray) -> RebalanceResult:
        """Trade at the open of ``decision_idx + 1`` toward ``target_weights`` (asset weights; remainder is cash)."""
        exec_idx = decision_idx + 1
        res = RebalanceResult()
        if exec_idx >= len(self.panel.dates):
            res.skipped.append({"reason": "no next trading day available for execution"})
            return res
        tw = np.asarray(target_weights, dtype=float)
        if tw.shape != self.shares.shape:
            raise ValueError("target weight vector has wrong length")
        if np.any(tw < -1e-9) or tw.sum() > 1 + 1e-6:
            raise ValueError("target weights must be long-only and sum to at most 1")
        tw = np.clip(tw, 0.0, 1.0)

        exec_date = self.panel.dates[exec_idx]
        dec_date = self.panel.dates[decision_idx]
        opens = self.panel.open[exec_idx]
        ref_value_px = np.where(np.isnan(opens), self.panel.close_ffill[decision_idx], opens)
        ref_value_px = np.nan_to_num(ref_value_px, nan=0.0)
        port_value = self.cash + float(np.sum(self.shares * ref_value_px))
        if port_value <= 0:
            res.skipped.append({"reason": "non-positive portfolio value"})
            return res

        current_val = self.shares * ref_value_px
        target_val = tw * port_value
        delta = target_val - current_val
        min_trade = self.min_trade_fraction * port_value
        buy_rate = proportional_cost_rate("BUY", exec_date, self.cost_schedule) * self.cost_multiplier
        traded_value = 0.0
        adv = self._adv(decision_idx) if self.impact_eta > 0 else None

        def friction(j: int, value: float) -> float:
            """Per-unit price concession: slippage + half spread + sqrt impact (Eq. 17)."""
            f = self.slippage + self.half_spread
            if adv is not None and adv[j] > 0 and value > 0:
                f += self.impact_eta * math.sqrt(value / adv[j])
            return min(f, 0.2)

        # ---- sells first
        for j in np.argsort(delta):
            if delta[j] >= 0:
                break
            tk = self.panel.tickers[j]
            px = opens[j]
            if np.isnan(px) or px <= 0:
                res.skipped.append({"ticker": tk, "reason": "no valid open price on execution day; position held"})
                continue
            if -delta[j] < min_trade and tw[j] > 0:
                continue
            qty = int(self.shares[j]) if tw[j] <= 0 else min(int(self.shares[j]), int(round(-delta[j] / px)))
            if qty <= 0:
                continue
            exec_px = px * (1 - friction(j, qty * px))
            gross = qty * exec_px
            ch = compute_charges("SELL", gross, exec_date, self.cost_schedule, multiplier=self.cost_multiplier)
            self.shares[j] -= qty
            self.cash += gross - ch.total
            self._record(res, dec_date, exec_date, tk, "SELL", qty, exec_px, px, gross, ch)
            traded_value += gross

        # ---- buys, scaled to available cash
        buys: list[tuple[int, int, float, float]] = []
        for j in np.argsort(-delta):
            if delta[j] <= 0:
                break
            tk = self.panel.tickers[j]
            px = opens[j]
            if np.isnan(px) or px <= 0:
                res.skipped.append({"ticker": tk, "reason": "no valid open price on execution day; buy skipped"})
                continue
            if delta[j] < min_trade:
                continue
            exec_px = px * (1 + friction(j, float(delta[j])))
            qty = int(math.floor(delta[j] / (exec_px * (1 + buy_rate))))
            if qty > 0:
                buys.append((j, qty, exec_px, px))
        need = sum(q * p * (1 + buy_rate) for _, q, p, _ in buys)
        if need > self.cash and need > 0:
            scale = self.cash / need
            buys = [(j, int(math.floor(q * scale)), p, r) for j, q, p, r in buys]
        for j, qty, exec_px, px in buys:
            while qty > 0:
                gross = qty * exec_px
                ch = compute_charges("BUY", gross, exec_date, self.cost_schedule, multiplier=self.cost_multiplier)
                if gross + ch.total <= self.cash + 1e-9:
                    break
                qty -= 1
            if qty <= 0:
                continue
            gross = qty * exec_px
            ch = compute_charges("BUY", gross, exec_date, self.cost_schedule, multiplier=self.cost_multiplier)
            self.shares[j] += qty
            self.cash -= gross + ch.total
            self._record(res, dec_date, exec_date, self.panel.tickers[j], "BUY", qty, exec_px, px, gross, ch)
            traded_value += gross

        if self.cash < -1e-6:  # pragma: no cover - guarded above
            raise RuntimeError("cash became negative; accounting invariant violated")
        self.cash = max(self.cash, 0.0)
        res.turnover = traded_value / port_value / 2.0 if port_value > 0 else 0.0
        return res

    def _adv(self, i: int, window: int = 20) -> np.ndarray:
        lo = max(0, i - window + 1)
        tv = self.panel.close[lo: i + 1] * self.panel.volume[lo: i + 1]
        with np.errstate(invalid="ignore"):
            return np.nan_to_num(np.nanmean(np.where(tv > 0, tv, np.nan), axis=0), nan=0.0)

    def _record(self, res: RebalanceResult, dec: date, ex: date, tk: str, side: str, qty: int,
                exec_px: float, ref_px: float, gross: float, ch: Any) -> None:
        res.total_costs += ch.total
        self.total_costs += ch.total
        self.n_trades += 1
        if self.record_trades:
            rec = TradeRecord(dec, ex, tk, side, qty, round(exec_px, 4), round(ref_px, 4), round(gross, 2), ch.as_dict(), ch.total)
            res.trades.append(rec)
            self.trade_log.append(rec)
