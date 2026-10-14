"""Finance-aware cleaning engine.

Produces three representations — raw (never modified, on disk), *validated* (typed, invalid rows rejected,
no value changed) and *cleaned* (configured corrections applied) — plus an audit trail where every record says
whether a value was merely ``flagged`` or actually ``corrected``/``rejected``/``merged``.

Key principles:
  * Missing trading sessions are reported, never fabricated as observed prices.
  * Extreme returns are not removed for being unusual. A spike that immediately reverts is classified as a
    probable bad tick; a move that persists is kept as a probable genuine market event.
  * Corporate-action discontinuities are adjusted only when an explicit action (split/bonus ratio) is supplied;
    otherwise they are flagged as *possible* corporate actions.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from app.services.credibility.text import content_hash, hamming, jaccard, simhash

OHLCV_REQUIRED = ["date", "close"]
OHLCV_OPTIONAL = ["ticker", "open", "high", "low", "adj_close", "volume", "currency"]
NEWS_REQUIRED = ["title"]
NEWS_OPTIONAL = ["body", "published_at", "publisher", "url", "ticker", "label"]
TICKER_RE = re.compile(r"^[A-Z0-9&\-\.]{1,20}$")
SPLIT_RATIOS = [2, 3, 4, 5, 10, 1.5, 1 / 2, 1 / 3, 1 / 5, 1 / 10]


@dataclass
class CleaningConfig:
    dayfirst: bool = True
    timezone: str = "Asia/Kolkata"
    missing_price_strategy: str = "flag"  # flag | ffill_limited | drop_row
    ffill_max_gap: int = 1
    volume_missing_strategy: str = "flag"  # flag | median | zero_not_allowed
    fix_ohlc: bool = True
    hampel_window: int = 7
    hampel_sigmas: float = 5.0
    repair_bad_ticks: bool = True
    revert_ratio: float = 0.6
    bad_tick_min_return: float = 0.05
    extreme_return_threshold: float = 0.20
    stale_run_length: int = 5
    max_price: float = 1e7
    detect_missing_sessions: bool = True
    holidays: list[str] = field(default_factory=list)
    corporate_actions: list[dict[str, Any]] = field(default_factory=list)  # {ticker, ex_date, ratio}
    near_duplicate_hamming: int = 6
    near_duplicate_jaccard: float = 0.8
    # Paper Algorithm 1: a flagged jump is NOT repaired when the company made an announcement within
    # +/- ``announcement_window_days`` (genuine news produces genuine jumps). {ticker: [iso dates]}
    announcement_dates: dict[str, list[str]] = field(default_factory=dict)
    announcement_window_days: int = 1
    # "finance" = the finance-aware layer (paper L2); "generic" = mean imputation + z-score clipping of returns,
    # the comparison arm of the paper's H3 / ablation A7. Generic mode skips calendar, corporate-action and Hampel logic.
    mode: str = "finance"
    generic_z_clip: float = 3.0

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> CleaningConfig:
        d = d or {}
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        cfg = cls(**known)
        if cfg.missing_price_strategy not in ("flag", "ffill_limited", "drop_row"):
            raise ValueError("missing_price_strategy must be flag | ffill_limited | drop_row")
        if cfg.volume_missing_strategy not in ("flag", "median", "zero_not_allowed"):
            raise ValueError("volume_missing_strategy must be flag | median | zero_not_allowed")
        if not 3 <= cfg.hampel_window <= 63:
            raise ValueError("hampel_window must be between 3 and 63")
        if not 0 < cfg.extreme_return_threshold < 5:
            raise ValueError("extreme_return_threshold must be in (0, 5)")
        if cfg.mode not in ("finance", "generic"):
            raise ValueError("mode must be finance | generic")
        if cfg.mode == "generic":
            cfg.repair_bad_ticks = False
            cfg.detect_missing_sessions = False
            cfg.corporate_actions = []
            cfg.missing_price_strategy = "flag"
        return cfg


@dataclass
class AuditEntry:
    row_index: int | None
    row_key: str
    column: str
    issue: str
    severity: str
    action: str
    original_value: Any = None
    corrected_value: Any = None
    method: str = ""
    reason: str = ""
    score: float | None = None


@dataclass
class CleaningResult:
    validated: pd.DataFrame
    cleaned: pd.DataFrame
    audit: list[AuditEntry]
    summary: dict[str, Any]
    column_quality: dict[str, Any]
    charts: dict[str, Any]
    warnings: list[str]


def _s(v: Any) -> str | None:
    if v is None:
        return None
    try:
        if isinstance(v, float) and math.isnan(v):
            return "NaN"
    except TypeError:
        pass
    return str(v)[:500]


# ------------------------------------------------------------------------------------- helpers
def apply_mapping(df: pd.DataFrame, mapping: dict[str, str] | None) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    if mapping:
        df = df.rename(columns={src: dst for src, dst in mapping.items() if src in df.columns and dst})
    lower = {c: c.lower().strip().replace(" ", "_") for c in df.columns}
    df = df.rename(columns=lower)
    aliases = {"adj close": "adj_close", "adjclose": "adj_close", "symbol": "ticker", "timestamp": "date",
               "datetime": "date", "trade_date": "date", "vol": "volume", "headline": "title", "text": "body",
               "content": "body", "source": "publisher", "link": "url", "published": "published_at"}
    return df.rename(columns={c: aliases[c] for c in df.columns if c in aliases})


def infer_kind(columns: list[str]) -> str:
    cols = {c.lower().strip().replace(" ", "_") for c in columns}
    if {"title", "headline"} & cols:
        return "labeled_news" if "label" in cols else "news"
    if {"close", "adj_close", "adj close"} & cols:
        return "ohlcv"
    return "generic"


_DATE_FORMATS_DAYFIRST = ["%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y/%m/%d", "%d %b %Y", "%d-%b-%Y", "%b %d, %Y", "%Y%m%d"]
_DATE_FORMATS_MONTHFIRST = ["%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%Y/%m/%d", "%d %b %Y", "%b %d, %Y", "%Y%m%d"]


def parse_dates(series: pd.Series, dayfirst: bool, tz: str) -> tuple[pd.Series, pd.Series, dict[str, int]]:
    """Parse mixed-format dates. Returns (dates as python date or NaT, format-used labels, format counts)."""
    formats = _DATE_FORMATS_DAYFIRST if dayfirst else _DATE_FORMATS_MONTHFIRST
    out = pd.Series([pd.NaT] * len(series), index=series.index, dtype="object")
    used = pd.Series([""] * len(series), index=series.index, dtype="object")
    counts: dict[str, int] = {}
    for idx, raw in series.items():
        if raw is None or (isinstance(raw, float) and math.isnan(raw)) or str(raw).strip() == "":
            continue
        s = str(raw).strip()
        parsed = None
        label = ""
        if re.search(r"\d{2}:\d{2}", s) and ("T" in s or "+" in s or s.endswith("Z")):
            try:
                ts = pd.Timestamp(s)
                if ts.tzinfo is not None:
                    ts = ts.tz_convert(tz)
                    label = "iso8601_tz"
                else:
                    label = "iso8601_naive"
                parsed = ts.date()
            except (ValueError, TypeError):
                parsed = None
        if parsed is None:
            for f in formats:
                try:
                    parsed = pd.to_datetime(s.split(" ")[0] if f in ("%Y-%m-%d",) and " " in s and ":" in s else s, format=f).date()
                    label = f
                    break
                except (ValueError, TypeError):
                    continue
        if parsed is not None:
            out.at[idx] = parsed
            used.at[idx] = label
            counts[label] = counts.get(label, 0) + 1
    return out, used, counts


def normalize_ticker(t: Any) -> str | None:
    if t is None or (isinstance(t, float) and math.isnan(t)):
        return None
    s = str(t).strip().upper()
    s = re.sub(r"^(NSE|BSE)[:\-]", "", s)
    s = re.sub(r"\.(NS|BO)$", "", s)
    s = re.sub(r"\s+", "", s)
    return s or None


def hampel(series: np.ndarray, window: int, n_sigmas: float) -> tuple[np.ndarray, np.ndarray]:
    """Rolling (centred) Hampel identifier. Returns (is_outlier mask, rolling median)."""
    s = pd.Series(series)
    med = s.rolling(window, center=True, min_periods=max(3, window // 2)).median()
    mad = (s - med).abs().rolling(window, center=True, min_periods=max(3, window // 2)).median()
    thresh = n_sigmas * 1.4826 * mad
    mask = ((s - med).abs() > thresh) & thresh.gt(0)
    return mask.fillna(False).to_numpy(), med.to_numpy()


def trading_calendar(start: date, end: date, holidays: list[str]) -> list[date]:
    hol = {date.fromisoformat(h) for h in holidays}
    days = pd.bdate_range(start, end)
    return [d.date() for d in days if d.date() not in hol]


# ------------------------------------------------------------------------------------- OHLCV
def _near_announcement(d: Any, dates: list[date], window: int) -> bool:
    if not dates:
        return False
    day = d if isinstance(d, date) else pd.to_datetime(d).date()
    return any(abs((day - a).days) <= window + (2 if day.weekday() == 0 or a.weekday() == 4 else 0) for a in dates)


def _generic_clean(cleaned: pd.DataFrame, cfg: CleaningConfig, audit: list[AuditEntry], add_flag: Any) -> None:
    """Generic cleaning (comparison arm for H3 / A7): per-ticker mean imputation of missing prices and clipping of
    daily returns at +/- ``generic_z_clip`` standard deviations, ignoring calendars, corporate actions and news."""
    for tk, g in cleaned.groupby("ticker"):
        idx = list(g.index)
        for c in [c for c in ("open", "high", "low", "close") if c in cleaned.columns]:
            mean = float(np.nanmean(cleaned.loc[idx, c].to_numpy(dtype=float))) if cleaned.loc[idx, c].notna().any() else np.nan
            for i in [i for i in idx if np.isnan(cleaned.at[i, c])]:
                if np.isnan(mean):
                    continue
                audit.append(AuditEntry(int(cleaned.at[i, "_row"]), f"{tk}@{cleaned.at[i, 'date']}", c, "missing_value", "info",
                                        "corrected", None, round(mean, 4), "generic: column mean imputation", "Generic cleaning arm"))
                cleaned.at[i, c] = mean
                add_flag(i, f"{c}_mean_imputed")
        closes = np.array(cleaned.loc[idx, "close"].to_numpy(dtype=float), copy=True)
        r = closes[1:] / closes[:-1] - 1
        if len(r) < 3 or not np.isfinite(r).any():
            continue
        mu, sd = float(np.nanmean(r)), float(np.nanstd(r))
        if sd <= 0:
            continue
        lo, hi = mu - cfg.generic_z_clip * sd, mu + cfg.generic_z_clip * sd
        for k in range(1, len(closes)):
            rk = closes[k] / closes[k - 1] - 1
            if np.isfinite(rk) and (rk < lo or rk > hi):
                newv = closes[k - 1] * (1 + min(max(rk, lo), hi))
                i = idx[k]
                audit.append(AuditEntry(int(cleaned.at[i, "_row"]), f"{tk}@{cleaned.at[i, 'date']}", "close", "zscore_clip", "info",
                                        "corrected", round(float(closes[k]), 4), round(float(newv), 4),
                                        f"generic: return clipped to mean +/- {cfg.generic_z_clip} sd", "Generic cleaning arm", float(rk)))
                cleaned.at[i, "close"] = newv
                closes[k] = newv
                add_flag(i, "zscore_clipped")


def clean_ohlcv(raw: pd.DataFrame, cfg: CleaningConfig, mapping: dict[str, str] | None = None) -> CleaningResult:
    t0 = time.perf_counter()
    audit: list[AuditEntry] = []
    warnings: list[str] = []
    df = apply_mapping(raw, mapping)
    missing_req = [c for c in OHLCV_REQUIRED if c not in df.columns]
    if missing_req:
        raise ValueError(f"Schema mismatch: missing required column(s) {missing_req}. Found: {list(df.columns)}")
    unknown = [c for c in df.columns if c not in OHLCV_REQUIRED + OHLCV_OPTIONAL]
    if unknown:
        warnings.append(f"Ignoring unrecognised columns: {unknown}")
    n_raw = len(df)
    df = df[[c for c in OHLCV_REQUIRED + OHLCV_OPTIONAL if c in df.columns]].copy()
    df["_row"] = np.arange(n_raw)
    if "ticker" not in df.columns:
        df["ticker"] = "SERIES"
        warnings.append("No ticker column; treating file as a single series 'SERIES'.")

    # --- tickers
    tick_norm = df["ticker"].map(normalize_ticker)
    renamed: dict[str, tuple[str, int]] = {}
    for i, (orig, new) in enumerate(zip(df["ticker"], tick_norm, strict=True)):
        if new is None or not TICKER_RE.match(new):
            audit.append(AuditEntry(int(df["_row"].iat[i]), str(orig), "ticker", "invalid_ticker", "error", "rejected", orig, None,
                                    "regex ^[A-Z0-9&-.]{1,20}$", "Ticker missing or contains invalid characters"))
        elif str(orig) != new:
            prev = renamed.get(str(orig))
            renamed[str(orig)] = (new, (prev[1] if prev else 0) + 1)
    for orig, (new, n) in renamed.items():
        audit.append(AuditEntry(None, new, "ticker", "ticker_normalized", "info", "corrected", orig, new,
                                "strip exchange prefix/suffix, uppercase", f"Canonical ticker form applied to {n} row(s)"))
    df["ticker"] = tick_norm
    bad_t = df["ticker"].isna() | ~df["ticker"].fillna("").str.match(TICKER_RE.pattern)

    # --- dates
    parsed, used, fmt_counts = parse_dates(df["date"], cfg.dayfirst, cfg.timezone)
    if len(fmt_counts) > 1:
        warnings.append(f"Mixed date formats detected: {fmt_counts}")
        audit.append(AuditEntry(None, "*", "date", "mixed_date_formats", "warning", "flagged", str(fmt_counts), None,
                                f"dayfirst={cfg.dayfirst}", "Multiple date formats parsed; verify day/month order"))
    if any(k.startswith("iso8601_tz") for k in fmt_counts):
        audit.append(AuditEntry(None, "*", "date", "timezone_normalized", "info", "corrected", None, cfg.timezone,
                                "tz_convert", "Timezone-aware timestamps converted to exchange-local trading date"))
    bad_d = parsed.isna()
    for i in np.nonzero(bad_d.to_numpy())[0]:
        audit.append(AuditEntry(int(df["_row"].iat[i]), str(df["ticker"].iat[i]), "date", "invalid_timestamp", "error",
                                "rejected", df["date"].iat[i], None, "multi-format parser", "Unparseable date"))
    df["date"] = parsed

    # --- numeric coercion
    num_cols = [c for c in ("open", "high", "low", "close", "adj_close", "volume") if c in df.columns]
    for c in num_cols:
        orig = df[c]
        coerced = pd.to_numeric(orig.astype("object").map(lambda v: str(v).replace(",", "").strip() if isinstance(v, str) else v),
                                errors="coerce")
        nonnum = coerced.isna() & orig.notna() & (orig.astype("object").map(lambda v: str(v).strip() not in ("", "nan", "NaN", "None", "null")))
        for i in np.nonzero(nonnum.to_numpy())[0]:
            audit.append(AuditEntry(int(df["_row"].iat[i]), str(df["ticker"].iat[i]), c, "non_numeric", "error", "flagged",
                                    orig.iat[i], None, "to_numeric(coerce)", "Non-numeric value treated as missing"))
        df[c] = coerced.astype(float)

    # --- invalid prices / volumes (values set to missing in validated copy is NOT done; rows w/ invalid close rejected)
    for c in [c for c in ("open", "high", "low", "close", "adj_close") if c in df.columns]:
        bad = (df[c] <= 0) | (df[c] > cfg.max_price)
        for i in np.nonzero(bad.fillna(False).to_numpy())[0]:
            audit.append(AuditEntry(int(df["_row"].iat[i]), str(df["ticker"].iat[i]), c,
                                    "negative_or_zero_price" if df[c].iat[i] <= 0 else "out_of_range", "error",
                                    "rejected" if c == "close" else "corrected", df[c].iat[i], None if c == "close" else "NaN",
                                    "validity rule", "Price must be positive and within configured range"))
        if c != "close":
            df.loc[bad.fillna(False), c] = np.nan
    bad_close = (df["close"] <= 0) | (df["close"] > cfg.max_price)
    if "volume" in df.columns:
        badv = df["volume"] < 0
        for i in np.nonzero(badv.fillna(False).to_numpy())[0]:
            audit.append(AuditEntry(int(df["_row"].iat[i]), str(df["ticker"].iat[i]), "volume", "invalid_volume", "error",
                                    "corrected", df["volume"].iat[i], "NaN", "validity rule", "Negative volume set to missing"))
        df.loc[badv.fillna(False), "volume"] = np.nan

    reject = bad_t | bad_d | bad_close.fillna(False)
    rejected_rows = int(reject.sum())
    df = df[~reject].copy()

    # --- currency consistency
    if "currency" in df.columns:
        multi = df.groupby("ticker")["currency"].nunique()
        for tk in multi[multi > 1].index:
            audit.append(AuditEntry(None, tk, "currency", "currency_inconsistency", "error", "flagged",
                                    ",".join(sorted(map(str, df.loc[df.ticker == tk, "currency"].unique()))), None,
                                    "per-ticker uniqueness", "Multiple currencies for one ticker; not converted automatically"))

    # --- duplicates
    df = df.sort_values(["ticker", "date", "_row"]).reset_index(drop=True)
    key_dup = df.duplicated(["ticker", "date"], keep="first")
    value_cols = [c for c in num_cols if c in df.columns]
    exact_dup = df.duplicated(["ticker", "date", *value_cols], keep="first")
    n_exact = int(exact_dup.sum())
    n_conflict = int((key_dup & ~exact_dup).sum())
    for i in np.nonzero(key_dup.to_numpy())[0]:
        exact = bool(exact_dup.iat[i])
        audit.append(AuditEntry(int(df["_row"].iat[i]), f"{df['ticker'].iat[i]}@{df['date'].iat[i]}", "*",
                                "duplicate_record" if exact else "conflicting_duplicate", "warning",
                                "merged" if exact else "rejected", None, None,
                                "keep first occurrence", "Exact duplicate merged" if exact else "Same ticker/date with different values; first kept"))
    df = df[~key_dup].reset_index(drop=True)
    validated = df.drop(columns=["_row"]).copy()

    # ===================================================================== cleaned copy
    cleaned = df.copy()
    cleaned["imputed"] = False
    cleaned["quality_flags"] = [[] for _ in range(len(cleaned))]

    def add_flag(i: int, flag: str) -> None:
        cleaned.at[i, "quality_flags"] = [*cleaned.at[i, "quality_flags"], flag]

    # OHLC consistency
    if {"open", "high", "low"}.issubset(cleaned.columns):
        for i in range(len(cleaned)):
            o, h, lo, c = (cleaned.at[i, k] for k in ("open", "high", "low", "close"))
            vals = [v for v in (o, h, lo, c) if not np.isnan(v)]
            if len(vals) < 4:
                continue
            if h < max(o, c, lo) - 1e-9 or lo > min(o, c, h) + 1e-9:
                nh, nl = max(vals), min(vals)
                key = f"{cleaned.at[i, 'ticker']}@{cleaned.at[i, 'date']}"
                if cfg.fix_ohlc:
                    audit.append(AuditEntry(int(cleaned.at[i, "_row"]), key, "high/low", "impossible_ohlc", "warning", "corrected",
                                            f"H={h},L={lo}", f"H={nh},L={nl}", "envelope repair", "High must be >= open/close/low and low <= open/close"))
                    cleaned.at[i, "high"], cleaned.at[i, "low"] = nh, nl
                else:
                    audit.append(AuditEntry(int(cleaned.at[i, "_row"]), key, "high/low", "impossible_ohlc", "warning", "flagged",
                                            f"H={h},L={lo}", None, "envelope check", "Impossible OHLC relationship"))
                add_flag(i, "ohlc_repaired" if cfg.fix_ohlc else "ohlc_invalid")

    ret_hist_raw: list[float] = []
    ret_hist_clean: list[float] = []
    flagged_outliers = repaired_outliers = 0
    missing_sessions_total = 0
    ca_by_ticker: dict[str, list[dict[str, Any]]] = {}
    for a in cfg.corporate_actions:
        ca_by_ticker.setdefault(normalize_ticker(a.get("ticker")) or "", []).append(a)
    ann_by_ticker: dict[str, list[date]] = {}
    for t_raw, days in (cfg.announcement_dates or {}).items():
        for d in days:
            try:
                ann_by_ticker.setdefault(normalize_ticker(t_raw) or "", []).append(date.fromisoformat(str(d)[:10]))
            except ValueError:
                continue

    for tk, g in cleaned.groupby("ticker", sort=False):
        idx = g.index.to_numpy()
        closes = cleaned.loc[idx, "close"].to_numpy(dtype=float)

        # --- corporate actions (explicit adjustments)
        for a in ca_by_ticker.get(tk, []):
            ex = date.fromisoformat(str(a["ex_date"]))
            ratio = float(a["ratio"])  # new shares per old share, e.g. 2 for a 1:1 bonus or 2-for-1 split
            if ratio <= 0:
                continue
            before = [i for i in idx if cleaned.at[i, "date"] < ex]
            for i in before:
                for c in ("open", "high", "low", "close"):
                    if c in cleaned.columns and not np.isnan(cleaned.at[i, c]):
                        cleaned.at[i, c] = cleaned.at[i, c] / ratio
                if "volume" in cleaned.columns and not np.isnan(cleaned.at[i, "volume"]):
                    cleaned.at[i, "volume"] = cleaned.at[i, "volume"] * ratio
                add_flag(i, "corporate_action_adjusted")
            audit.append(AuditEntry(None, tk, "open/high/low/close/volume", "corporate_action_adjustment", "info", "corrected",
                                    f"{len(before)} rows before {ex}", f"divided by {ratio}", "split/bonus back-adjustment",
                                    f"Explicit corporate action (ratio {ratio}) supplied in configuration"))
            closes = cleaned.loc[idx, "close"].to_numpy(dtype=float)

        # --- returns & discontinuities
        rets = np.full(len(closes), np.nan)
        rets[1:] = closes[1:] / closes[:-1] - 1
        ret_hist_raw.extend([r for r in rets if np.isfinite(r)])
        logp = np.log(closes)
        _, med = hampel(logp, cfg.hampel_window, cfg.hampel_sigmas)
        # Return-based robust outlier test (level-based Hampel is biased by trends):
        lr = np.full(len(closes), np.nan)
        lr[1:] = np.diff(logp)
        lr_s = pd.Series(lr)
        robust_sigma = 1.4826 * (lr_s - lr_s.rolling(21, center=True, min_periods=5).median()).abs().rolling(
            21, center=True, min_periods=5).median()
        mask = ((lr_s.abs() > cfg.hampel_sigmas * robust_sigma) & (lr_s.abs() >= cfg.bad_tick_min_return)).fillna(False).to_numpy()
        skip_next = False
        for k in range(1, len(closes)):
            r = rets[k]
            if skip_next:
                skip_next = False
                continue  # return out of a repaired bad tick is an artefact of the error, not a market move
            if not np.isfinite(r):
                continue
            i = idx[k]
            key = f"{tk}@{cleaned.at[i, 'date']}"
            ratio = closes[k - 1] / closes[k] if closes[k] > 0 else np.nan
            near_split = any(abs(ratio - s) / s < 0.03 for s in SPLIT_RATIOS) and abs(r) > 0.25
            if near_split and not ca_by_ticker.get(tk):
                persists = k + 1 >= len(closes) or abs(closes[min(k + 1, len(closes) - 1)] / closes[k] - 1) < 0.15
                if persists:
                    audit.append(AuditEntry(int(cleaned.at[i, "_row"]), key, "close", "possible_corporate_action", "warning", "flagged",
                                            closes[k], None, "ratio test vs common split/bonus ratios",
                                            f"Price ratio {ratio:.3f} resembles a split/bonus; supply the action to adjust"))
                    add_flag(i, "possible_corporate_action")
                    flagged_outliers += 1
                    continue
            is_ext = abs(r) >= cfg.extreme_return_threshold
            if cfg.mode == "generic":
                continue  # generic mode: no finance-aware outlier logic (z-score clipping happens below)
            if (mask[k] or is_ext) and _near_announcement(cleaned.at[i, "date"], ann_by_ticker.get(tk, []), cfg.announcement_window_days):
                flagged_outliers += 1
                audit.append(AuditEntry(int(cleaned.at[i, "_row"]), key, "close", "explained_jump", "info", "flagged",
                                        round(float(r), 5), None, f"announcement within +/-{cfg.announcement_window_days} day(s)",
                                        "Jump coincides with a company announcement; kept as genuine (not repaired)", float(r)))
                add_flag(i, "explained_jump")
                continue
            if mask[k] or is_ext:
                nxt = rets[k + 1] if k + 1 < len(rets) else np.nan
                reverts = np.isfinite(nxt) and np.sign(nxt) != np.sign(r) and abs(nxt) >= cfg.revert_ratio * abs(r) / (1 + r)
                if reverts and mask[k]:
                    flagged_outliers += 1
                    if cfg.repair_bad_ticks and np.isfinite(med[k]):
                        newv = float(np.exp(med[k]))
                        audit.append(AuditEntry(int(cleaned.at[i, "_row"]), key, "close", "bad_tick", "warning", "corrected",
                                                closes[k], round(newv, 4), f"Hampel(w={cfg.hampel_window},k={cfg.hampel_sigmas}) rolling median",
                                                "Spike that immediately reverted; treated as a data error", float(r)))
                        cleaned.at[i, "close"] = newv
                        o = cleaned.at[i, "open"] if "open" in cleaned.columns else np.nan
                        ref = [v for v in (o, newv) if not np.isnan(v)]
                        if "high" in cleaned.columns and not np.isnan(cleaned.at[i, "high"]) and cleaned.at[i, "high"] > max(ref) * 1.5:
                            cleaned.at[i, "high"] = max(ref)
                        if "low" in cleaned.columns and not np.isnan(cleaned.at[i, "low"]) and cleaned.at[i, "low"] < min(ref) / 1.5:
                            cleaned.at[i, "low"] = min(ref)
                        if "high" in cleaned.columns and not np.isnan(cleaned.at[i, "high"]):
                            cleaned.at[i, "high"] = max(cleaned.at[i, "high"], *ref)
                        if "low" in cleaned.columns and not np.isnan(cleaned.at[i, "low"]):
                            cleaned.at[i, "low"] = min(cleaned.at[i, "low"], *ref)
                        add_flag(i, "bad_tick_repaired")
                        repaired_outliers += 1
                        skip_next = True
                    else:
                        audit.append(AuditEntry(int(cleaned.at[i, "_row"]), key, "close", "bad_tick", "warning", "flagged",
                                                closes[k], None, "Hampel + reversal test", "Probable bad tick (not repaired by configuration)", float(r)))
                        add_flag(i, "bad_tick_suspected")
                elif is_ext:
                    flagged_outliers += 1
                    audit.append(AuditEntry(int(cleaned.at[i, "_row"]), key, "close", "extreme_return", "info", "flagged",
                                            round(float(r), 5), None, f"|r| >= {cfg.extreme_return_threshold}",
                                            "Large move that persisted; kept as a probable genuine market event", float(r)))
                    add_flag(i, "extreme_return_kept")

        # --- stale observations
        c2 = cleaned.loc[idx, "close"].to_numpy(dtype=float)
        vol = cleaned.loc[idx, "volume"].to_numpy(dtype=float) if "volume" in cleaned.columns else np.full(len(idx), np.nan)
        run = 1
        for k in range(1, len(c2)):
            run = run + 1 if c2[k] == c2[k - 1] and (np.isnan(vol[k]) or vol[k] == 0) else 1
            if run == cfg.stale_run_length:
                i = idx[k]
                audit.append(AuditEntry(int(cleaned.at[i, "_row"]), f"{tk}@{cleaned.at[i, 'date']}", "close", "stale_observation",
                                        "warning", "flagged", c2[k], None, f"{cfg.stale_run_length} identical closes with no volume",
                                        "Possibly stale feed or suspended trading"))
                add_flag(i, "stale")

        # --- missing sessions vs calendar (reported, never filled)
        if cfg.detect_missing_sessions and len(idx) > 1:
            dates = [cleaned.at[i, "date"] for i in idx]
            cal = trading_calendar(min(dates), max(dates), cfg.holidays)
            missing = sorted(set(cal) - set(dates))
            missing_sessions_total += len(missing)
            if missing:
                audit.append(AuditEntry(None, tk, "date", "missing_sessions", "warning", "flagged",
                                        f"{len(missing)} sessions", None, "weekday calendar minus configured holidays",
                                        "Not filled: absent sessions are not fabricated as observed prices; the stock is "
                                        "untradeable on those days. First: "
                                        + ", ".join(d.isoformat() for d in missing[:5])))

    # --- missing values within present rows
    for c in [c for c in ("open", "high", "low", "close", "adj_close") if c in cleaned.columns]:
        miss = cleaned[c].isna()
        for i in np.nonzero(miss.to_numpy())[0]:
            key = f"{cleaned.at[i, 'ticker']}@{cleaned.at[i, 'date']}"
            if cfg.missing_price_strategy == "ffill_limited" and i > 0 and cleaned.at[i - 1, "ticker"] == cleaned.at[i, "ticker"]:
                prev_missing = i >= 2 and np.isnan(cleaned.at[i - 1, c])
                if not prev_missing or cfg.ffill_max_gap > 1:
                    newv = cleaned.at[i - 1, c]
                    if not np.isnan(newv):
                        audit.append(AuditEntry(int(cleaned.at[i, "_row"]), key, c, "missing_value", "warning", "corrected", None,
                                                newv, f"forward-fill (max gap {cfg.ffill_max_gap}) within an observed session",
                                                "Row exists (session traded) but field missing; marked imputed"))
                        cleaned.at[i, c] = newv
                        cleaned.at[i, "imputed"] = True
                        add_flag(i, f"{c}_imputed")
                        continue
            audit.append(AuditEntry(int(cleaned.at[i, "_row"]), key, c, "missing_value", "warning", "flagged", None, None,
                                    cfg.missing_price_strategy, "Missing price field"))
            add_flag(i, f"{c}_missing")
    if "volume" in cleaned.columns:
        miss = cleaned["volume"].isna()
        if miss.any() and cfg.volume_missing_strategy == "median":
            for tk, g in cleaned.groupby("ticker"):
                medv = g["volume"].median()
                for i in g.index[g["volume"].isna()]:
                    if np.isnan(medv):
                        continue
                    audit.append(AuditEntry(int(cleaned.at[i, "_row"]), f"{tk}@{cleaned.at[i, 'date']}", "volume", "missing_value",
                                            "info", "corrected", None, float(medv), "per-ticker median imputation",
                                            "Non-price feature; median imputation configured"))
                    cleaned.at[i, "volume"] = medv
                    cleaned.at[i, "imputed"] = True
                    add_flag(i, "volume_imputed")
        else:
            for i in np.nonzero(miss.to_numpy())[0]:
                audit.append(AuditEntry(int(cleaned.at[i, "_row"]), f"{cleaned.at[i, 'ticker']}@{cleaned.at[i, 'date']}", "volume",
                                        "missing_value", "info", "flagged", None, None, "flag", "Missing volume"))

    if cfg.missing_price_strategy == "drop_row":
        drop = cleaned["close"].isna()
        for i in np.nonzero(drop.to_numpy())[0]:
            audit.append(AuditEntry(int(cleaned.at[i, "_row"]), str(cleaned.at[i, "ticker"]), "close", "missing_value", "warning",
                                    "rejected", None, None, "drop_row", "Row without close dropped by configuration"))
        cleaned = cleaned[~drop].reset_index(drop=True)

    if cfg.mode == "generic":
        _generic_clean(cleaned, cfg, audit, add_flag)

    for _tk, g in cleaned.groupby("ticker"):
        c = g["close"].to_numpy(dtype=float)
        r = c[1:] / c[:-1] - 1
        ret_hist_clean.extend([x for x in r if np.isfinite(x)])

    cleaned_out = cleaned.drop(columns=["_row"]).copy()
    cleaned_out["quality_flags"] = cleaned_out["quality_flags"].map(lambda f: ";".join(f))

    # ------------------------------------------------------------------ summary & quality
    def count(action: str | None = None, issue: str | None = None) -> int:
        return sum(1 for a in audit if (action is None or a.action == action) and (issue is None or a.issue == issue))

    missing_before = int(validated[[c for c in num_cols]].isna().sum().sum()) if num_cols else 0
    missing_after = int(cleaned_out[[c for c in num_cols if c in cleaned_out.columns]].isna().sum().sum()) if num_cols else 0
    col_quality = column_quality(validated, cleaned_out, num_cols, audit)
    q_before = float(np.mean([v["score_before"] for v in col_quality.values()])) if col_quality else None
    q_after = float(np.mean([v["score_after"] for v in col_quality.values()])) if col_quality else None
    summary = {
        "kind": "ohlcv",
        "records_ingested": int(n_raw),
        "rows_rejected": int(rejected_rows + n_conflict),
        "invalid_records": int(rejected_rows),
        "rows_validated": int(len(validated)),
        "rows_cleaned": int(len(cleaned_out)),
        "tickers": int(cleaned_out["ticker"].nunique()) if len(cleaned_out) else 0,
        "date_range": [str(cleaned_out["date"].min()), str(cleaned_out["date"].max())] if len(cleaned_out) else None,
        "missing_values_before": missing_before,
        "missing_values_after": missing_after,
        "duplicates_merged": n_exact,
        "conflicting_duplicates_rejected": n_conflict,
        "outliers_flagged": flagged_outliers,
        "outliers_repaired": repaired_outliers,
        "missing_sessions_detected": missing_sessions_total,
        "values_corrected": count("corrected"),
        "values_flagged_only": count("flagged"),
        "quality_score_before": None if q_before is None else round(q_before, 2),
        "quality_score_after": None if q_after is None else round(q_after, 2),
        "quality_improvement": None if q_before is None or q_after is None else round(q_after - q_before, 2),
        "date_formats": fmt_counts,
        "processing_ms": int((time.perf_counter() - t0) * 1000),
        "issue_counts": issue_counts(audit),
    }
    summary["downstream"] = downstream_proxy(validated, cleaned_out)
    charts = {
        "missing_heatmap": missing_heatmap(validated, num_cols),
        "return_hist_before": histogram(ret_hist_raw),
        "return_hist_after": histogram(ret_hist_clean),
        "before_after": before_after_series(validated, cleaned_out),
    }
    return CleaningResult(validated, cleaned_out, audit, summary, col_quality, charts, warnings)


def issue_counts(audit: list[AuditEntry]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for a in audit:
        d = out.setdefault(a.issue, {"flagged": 0, "corrected": 0, "rejected": 0, "merged": 0})
        d[a.action] = d.get(a.action, 0) + 1
    return out


def column_quality(validated: pd.DataFrame, cleaned: pd.DataFrame, cols: list[str], audit: list[AuditEntry]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    n_v = max(len(validated), 1)
    for c in ["date", "ticker", *cols]:
        if c not in validated.columns:
            continue
        issues_before = sum(1 for a in audit if a.column == c or (c in ("high", "low") and a.column == "high/low"))
        unresolved = sum(1 for a in audit if (a.column == c or (c in ("high", "low") and a.column == "high/low")) and a.action == "flagged")
        miss_b = int(validated[c].isna().sum())
        miss_a = int(cleaned[c].isna().sum()) if c in cleaned.columns else miss_b
        score_b = max(0.0, 100.0 * (1 - (miss_b + issues_before) / n_v))
        score_a = max(0.0, 100.0 * (1 - (miss_a + unresolved) / max(len(cleaned), 1)))
        out[c] = {"missing_before": miss_b, "missing_after": miss_a, "issues": issues_before, "unresolved_flags": unresolved,
                  "score_before": round(score_b, 2), "score_after": round(score_a, 2)}
    return out


def missing_heatmap(df: pd.DataFrame, cols: list[str], buckets: int = 30) -> dict[str, Any]:
    if not len(df) or not cols:
        return {"columns": cols, "rows": []}
    n = len(df)
    size = max(1, math.ceil(n / buckets))
    rows = []
    for b in range(0, n, size):
        part = df.iloc[b: b + size]
        rows.append({"label": f"{b}-{min(b + size, n) - 1}", "values": [round(float(part[c].isna().mean()), 3) for c in cols]})
    return {"columns": cols, "rows": rows}


def histogram(values: list[float], bins: int = 40) -> list[dict[str, float]]:
    if not values:
        return []
    arr = np.clip(np.asarray(values), -0.5, 0.5)
    counts, edges = np.histogram(arr, bins=bins)
    return [{"x": round(float((edges[i] + edges[i + 1]) / 2), 4), "count": int(counts[i])} for i in range(len(counts))]


def before_after_series(validated: pd.DataFrame, cleaned: pd.DataFrame, max_points: int = 400) -> dict[str, Any]:
    if not len(validated):
        return {}
    flagged_counts = cleaned.groupby("ticker")["quality_flags"].apply(lambda s: (s != "").sum()) if len(cleaned) else pd.Series(dtype=int)
    tk = flagged_counts.idxmax() if len(flagged_counts) and flagged_counts.max() > 0 else validated["ticker"].iloc[0]
    v = validated[validated.ticker == tk].tail(max_points)
    c = cleaned[cleaned.ticker == tk].tail(max_points)
    cm = dict(zip(c["date"].astype(str), c["close"], strict=False))
    return {"ticker": tk, "points": [{"date": str(d), "before": None if np.isnan(b) else float(b),
                                      "after": None if cm.get(str(d)) is None or np.isnan(cm.get(str(d))) else float(cm[str(d)])}
                                     for d, b in zip(v["date"], v["close"], strict=False)]}


def downstream_proxy(validated: pd.DataFrame, cleaned: pd.DataFrame) -> dict[str, Any]:
    """Downstream effect proxy: one-day-ahead EWMA volatility forecast loss (QLIKE) on raw vs cleaned returns.

    Lower is better. This is a *proxy* for downstream model quality, not a portfolio result.
    """
    def qlike(df: pd.DataFrame) -> float | None:
        losses = []
        for _, g in df.groupby("ticker"):
            c = g["close"].to_numpy(dtype=float)
            if len(c) < 30:
                continue
            r = np.diff(np.log(c))
            r = r[np.isfinite(r)]
            var = np.var(r[:20]) + 1e-10
            for x in r[20:]:
                losses.append(math.log(var) + x * x / var)
                var = 0.94 * var + 0.06 * x * x
        return float(np.mean(losses)) if losses else None

    before, after = qlike(validated), qlike(cleaned)
    return {"metric": "EWMA(0.94) volatility forecast QLIKE loss (lower is better)", "before": before, "after": after,
            "note": "Proxy for downstream model sensitivity to data errors; evaluated on the dataset's own returns."}


# ------------------------------------------------------------------------------------- news
def clean_news(raw: pd.DataFrame, cfg: CleaningConfig, mapping: dict[str, str] | None = None) -> CleaningResult:
    t0 = time.perf_counter()
    audit: list[AuditEntry] = []
    warnings: list[str] = []
    df = apply_mapping(raw, mapping)
    if "title" not in df.columns:
        raise ValueError(f"Schema mismatch: news datasets need a 'title' column. Found: {list(df.columns)}")
    n_raw = len(df)
    keep = [c for c in NEWS_REQUIRED + NEWS_OPTIONAL if c in df.columns]
    df = df[keep].copy()
    df["_row"] = np.arange(n_raw)
    for c in ("body", "publisher", "url"):
        if c not in df.columns:
            df[c] = ""
    df["title"] = df["title"].astype("object").map(lambda v: "" if v is None or (isinstance(v, float) and math.isnan(v)) else str(v).strip())
    df["body"] = df["body"].astype("object").map(lambda v: "" if v is None or (isinstance(v, float) and math.isnan(v)) else str(v).strip())
    empty = df["title"].str.len() == 0
    for i in np.nonzero(empty.to_numpy())[0]:
        audit.append(AuditEntry(int(df["_row"].iat[i]), "", "title", "missing_value", "error", "rejected", None, None, "required", "Empty title"))
    if "published_at" in df.columns:
        ts = pd.to_datetime(df["published_at"], errors="coerce", utc=True, format="mixed")
        bad = ts.isna() & df["published_at"].notna()
        for i in np.nonzero(bad.to_numpy())[0]:
            audit.append(AuditEntry(int(df["_row"].iat[i]), df["title"].iat[i][:60], "published_at", "invalid_timestamp", "warning",
                                    "flagged", df["published_at"].iat[i], None, "to_datetime(utc)", "Unparseable publication time"))
        df["published_at"] = ts.map(lambda t: None if pd.isna(t) else t.isoformat())
    if "ticker" in df.columns:
        df["ticker"] = df["ticker"].map(normalize_ticker)
    df = df[~empty].reset_index(drop=True)
    validated = df.drop(columns=["_row"]).copy()

    hashes = [content_hash(t, b) for t, b in zip(df["title"], df["body"], strict=True)]
    df["content_hash"] = hashes
    exact = df.duplicated("content_hash", keep="first")
    for i in np.nonzero(exact.to_numpy())[0]:
        audit.append(AuditEntry(int(df["_row"].iat[i]), df["title"].iat[i][:60], "*", "duplicate_record", "warning", "merged",
                                None, None, "sha256(normalised title+body)", "Exact duplicate article"))
    df = df[~exact].reset_index(drop=True)
    shs = [simhash(f"{t} {b}") for t, b in zip(df["title"], df["body"], strict=True)]
    cluster = list(range(len(df)))
    near = 0
    for i in range(len(df)):
        for j in range(max(0, i - 300), i):
            if cluster[j] != j:
                continue
            txt_i, txt_j = f"{df['title'].iat[i]} {df['body'].iat[i]}", f"{df['title'].iat[j]} {df['body'].iat[j]}"
            if hamming(shs[i], shs[j]) <= cfg.near_duplicate_hamming or jaccard(txt_i, txt_j) >= cfg.near_duplicate_jaccard:
                cluster[i] = j
                near += 1
                audit.append(AuditEntry(int(df["_row"].iat[i]), df["title"].iat[i][:60], "*", "near_duplicate", "info", "flagged",
                                        None, f"cluster of row {int(df['_row'].iat[j])}", "SimHash/Jaccard",
                                        "Probable syndicated or repeated content; kept but clustered"))
                break
    df["cluster"] = cluster
    sizes = pd.Series(cluster).value_counts()
    repeated = [k for k, v in sizes.items() if v >= 5]
    for k in repeated:
        audit.append(AuditEntry(None, df["title"].iat[k][:60], "*", "suspicious_repetition", "warning", "flagged", None, None,
                                "cluster size >= 5", f"Same content repeated {int(sizes[k])} times"))
    cleaned = df.drop(columns=["_row"]).copy()
    col_q = {}
    for c in ("title", "body", "published_at", "publisher", "url"):
        if c in validated.columns:
            miss = int((validated[c].astype("object").map(lambda v: v is None or str(v).strip() in ("", "nan", "None"))).sum())
            col_q[c] = {"missing_before": miss, "missing_after": miss, "issues": 0, "unresolved_flags": 0,
                        "score_before": round(100 * (1 - miss / max(len(validated), 1)), 2),
                        "score_after": round(100 * (1 - miss / max(len(validated), 1)), 2)}
    summary = {
        "kind": "news",
        "records_ingested": int(n_raw),
        "rows_rejected": int(empty.sum()),
        "invalid_records": int(empty.sum()),
        "rows_validated": int(len(validated)),
        "rows_cleaned": int(len(cleaned)),
        "duplicates_merged": int(exact.sum()),
        "near_duplicates_flagged": near,
        "suspicious_repetition_clusters": len(repeated),
        "missing_values_before": int(sum(v["missing_before"] for v in col_q.values())),
        "missing_values_after": int(sum(v["missing_after"] for v in col_q.values())),
        "outliers_flagged": 0,
        "outliers_repaired": 0,
        "values_corrected": sum(1 for a in audit if a.action == "corrected"),
        "values_flagged_only": sum(1 for a in audit if a.action == "flagged"),
        "quality_score_before": round(float(np.mean([v["score_before"] for v in col_q.values()])), 2) if col_q else None,
        "quality_score_after": round(float(np.mean([v["score_after"] for v in col_q.values()])), 2) if col_q else None,
        "processing_ms": int((time.perf_counter() - t0) * 1000),
        "issue_counts": issue_counts(audit),
    }
    summary["quality_improvement"] = (summary["quality_score_after"] or 0) - (summary["quality_score_before"] or 0)
    return CleaningResult(validated, cleaned, audit, summary, col_q, {}, warnings)
