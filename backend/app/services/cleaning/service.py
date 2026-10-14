"""Dataset storage and cleaning-job execution (persisted results, audit trail, safe exports)."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import utcnow
from app.models import CleaningAuditRecord, CleaningJob, Dataset, Symbol
from app.security.safety import csv_safe, resolve_inside, safe_filename
from app.services.cleaning.engine import CleaningConfig, clean_news, clean_ohlcv, infer_kind

MAX_ROWS = 500_000


class DatasetError(ValueError):
    pass


def read_csv_safely(raw: bytes) -> pd.DataFrame:
    """Parse untrusted CSV bytes: size-limited, no code execution, strings only then typed by the engine."""
    if not raw.strip():
        raise DatasetError("File is empty")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw.decode("latin-1")
        except UnicodeDecodeError as e:
            raise DatasetError("File is not valid text") from e
    if "\x00" in text[:4096]:
        raise DatasetError("Binary content detected; only CSV text files are accepted")
    try:
        sample = text[:4096]
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        sep = dialect.delimiter
    except csv.Error:
        sep = ","
    try:
        df = pd.read_csv(io.StringIO(text), sep=sep, dtype=str, keep_default_na=False, na_values=[""], nrows=MAX_ROWS + 1,
                         on_bad_lines="error", engine="python")
    except (pd.errors.ParserError, ValueError) as e:
        raise DatasetError(f"CSV could not be parsed: {e}") from e
    if len(df) > MAX_ROWS:
        raise DatasetError(f"Too many rows (limit {MAX_ROWS})")
    if df.shape[1] < 1 or df.shape[1] > 200:
        raise DatasetError("Unexpected number of columns")
    return df


def store_upload(db: Session, *, user_id: int | None, filename: str, raw: bytes, name: str | None, kind: str | None,
                 description: str = "", is_demo: bool = False, origin: str = "user_upload") -> Dataset:
    s = get_settings()
    if not filename.lower().endswith((".csv", ".txt", ".tsv")):
        raise DatasetError("Only .csv/.tsv/.txt files are accepted")
    if len(raw) > s.upload_limit():
        raise DatasetError(f"File exceeds the {s.max_upload_mb} MB upload limit")
    df = read_csv_safely(raw)
    sha = hashlib.sha256(raw).hexdigest()
    folder = s.uploads_dir / (str(user_id) if user_id else "system")
    folder.mkdir(parents=True, exist_ok=True)
    path = resolve_inside(s.uploads_dir, folder / f"{sha[:16]}_{safe_filename(filename)}")
    path.write_bytes(raw)
    inferred = infer_kind(list(df.columns))
    ds = Dataset(user_id=user_id, name=(name or Path(filename).stem)[:200], kind=kind or inferred, original_filename=safe_filename(filename),
                 storage_path=str(path), sha256=sha, size_bytes=len(raw), row_count=len(df), columns=[str(c) for c in df.columns],
                 validation={"inferred_kind": inferred, "delimiter_detected": True}, is_demo=is_demo, description=description, origin=origin)
    db.add(ds)
    db.flush()
    return ds


def load_dataset_frame(ds: Dataset) -> pd.DataFrame:
    p = resolve_inside(get_settings().uploads_dir, Path(ds.storage_path))
    return read_csv_safely(p.read_bytes())


def preview(ds: Dataset, limit: int = 50) -> dict[str, Any]:
    df = load_dataset_frame(ds)
    return {"columns": list(df.columns), "rows": df.head(limit).fillna("").to_dict(orient="records"), "total_rows": len(df)}


def write_safe_csv(df: pd.DataFrame, path: Path) -> None:
    out = df.copy()
    for c in out.columns:
        if out[c].dtype == object or str(out[c].dtype).startswith(("str", "string")):
            out[c] = out[c].map(csv_safe)
    out.to_csv(path, index=False)


def announcement_dates_for(db: Session, raw: Any, mapping: dict[str, str] | None) -> dict[str, list[str]]:
    """Dates of exchange announcements / filings stored for the dataset's tickers (paper Algorithm 1, line 8)."""
    from sqlalchemy import select

    from app.models import EvidenceDocument, Symbol
    from app.services.cleaning.engine import apply_mapping

    try:
        df = apply_mapping(raw, mapping)
    except Exception:
        return {}
    if "ticker" not in df.columns:
        return {}
    tickers = {str(t).strip().upper() for t in df["ticker"].dropna().unique()[:500]}
    out: dict[str, list[str]] = {}
    rows = db.execute(select(Symbol.ticker, EvidenceDocument.published_at).join(EvidenceDocument, EvidenceDocument.symbol_id == Symbol.id)
                      .where(Symbol.ticker.in_(tickers))).all()
    for tk, published in rows:
        out.setdefault(tk, []).append(published.date().isoformat())
    return out


def run_cleaning(db: Session, job: CleaningJob, progress: Any = None) -> dict[str, Any]:
    s = get_settings()
    ds = db.get(Dataset, job.dataset_id)
    if ds is None:
        raise DatasetError("dataset not found")
    if progress:
        progress(0.05, "parsing raw file")
    raw = load_dataset_frame(ds)
    cfg = CleaningConfig.from_dict(job.config.get("rules"))
    mapping = job.config.get("column_mapping") or ds.column_mapping or None
    if progress:
        progress(0.15, "validating and cleaning")
    kind = ds.kind
    if kind == "ohlcv" and cfg.mode == "finance" and not cfg.announcement_dates and (job.config.get("rules") or {}).get("use_db_announcements", True):
        cfg.announcement_dates = announcement_dates_for(db, raw, mapping)
    if kind in ("news", "labeled_news", "evidence"):
        result = clean_news(raw, cfg, mapping)
    elif kind == "ohlcv":
        result = clean_ohlcv(raw, cfg, mapping)
    else:
        raise DatasetError(f"Dataset kind '{kind}' cannot be cleaned; set the kind to ohlcv or news (with a column mapping if needed)")
    if progress:
        progress(0.7, "persisting validated/cleaned copies and audit trail")
    out_dir = s.outputs_dir / f"cleaning_{job.id}"
    out_dir.mkdir(parents=True, exist_ok=True)
    vpath, cpath = out_dir / "validated.csv", out_dir / "cleaned.csv"
    write_safe_csv(result.validated, vpath)
    write_safe_csv(result.cleaned, cpath)
    now = utcnow()
    records = [
        CleaningAuditRecord(cleaning_job_id=job.id, row_index=a.row_index, row_key=str(a.row_key)[:120], column=a.column[:120], issue=a.issue,
                            severity=a.severity, action=a.action, original_value=_s(a.original_value), corrected_value=_s(a.corrected_value),
                            method=a.method[:80], reason=a.reason[:500], score=a.score, created_at=now, pipeline_version=s.pipeline_version)
        for a in result.audit
    ]
    db.add_all(records)
    job.summary = result.summary | {"warnings": result.warnings, "dataset_kind": kind}
    job.column_quality = result.column_quality
    job.charts = _jsonable(result.charts)
    job.validated_path = str(vpath)
    job.cleaned_path = str(cpath)
    job.pipeline_version = s.pipeline_version
    job.duration_ms = int(result.summary.get("processing_ms", 0))
    job.status = "succeeded"
    if job.config.get("import_to_market") and kind == "ohlcv":
        job.summary["imported"] = import_cleaned_ohlcv(db, job, result.cleaned)
    return job.summary


def import_cleaned_ohlcv(db: Session, job: CleaningJob, cleaned: pd.DataFrame) -> dict[str, int]:
    """Load cleaned user data into market tables under the private exchange ``USER-<owner id>``.

    Never mixed with demo or provider data; market endpoints only expose USER-* symbols to their owner.
    """
    from app.services.ingestion.service import upsert_prices, upsert_symbol

    n = 0
    syms = 0
    for tk, g in cleaned.groupby("ticker"):
        sym = upsert_symbol(db, str(tk), user_exchange(job.user_id), name=f"{tk} (user upload)", is_demo=False, provider_symbol=str(tk),
                            currency=str(g["currency"].iloc[0]) if "currency" in g.columns else "INR")
        syms += 1
        rows = []
        for r in g.itertuples(index=False):
            def val(name: str, r: Any = r) -> float | None:
                v = getattr(r, name, None)
                return None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)
            rows.append({"trade_date": r.date, "open": val("open"), "high": val("high"), "low": val("low"), "close": val("close"),
                         "adj_close": val("adj_close"), "volume": val("volume"),
                         "quality_flags": [f for f in str(getattr(r, "quality_flags", "")).split(";") if f]})
        n += upsert_prices(db, sym, rows, f"user_upload:{job.dataset_id}", False)
    return {"symbols": syms, "bars": n}


def _s(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, float) and np.isnan(v):
        return "NaN"
    return str(v)[:500]


def _jsonable(o: Any) -> Any:
    return json.loads(json.dumps(o, default=lambda x: x.isoformat() if isinstance(x, datetime) else str(x)))


def audit_report(db: Session, job: CleaningJob) -> dict[str, Any]:
    ds = db.get(Dataset, job.dataset_id)
    recs = db.scalars(select(CleaningAuditRecord).where(CleaningAuditRecord.cleaning_job_id == job.id).order_by(CleaningAuditRecord.id)).all()
    return {
        "report": "FinSight AI cleaning audit report",
        "generated_at": datetime.now(UTC).isoformat(),
        "dataset": {"id": ds.id if ds else None, "name": ds.name if ds else None, "sha256": ds.sha256 if ds else None,
                    "kind": ds.kind if ds else None, "is_demo": ds.is_demo if ds else None},
        "job": {"id": job.id, "status": job.status, "config": job.config, "pipeline_version": job.pipeline_version,
                "created_at": job.created_at.isoformat() if job.created_at else None},
        "summary": job.summary,
        "column_quality": job.column_quality,
        "semantics": "action=flagged means detected but NOT changed; corrected means the cleaned copy differs from the original; "
                     "rejected rows are excluded from the validated copy; merged duplicates are collapsed to the first occurrence.",
        "records": [{"row_index": r.row_index, "row_key": r.row_key, "column": r.column, "issue": r.issue, "severity": r.severity,
                     "action": r.action, "original_value": r.original_value, "corrected_value": r.corrected_value, "method": r.method,
                     "reason": r.reason} for r in recs],
    }


def user_exchange(user_id: int | None) -> str:
    return f"USER-{user_id or 0}"


def user_symbols(db: Session, user_id: int) -> list[Symbol]:
    return list(db.scalars(select(Symbol).where(Symbol.exchange == user_exchange(user_id))))
