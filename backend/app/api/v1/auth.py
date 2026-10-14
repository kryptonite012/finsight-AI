"""Authentication: short-lived JWT access tokens (memory only in the browser) + rotating refresh tokens in an
HttpOnly, SameSite=Strict cookie scoped to /api/v1/auth. Refresh/logout require a double-submit CSRF token.
Refresh-token reuse revokes the whole token family."""

from __future__ import annotations

import secrets
from datetime import timedelta

from fastapi import APIRouter, Request, Response
from sqlalchemy import func, select, update

from app.api.deps import DB, CurrentUser, client_ip
from app.core import ratelimit
from app.core.config import get_settings
from app.core.errors import AppError, Conflict, Forbidden, ServiceUnavailable, Unauthorized
from app.core.events import audit
from app.db.base import utcnow
from app.models import PasswordResetToken, RefreshToken, User, UserPreferences, Watchlist
from app.schemas.common import (
    LoginIn,
    Message,
    PasswordChangeIn,
    Preferences,
    PreferencesPatch,
    ProfileIn,
    RegisterIn,
    ResetConfirmIn,
    ResetRequestIn,
    TokenOut,
    UserOut,
)
from app.security.passwords import hash_password, needs_rehash, password_problems, verify_password
from app.security.tokens import (
    constant_time_equals,
    create_access_token,
    hash_token,
    new_csrf_token,
    new_opaque_token,
)

router = APIRouter(prefix="/auth", tags=["auth"])
REFRESH_COOKIE = "fs_refresh"
CSRF_COOKIE = "fs_csrf"
CSRF_HEADER = "x-csrf-token"


def _set_session_cookies(resp: Response, refresh: str) -> None:
    s = get_settings()
    max_age = s.refresh_token_days * 86400
    resp.set_cookie(REFRESH_COOKIE, refresh, max_age=max_age, httponly=True, secure=s.cookie_secure, samesite="strict",
                    path=f"{s.api_prefix}/auth")
    resp.set_cookie(CSRF_COOKIE, new_csrf_token(), max_age=max_age, httponly=False, secure=s.cookie_secure, samesite="strict", path="/")


def _clear_cookies(resp: Response) -> None:
    s = get_settings()
    resp.delete_cookie(REFRESH_COOKIE, path=f"{s.api_prefix}/auth")
    resp.delete_cookie(CSRF_COOKIE, path="/")


def _issue(db: DB, user: User, resp: Response, request: Request, family: str | None = None) -> TokenOut:
    s = get_settings()
    refresh = new_opaque_token()
    now = utcnow()
    db.add(RefreshToken(user_id=user.id, token_hash=hash_token(refresh), family_id=family or secrets.token_hex(16), issued_at=now,
                        expires_at=now + timedelta(days=s.refresh_token_days), user_agent=request.headers.get("user-agent", "")[:300]))
    request.state.new_refresh_hash = hash_token(refresh)
    access, exp = create_access_token(user.id, user.role)
    _set_session_cookies(resp, refresh)
    return TokenOut(access_token=access, expires_at=exp, user=UserOut.model_validate(user))


def _check_csrf(request: Request) -> None:
    if not constant_time_equals(request.cookies.get(CSRF_COOKIE), request.headers.get(CSRF_HEADER)):
        raise AppError("CSRF token missing or invalid", status_code=403, code="csrf_failed")


def ensure_preferences(db: DB, user: User) -> UserPreferences:
    if user.preferences is None:
        user.preferences = UserPreferences(user_id=user.id, settings=Preferences().model_dump())
        db.flush()
    return user.preferences


@router.post("/register", response_model=TokenOut, status_code=201)
def register(body: RegisterIn, request: Request, response: Response, db: DB) -> TokenOut:
    s = get_settings()
    ratelimit.check(f"register:{client_ip(request)}", 10, 3600)
    problems = password_problems(body.password, s.password_min_length)
    if problems:
        raise AppError("Password " + "; ".join(problems), status_code=422, code="weak_password")
    email = body.email.lower().strip()
    if db.scalar(select(User.id).where(func.lower(User.email) == email)):
        raise Conflict("An account with this email already exists")
    is_first = (db.scalar(select(func.count(User.id)).where(User.is_demo.is_(False))) or 0) == 0
    admins = s.admin_email_set
    make_admin = email.lower() in admins if admins else is_first and s.first_user_is_admin
    user = User(email=email, full_name=body.full_name.strip(), password_hash=hash_password(body.password),
                role="admin" if make_admin else "user")
    db.add(user)
    db.flush()
    ensure_preferences(db, user)
    db.add(Watchlist(user_id=user.id, name="My watchlist"))
    out = _issue(db, user, response, request)
    audit(db, "auth.register", user_id=user.id, resource_type="user", resource_id=user.id, ip=client_ip(request),
          details={"role": user.role})
    db.commit()
    return out


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, request: Request, response: Response, db: DB) -> TokenOut:
    s = get_settings()
    ip = client_ip(request)
    ratelimit.check(f"login:{ip}", s.rate_limit_login_per_minute, 60)
    ratelimit.check(f"login-email:{body.email.lower()}", s.rate_limit_login_per_minute, 60)
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    now = utcnow()
    if user and user.locked_until and user.locked_until > now:
        audit(db, "auth.login", user_id=user.id, ip=ip, outcome="failure", details={"reason": "locked"})
        db.commit()
        raise Unauthorized("Account temporarily locked after repeated failures. Try again later.", code="account_locked")
    if user is None or not verify_password(body.password, user.password_hash) or not user.is_active:
        if user:
            user.failed_logins += 1
            # The shared public demo account is never locked, so nobody can lock others out of it.
            if user.failed_logins >= 5 and not user.is_demo:
                user.locked_until = now + timedelta(minutes=15)
                user.failed_logins = 0
            audit(db, "auth.login", user_id=user.id, ip=ip, outcome="failure", details={"reason": "bad_credentials"})
            db.commit()
        raise Unauthorized("Invalid email or password", code="invalid_credentials")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = now
    ensure_preferences(db, user)
    out = _issue(db, user, response, request)
    audit(db, "auth.login", user_id=user.id, ip=ip)
    db.commit()
    return out


@router.post("/refresh", response_model=TokenOut)
def refresh(request: Request, response: Response, db: DB) -> TokenOut:
    _check_csrf(request)
    raw = request.cookies.get(REFRESH_COOKIE)
    if not raw:
        raise Unauthorized("No refresh session")
    rt = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw)))
    now = utcnow()
    if rt is None:
        _clear_cookies(response)
        raise Unauthorized("Invalid refresh session")
    if rt.revoked_at is not None:
        db.execute(update(RefreshToken).where(RefreshToken.family_id == rt.family_id, RefreshToken.revoked_at.is_(None)).values(revoked_at=now))
        audit(db, "auth.refresh_reuse_detected", user_id=rt.user_id, ip=client_ip(request), outcome="failure")
        db.commit()
        raise Unauthorized("Refresh token reuse detected; all sessions in this family were revoked", code="token_reuse")
    if rt.expires_at < now:
        raise Unauthorized("Refresh session expired")
    user = db.get(User, rt.user_id)
    if user is None or not user.is_active:
        raise Unauthorized("User disabled")
    out = _issue(db, user, response, request, family=rt.family_id)
    rt.revoked_at = now
    rt.replaced_by = getattr(request.state, "new_refresh_hash", None)
    db.commit()
    return out


@router.post("/logout", response_model=Message)
def logout(request: Request, response: Response, db: DB) -> Message:
    _check_csrf(request)
    raw = request.cookies.get(REFRESH_COOKIE)
    if raw:
        rt = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw)))
        if rt and rt.revoked_at is None:
            rt.revoked_at = utcnow()
            audit(db, "auth.logout", user_id=rt.user_id, ip=client_ip(request))
    db.commit()
    _clear_cookies(response)
    return Message(message="Logged out")


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


@router.patch("/me", response_model=UserOut)
def update_profile(body: ProfileIn, user: CurrentUser, db: DB) -> UserOut:
    user.full_name = body.full_name.strip()
    audit(db, "user.profile_update", user_id=user.id)
    db.commit()
    return UserOut.model_validate(user)


@router.post("/password", response_model=Message)
def change_password(body: PasswordChangeIn, request: Request, user: CurrentUser, db: DB) -> Message:
    ratelimit.check(f"pwchange:{user.id}", 5, 300)
    if user.is_demo:
        raise Forbidden("The shared demo account's password cannot be changed. Create your own free account instead.")
    if not verify_password(body.current_password, user.password_hash):
        audit(db, "auth.password_change", user_id=user.id, ip=client_ip(request), outcome="failure")
        db.commit()
        raise AppError("Current password is incorrect", status_code=400, code="bad_password")
    problems = password_problems(body.new_password, get_settings().password_min_length)
    if problems:
        raise AppError("Password " + "; ".join(problems), status_code=422, code="weak_password")
    user.password_hash = hash_password(body.new_password)
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)).values(revoked_at=utcnow()))
    audit(db, "auth.password_change", user_id=user.id, ip=client_ip(request))
    db.commit()
    return Message(message="Password changed. Other sessions were signed out.")


@router.post("/password-reset/request")
def reset_request(body: ResetRequestIn, request: Request, db: DB) -> dict:
    """Development workflow: without SMTP the token is returned in the response (clearly marked). In production
    without email delivery this endpoint refuses rather than pretending to send an email."""
    s = get_settings()
    ratelimit.check(f"reset:{client_ip(request)}", 5, 3600)
    if s.app_env == "production":
        raise ServiceUnavailable("Password reset email delivery is not configured on this server. Contact support.")
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    resp: dict = {"message": "If the account exists, a reset token has been generated.", "development_mode": True}
    if user:
        tok = new_opaque_token()
        db.add(PasswordResetToken(user_id=user.id, token_hash=hash_token(tok), expires_at=utcnow() + timedelta(minutes=30)))
        audit(db, "auth.password_reset_request", user_id=user.id, ip=client_ip(request))
        db.commit()
        resp["dev_reset_token"] = tok
        resp["note"] = "DEVELOPMENT ONLY: email delivery is not configured, so the token is shown here. Expires in 30 minutes."
    return resp


@router.post("/password-reset/confirm", response_model=Message)
def reset_confirm(body: ResetConfirmIn, request: Request, db: DB) -> Message:
    ratelimit.check(f"reset-confirm:{client_ip(request)}", 10, 3600)
    prt = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_token(body.token)))
    if prt is None or prt.used_at is not None or prt.expires_at < utcnow():
        raise AppError("Reset token is invalid or expired", status_code=400, code="invalid_token")
    problems = password_problems(body.new_password, get_settings().password_min_length)
    if problems:
        raise AppError("Password " + "; ".join(problems), status_code=422, code="weak_password")
    user = db.get(User, prt.user_id)
    user.password_hash = hash_password(body.new_password)
    user.locked_until = None
    prt.used_at = utcnow()
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)).values(revoked_at=utcnow()))
    audit(db, "auth.password_reset", user_id=user.id, ip=client_ip(request))
    db.commit()
    return Message(message="Password updated. Please sign in.")


@router.get("/preferences", response_model=Preferences)
def get_preferences(user: CurrentUser, db: DB) -> Preferences:
    p = ensure_preferences(db, user)
    db.commit()
    return Preferences(**{**Preferences().model_dump(), **(p.settings or {})})


@router.patch("/preferences", response_model=Preferences)
def patch_preferences(body: PreferencesPatch, user: CurrentUser, db: DB) -> Preferences:
    from app.services.portfolio.costs import load_schedules

    p = ensure_preferences(db, user)
    merged = {**Preferences().model_dump(), **(p.settings or {}), **body.model_dump(exclude_unset=True)}
    prefs = Preferences(**merged)  # full validation incl. cross-field rules
    if prefs.cost_schedule not in load_schedules() or prefs.cost_schedule.startswith("__"):
        raise AppError(f"Unknown cost schedule '{prefs.cost_schedule}'", status_code=422, code="validation_error")
    if prefs.default_watchlist_id is not None:
        wl = db.get(Watchlist, prefs.default_watchlist_id)
        if wl is None or wl.user_id != user.id:
            raise AppError("default_watchlist_id does not belong to you", status_code=422, code="validation_error")
    p.settings = prefs.model_dump()
    audit(db, "user.preferences_update", user_id=user.id, details={"changed": sorted(body.model_dump(exclude_unset=True))})
    db.commit()
    return prefs
