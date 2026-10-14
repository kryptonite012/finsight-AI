"""Application events, notifications and audit logging helpers."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import request_id_var
from app.db.base import utcnow
from app.models import AppEvent, AuditLog, Notification


def emit_event(db: Session, user_id: int | None, event_type: str, payload: dict[str, Any]) -> None:
    db.add(AppEvent(user_id=user_id, event_type=event_type, payload=payload, created_at=utcnow()))


def notify(
    db: Session,
    user_id: int,
    title: str,
    body: str = "",
    *,
    kind: str = "system",
    severity: str = "info",
    link: str | None = None,
) -> Notification:
    n = Notification(
        user_id=user_id, title=title[:200], body=body, kind=kind, severity=severity, link=link, created_at=utcnow()
    )
    db.add(n)
    db.flush()
    emit_event(
        db,
        user_id,
        "notification",
        {"id": n.id, "title": n.title, "body": body, "severity": severity, "link": link, "kind": kind},
    )
    return n


def audit(
    db: Session,
    action: str,
    *,
    user_id: int | None = None,
    resource_type: str = "",
    resource_id: str | int = "",
    details: dict[str, Any] | None = None,
    ip: str = "",
    outcome: str = "success",
) -> None:
    db.add(
        AuditLog(
            user_id=user_id,
            at=utcnow(),
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id),
            details=details or {},
            ip=ip,
            request_id=request_id_var.get() or "",
            outcome=outcome,
        )
    )
