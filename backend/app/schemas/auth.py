from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.common import ApiModel, Email


class LoginRequest(BaseModel):
    email: Email
    password: str = Field(min_length=1, max_length=256)


class RouteRef(ApiModel):
    id: int
    code: str
    name: str


class MeOut(BaseModel):
    id: int
    email: str
    full_name: str
    role: str
    permissions: list[str]
    routes: list[RouteRef]


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105
    expires_in: int


class LoginOut(TokenOut):
    user: MeOut


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=10, max_length=256)


class UserOut(ApiModel):
    id: int
    email: str
    full_name: str
    role: str
    is_active: bool
    routes: list[RouteRef]
    last_login_at: datetime | None
    created_at: datetime
