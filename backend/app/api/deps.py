from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

import jwt
from fastapi import Depends, Query, Request
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.errors import Forbidden, NotFound, Unauthorized
from app.db.session import get_db
from app.models import User
from app.security.tokens import decode_access_token

DB = Annotated[Session, Depends(get_db)]


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def get_current_user(request: Request, db: DB) -> User:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise Unauthorized("Missing bearer token")
    try:
        payload = decode_access_token(auth.split(" ", 1)[1].strip())
    except jwt.ExpiredSignatureError:
        raise Unauthorized("Access token expired", code="token_expired")
    except jwt.PyJWTError:
        raise Unauthorized("Invalid access token")
    user = db.get(User, int(payload["sub"]))
    if user is None or not user.is_active:
        raise Unauthorized("User not found or disabled")
    request.state.user_id = user.id
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_role(*roles: str) -> Callable[..., User]:
    def dep(user: CurrentUser) -> User:
        if user.role not in roles:
            raise Forbidden(f"Requires role: {', '.join(roles)}")
        return user

    return dep


class Page:
    def __init__(self, page: int = Query(1, ge=1, le=100000), page_size: int = Query(25, ge=1, le=200)):
        self.page = page
        self.page_size = page_size

    def apply(self, db: Session, stmt: Select[Any], mapper: Callable[[Any], Any] = lambda x: x) -> dict[str, Any]:
        total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
        rows = db.execute(stmt.limit(self.page_size).offset((self.page - 1) * self.page_size)).all()
        items = [mapper(r[0] if len(r) == 1 else r) for r in rows]
        return {"items": items, "total": int(total), "page": self.page, "page_size": self.page_size,
                "pages": (int(total) + self.page_size - 1) // self.page_size}


def owned(obj: Any, user: User, what: str = "resource") -> Any:
    """Ownership check: 404 for objects that don't exist *or* belong to someone else (no existence leak)."""
    if obj is None or getattr(obj, "user_id", None) != user.id:
        raise NotFound(f"{what} not found")
    return obj
