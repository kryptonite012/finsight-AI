"""Versioned, configurable transaction-cost engine.

Charges are computed per order from a schedule version selected by trade date. Every charge is
returned as an itemised breakdown so that the UI and reports can show the full cost decomposition.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.core.config import get_settings


@dataclass(frozen=True)
class CostVersion:
    schedule: str
    version: str
    effective_from: date
    effective_to: date | None
    brokerage_pct: float
    brokerage_flat: float
    brokerage_max: float | None
    stt_buy: float
    stt_sell: float
    stamp_buy: float
    stamp_sell: float
    exchange_txn: float
    sebi_fee: float
    gst_rate: float
    dp_charge_per_sell_order: float

    def covers(self, d: date) -> bool:
        return self.effective_from <= d and (self.effective_to is None or d <= self.effective_to)


@dataclass
class ChargeBreakdown:
    brokerage: float = 0.0
    stt: float = 0.0
    stamp_duty: float = 0.0
    exchange_txn: float = 0.0
    sebi_fee: float = 0.0
    gst: float = 0.0
    dp_charge: float = 0.0
    schedule_version: str = ""
    extra: dict[str, float] = field(default_factory=dict)

    @property
    def total(self) -> float:
        return round(
            self.brokerage + self.stt + self.stamp_duty + self.exchange_txn + self.sebi_fee + self.gst
            + self.dp_charge + sum(self.extra.values()),
            2,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "brokerage": self.brokerage,
            "stt": self.stt,
            "stamp_duty": self.stamp_duty,
            "exchange_txn": self.exchange_txn,
            "sebi_fee": self.sebi_fee,
            "gst": self.gst,
            "dp_charge": self.dp_charge,
            **self.extra,
            "total": self.total,
            "schedule_version": self.schedule_version,
        }


def _parse_date(v: Any) -> date | None:
    if v is None:
        return None
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v))


def _config_path() -> Path:
    d = get_settings().configs_dir
    custom = d / "trading_costs.yaml"
    return custom if custom.exists() else d / "trading_costs.example.yaml"


@lru_cache
def load_schedules(path: str | None = None) -> dict[str, dict[str, Any]]:
    p = Path(path) if path else _config_path()
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {}
    for name, sched in raw["schedules"].items():
        versions = []
        for v in sched["versions"]:
            b = v.get("brokerage", {})
            versions.append(
                CostVersion(
                    schedule=name,
                    version=v["version"],
                    effective_from=_parse_date(v["effective_from"]) or date(1900, 1, 1),
                    effective_to=_parse_date(v.get("effective_to")),
                    brokerage_pct=float(b.get("pct", 0.0)),
                    brokerage_flat=float(b.get("flat_per_order", 0.0)),
                    brokerage_max=None if b.get("max_per_order") is None else float(b["max_per_order"]),
                    stt_buy=float(v["stt"]["buy"]),
                    stt_sell=float(v["stt"]["sell"]),
                    stamp_buy=float(v["stamp_duty"]["buy"]),
                    stamp_sell=float(v["stamp_duty"]["sell"]),
                    exchange_txn=float(v["exchange_txn"]),
                    sebi_fee=float(v["sebi_fee"]),
                    gst_rate=float(v["gst_rate"]),
                    dp_charge_per_sell_order=float(v.get("dp_charge_per_sell_order", 0.0)),
                )
            )
        out[name] = {"description": sched.get("description", ""), "currency": sched.get("currency", ""), "versions": versions}
    out["__meta__"] = {"slippage_bps_default": float(raw.get("slippage_bps_default", 5))}
    return out


def list_schedules() -> list[dict[str, Any]]:
    res = []
    for name, s in load_schedules().items():
        if name.startswith("__"):
            continue
        res.append(
            {
                "name": name,
                "description": s["description"],
                "currency": s["currency"],
                "versions": [
                    {
                        "version": v.version,
                        "effective_from": v.effective_from.isoformat(),
                        "effective_to": v.effective_to.isoformat() if v.effective_to else None,
                        "brokerage_pct": v.brokerage_pct,
                        "stt_buy": v.stt_buy,
                        "stt_sell": v.stt_sell,
                        "stamp_buy": v.stamp_buy,
                        "exchange_txn": v.exchange_txn,
                        "sebi_fee": v.sebi_fee,
                        "gst_rate": v.gst_rate,
                        "dp_charge_per_sell_order": v.dp_charge_per_sell_order,
                    }
                    for v in s["versions"]
                ],
            }
        )
    return res


def resolve_version(schedule: str, trade_date: date) -> CostVersion:
    scheds = load_schedules()
    if schedule not in scheds or schedule.startswith("__"):
        raise ValueError(f"Unknown cost schedule '{schedule}'")
    for v in scheds[schedule]["versions"]:
        if v.covers(trade_date):
            return v
    raise ValueError(f"No version of cost schedule '{schedule}' covers {trade_date.isoformat()}")


def compute_charges(
    side: str, gross_value: float, trade_date: date, schedule: str = "in_equity_delivery", *, multiplier: float = 1.0
) -> ChargeBreakdown:
    """Itemised charges for one order. ``multiplier`` scales all charges (cost-sensitivity analysis)."""
    if gross_value < 0:
        raise ValueError("gross_value must be non-negative")
    side = side.upper()
    if side not in ("BUY", "SELL"):
        raise ValueError("side must be BUY or SELL")
    if gross_value == 0:
        return ChargeBreakdown(schedule_version=resolve_version(schedule, trade_date).version)
    v = resolve_version(schedule, trade_date)
    brokerage = gross_value * v.brokerage_pct + v.brokerage_flat
    if v.brokerage_max is not None:
        brokerage = min(brokerage, v.brokerage_max)
    stt = gross_value * (v.stt_buy if side == "BUY" else v.stt_sell)
    stamp = gross_value * (v.stamp_buy if side == "BUY" else v.stamp_sell)
    exch = gross_value * v.exchange_txn
    sebi = gross_value * v.sebi_fee
    gst = v.gst_rate * (brokerage + exch + sebi)
    dp = v.dp_charge_per_sell_order if side == "SELL" else 0.0
    m = multiplier
    return ChargeBreakdown(
        brokerage=round(brokerage * m, 4),
        stt=round(stt * m, 4),
        stamp_duty=round(stamp * m, 4),
        exchange_txn=round(exch * m, 4),
        sebi_fee=round(sebi * m, 4),
        gst=round(gst * m, 4),
        dp_charge=round(dp * m, 4),
        schedule_version=v.version,
    )


def proportional_cost_rate(side: str, trade_date: date, schedule: str) -> float:
    """Approximate proportional cost (excluding flat fees) used for sizing buys within available cash."""
    v = resolve_version(schedule, trade_date)
    stt = v.stt_buy if side.upper() == "BUY" else v.stt_sell
    stamp = v.stamp_buy if side.upper() == "BUY" else v.stamp_sell
    return v.brokerage_pct + stt + stamp + v.exchange_txn + v.sebi_fee + v.gst_rate * (
        v.brokerage_pct + v.exchange_txn + v.sebi_fee
    )


def default_slippage_bps() -> float:
    return float(load_schedules()["__meta__"]["slippage_bps_default"])
