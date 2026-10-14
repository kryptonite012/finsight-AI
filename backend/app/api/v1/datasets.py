from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from app.api.deps import DB, CurrentUser, Page
from app.core import ratelimit
from app.core.config import get_settings
from app.core.errors import AppError, NotFound
from app.core.events import audit
from app.models import CleaningAuditRecord, CleaningJob, Dataset, User
from app.schemas.common import JobRef
from app.security.safety import resolve_inside
from app.services.cleaning.engine import CleaningConfig
from app.services.cleaning.service import DatasetError, audit_report, preview, store_upload
from app.workers.queue import enqueue

router = APIRouter(tags=["datasets & cleaning"])


def dataset_out(d: Dataset) -> dict[str, Any]:
    return {"id": d.id, "name": d.name, "kind": d.kind, "original_filename": d.original_filename, "rows": d.row_count, "columns": d.columns,
            "column_mapping": d.column_mapping, "size_bytes": d.size_bytes, "sha256": d.sha256, "is_demo": d.is_demo, "origin": d.origin,
            "description": d.description, "owned": d.user_id is not None, "created_at": d.created_at.isoformat(), "validation": d.validation}


def get_dataset(db: DB, user: User, did: int) -> Dataset:
    d = db.get(Dataset, did)
    if d is None or (d.user_id is not None and d.user_id != user.id):
        raise NotFound("dataset not found")
    return d


@router.post("/datasets/upload", status_code=201)
async def upload(db: DB, user: CurrentUser, file: UploadFile = File(...), name: str | None = Form(None, max_length=200),
                 kind: Literal["ohlcv", "news", "labeled_news", "evidence", "generic"] | None = Form(None),
                 description: str = Form("", max_length=1000)) -> dict:
    ratelimit.check(f"upload:{user.id}", 30, 3600)
    limit = get_settings().upload_limit()
    raw = await file.read(limit + 1)
    if len(raw) > limit:
        raise AppError(f"File exceeds the {get_settings().max_upload_mb} MB limit", status_code=413, code="too_large")
    if file.content_type and file.content_type not in ("text/csv", "application/vnd.ms-excel", "text/plain", "application/octet-stream",
                                                       "text/tab-separated-values"):
        raise AppError(f"Unsupported content type {file.content_type}; upload a CSV file", status_code=415, code="unsupported_type")
    try:
        d = store_upload(db, user_id=user.id, filename=file.filename or "upload.csv", raw=raw, name=name, kind=kind, description=description)
    except DatasetError as e:
        raise AppError(str(e), status_code=422, code="invalid_dataset")
    audit(db, "dataset.upload", user_id=user.id, resource_type="dataset", resource_id=d.id, details={"rows": d.row_count, "kind": d.kind})
    db.commit()
    return {"dataset": dataset_out(d), "preview": preview(d, 20)}


@router.get("/datasets")
def list_datasets(db: DB, user: CurrentUser, page: Page = Depends()) -> dict:
    stmt = select(Dataset).where(or_(Dataset.user_id == user.id, Dataset.user_id.is_(None))).order_by(Dataset.created_at.desc())
    return page.apply(db, stmt, dataset_out)


@router.get("/datasets/{did}")
def get_ds(did: int, db: DB, user: CurrentUser) -> dict:
    return dataset_out(get_dataset(db, user, did))


@router.get("/datasets/{did}/preview")
def ds_preview(did: int, db: DB, user: CurrentUser, limit: int = Query(50, ge=1, le=500)) -> dict:
    return preview(get_dataset(db, user, did), limit)


class DatasetPatch(BaseModel):
    name: str | None = Field(None, max_length=200)
    kind: Literal["ohlcv", "news", "labeled_news", "evidence", "generic"] | None = None
    column_mapping: dict[str, str] | None = None
    description: str | None = Field(None, max_length=1000)


@router.patch("/datasets/{did}")
def patch_ds(did: int, body: DatasetPatch, db: DB, user: CurrentUser) -> dict:
    d = get_dataset(db, user, did)
    if d.user_id is None:
        raise AppError("Sample datasets are read-only; set a column mapping on the cleaning job instead", status_code=403, code="forbidden")
    allowed = {"date", "ticker", "open", "high", "low", "close", "adj_close", "volume", "currency", "title", "body", "published_at",
               "publisher", "url", "label", ""}
    if body.column_mapping is not None:
        bad = {k: v for k, v in body.column_mapping.items() if v not in allowed or k not in d.columns}
        if bad:
            raise AppError(f"Invalid column mapping entries: {bad}", status_code=422, code="validation_error")
        d.column_mapping = body.column_mapping
    for k in ("name", "kind", "description"):
        v = getattr(body, k)
        if v is not None:
            setattr(d, k, v)
    db.commit()
    return dataset_out(d)


@router.delete("/datasets/{did}", status_code=204)
def delete_ds(did: int, db: DB, user: CurrentUser) -> None:
    d = get_dataset(db, user, did)
    if d.user_id is None:
        raise AppError("Sample datasets cannot be deleted", status_code=403, code="forbidden")
    p = resolve_inside(get_settings().uploads_dir, Path(d.storage_path))
    db.delete(d)
    audit(db, "dataset.delete", user_id=user.id, resource_type="dataset", resource_id=did)
    db.commit()
    p.unlink(missing_ok=True)


# -------------------------------------------------------------------------------- cleaning
@router.get("/cleaning/rules/defaults")
def rule_defaults(_: CurrentUser) -> dict:
    return {"defaults": asdict(CleaningConfig()), "docs": {
        "missing_price_strategy": "flag (default): report only | ffill_limited: forward-fill a missing field inside an observed session "
                                  "(never a missing session) | drop_row: remove rows without a close",
        "volume_missing_strategy": "flag | median (per-ticker median imputation, marked imputed)",
        "hampel_window/hampel_sigmas": "robust return-outlier test; with repair_bad_ticks, spikes that immediately revert are repaired",
        "extreme_return_threshold": "large moves are flagged and kept unless they revert (probable genuine events)",
        "corporate_actions": "explicit [{ticker, ex_date, ratio}] back-adjusts prices; otherwise only flagged",
        "holidays": "ISO dates excluded from the missing-session calendar",
    }}


class CleaningIn(BaseModel):
    dataset_id: int
    rules: dict[str, Any] = Field(default_factory=dict)
    column_mapping: dict[str, str] | None = None
    import_to_market: bool = False


def job_out(c: CleaningJob, ds: Dataset | None = None) -> dict[str, Any]:
    return {"id": c.id, "dataset_id": c.dataset_id, "dataset_name": ds.name if ds else None, "job_id": c.job_id, "status": c.status,
            "config": c.config, "summary": c.summary, "column_quality": c.column_quality, "charts": c.charts, "error": c.error,
            "pipeline_version": c.pipeline_version, "duration_ms": c.duration_ms, "created_at": c.created_at.isoformat(),
            "has_outputs": bool(c.cleaned_path)}


@router.post("/cleaning/jobs", response_model=JobRef, status_code=202)
def create_cleaning(body: CleaningIn, db: DB, user: CurrentUser) -> JobRef:
    d = get_dataset(db, user, body.dataset_id)
    try:
        CleaningConfig.from_dict(body.rules)
    except (TypeError, ValueError) as e:
        raise AppError(f"Invalid cleaning rules: {e}", status_code=422, code="validation_error")
    cj = CleaningJob(user_id=user.id, dataset_id=d.id, status="queued",
                     config={"rules": body.rules, "column_mapping": body.column_mapping, "import_to_market": body.import_to_market})
    db.add(cj)
    db.flush()
    job = enqueue(db, "cleaning", {"cleaning_job_id": cj.id}, user_id=user.id, title=f"Clean dataset '{d.name}'", resource_ref=f"cleaning:{cj.id}")
    cj.job_id = job.id
    audit(db, "cleaning.start", user_id=user.id, resource_type="cleaning_job", resource_id=cj.id)
    db.commit()
    return JobRef(job_id=job.id, status=job.status, resource_id=cj.id)


def get_cj(db: DB, user: User, cid: int) -> CleaningJob:
    c = db.get(CleaningJob, cid)
    if c is None or c.user_id != user.id:
        raise NotFound("cleaning job not found")
    return c


@router.get("/cleaning/jobs")
def list_cleaning(db: DB, user: CurrentUser, page: Page = Depends()) -> dict:
    stmt = select(CleaningJob, Dataset).join(Dataset, Dataset.id == CleaningJob.dataset_id).where(CleaningJob.user_id == user.id).order_by(CleaningJob.id.desc())
    res = page.apply(db, stmt, lambda r: r)
    res["items"] = [job_out(c, d) | {"charts": None} for c, d in res["items"]]
    return res


@router.get("/cleaning/jobs/{cid}")
def get_cleaning(cid: int, db: DB, user: CurrentUser) -> dict:
    c = get_cj(db, user, cid)
    return job_out(c, db.get(Dataset, c.dataset_id))


@router.get("/cleaning/jobs/{cid}/audit")
def cleaning_audit(cid: int, db: DB, user: CurrentUser, page: Page = Depends(), issue: str | None = Query(None, max_length=60),
                   action: Literal["flagged", "corrected", "rejected", "merged"] | None = None,
                   severity: Literal["info", "warning", "error"] | None = None) -> dict:
    get_cj(db, user, cid)
    stmt = select(CleaningAuditRecord).where(CleaningAuditRecord.cleaning_job_id == cid)
    if issue:
        stmt = stmt.where(CleaningAuditRecord.issue == issue)
    if action:
        stmt = stmt.where(CleaningAuditRecord.action == action)
    if severity:
        stmt = stmt.where(CleaningAuditRecord.severity == severity)
    return page.apply(db, stmt.order_by(CleaningAuditRecord.id), lambda r: {
        "id": r.id, "row_index": r.row_index, "row_key": r.row_key, "column": r.column, "issue": r.issue, "severity": r.severity,
        "action": r.action, "original_value": r.original_value, "corrected_value": r.corrected_value, "method": r.method, "reason": r.reason})


@router.get("/cleaning/jobs/{cid}/report")
def cleaning_report(cid: int, db: DB, user: CurrentUser) -> Response:
    c = get_cj(db, user, cid)
    if c.status != "succeeded":
        raise AppError("Report is available after the job succeeds", status_code=409, code="not_ready")
    return Response(json.dumps(audit_report(db, c), indent=1, default=str), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="cleaning_audit_{cid}.json"'})


@router.get("/cleaning/jobs/{cid}/download")
def cleaning_download(cid: int, db: DB, user: CurrentUser, which: Literal["cleaned", "validated"] = "cleaned") -> FileResponse:
    c = get_cj(db, user, cid)
    path = c.cleaned_path if which == "cleaned" else c.validated_path
    if not path:
        raise AppError("Output not available yet", status_code=409, code="not_ready")
    p = resolve_inside(get_settings().outputs_dir, Path(path))
    return FileResponse(p, media_type="text/csv", filename=f"{which}_{cid}.csv")


@router.get("/cleaning/jobs/{cid}/preview")
def cleaning_preview(cid: int, db: DB, user: CurrentUser, which: Literal["cleaned", "validated"] = "cleaned",
                     limit: int = Query(50, ge=1, le=500), flagged_only: bool = False) -> dict:
    c = get_cj(db, user, cid)
    path = c.cleaned_path if which == "cleaned" else c.validated_path
    if not path:
        raise AppError("Output not available yet", status_code=409, code="not_ready")
    df = pd.read_csv(resolve_inside(get_settings().outputs_dir, Path(path)), dtype=str, keep_default_na=False)
    if flagged_only and "quality_flags" in df.columns:
        df = df[df["quality_flags"] != ""]
    return {"columns": list(df.columns), "rows": df.head(limit).to_dict(orient="records"), "total_rows": len(df)}
