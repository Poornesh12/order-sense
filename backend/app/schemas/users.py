from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import Email

RoleCode = Literal["orderer", "manager", "admin"]


class UserCreate(BaseModel):
    email: Email
    full_name: str = Field(min_length=1, max_length=128)
    role: RoleCode
    password: str = Field(min_length=10, max_length=256)
    route_ids: list[int] = Field(default_factory=list)


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=128)
    role: RoleCode | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=10, max_length=256)


class UserRoutesUpdate(BaseModel):
    route_ids: list[int]
