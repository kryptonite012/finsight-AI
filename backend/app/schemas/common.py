from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Paginated(BaseModel):
    items: list[Any]
    total: int
    page: int
    page_size: int
    pages: int


class Message(BaseModel):
    message: str


class JobRef(BaseModel):
    job_id: int
    status: str
    resource_id: int | None = None


# ----------------------------------------------------------------- auth / users
class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=256)
    full_name: str = Field(default="", max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class UserOut(ORM):
    id: int
    email: str
    full_name: str
    role: str
    is_demo: bool
    email_verified: bool
    created_at: datetime
    last_login_at: datetime | None = None


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    user: UserOut


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=10, max_length=256)


class ResetRequestIn(BaseModel):
    email: EmailStr


class ResetConfirmIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    new_password: str = Field(min_length=10, max_length=256)


class ProfileIn(BaseModel):
    full_name: str = Field(max_length=200)


class Preferences(BaseModel):
    """Validated user preferences (server-side source of truth)."""

    theme: Literal["dark", "light", "system"] = "dark"
    default_market: Literal["demo", "real"] = "demo"
    default_benchmark: str = "DEMO50"
    default_watchlist_id: int | None = None
    refresh_interval_seconds: int = Field(60, ge=15, le=3600)
    max_position_weight: float = Field(0.25, gt=0, le=1)
    cash_reserve: float = Field(0.0, ge=0, lt=1)
    max_turnover: float | None = Field(None, gt=0, le=1)
    gate_enabled: bool = True
    c_low: float = Field(0.4, ge=0, le=1)  # research paper Table 6 gate bounds
    c_high: float = Field(0.8, ge=0, le=1)
    g_min: float = Field(0.3, ge=0, le=1)
    c_no_news: float = Field(0.75, ge=0, le=1)
    half_life_days: float = Field(3.0, gt=0, le=60)
    cost_schedule: str = "in_equity_delivery"
    slippage_bps: float = Field(5.0, ge=0, le=200)
    notify_in_app: bool = True
    notify_email: bool = False
    default_capital: float = Field(1_000_000, gt=0, le=1e12)
    compact_tables: bool = False

    @field_validator("c_high")
    @classmethod
    def _gate_order(cls, v: float, info: Any) -> float:
        lo = info.data.get("c_low")
        if lo is not None and v <= lo:
            raise ValueError("c_high must be greater than c_low")
        return v


class PreferencesPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    theme: Literal["dark", "light", "system"] | None = None
    default_market: Literal["demo", "real"] | None = None
    default_benchmark: str | None = Field(None, max_length=40)
    default_watchlist_id: int | None = None
    refresh_interval_seconds: int | None = None
    max_position_weight: float | None = None
    cash_reserve: float | None = None
    max_turnover: float | None = None
    gate_enabled: bool | None = None
    c_low: float | None = None
    c_high: float | None = None
    g_min: float | None = None
    c_no_news: float | None = None
    half_life_days: float | None = None
    cost_schedule: str | None = Field(None, max_length=60)
    slippage_bps: float | None = None
    notify_in_app: bool | None = None
    notify_email: bool | None = None
    default_capital: float | None = None
    compact_tables: bool | None = None
