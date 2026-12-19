"""Importing this package registers every model on Base.metadata (used by Alembic autogenerate)."""

from app.models.audit import AuditEvent
from app.models.auth import (
    LoginAttempt,
    Permission,
    RefreshToken,
    Role,
    Route,
    User,
    role_permissions,
    user_route_access,
)
from app.models.base import Base

__all__ = [
    "AuditEvent",
    "Base",
    "LoginAttempt",
    "Permission",
    "RefreshToken",
    "Role",
    "Route",
    "User",
    "role_permissions",
    "user_route_access",
]
