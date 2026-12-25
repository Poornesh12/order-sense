"""Personal access tokens for MCP clients (spec 05, Req 9.3).

`osk_<prefix>_<secret>`: shown once, stored as SHA-256. A token carries a subset of its owner's
permissions and an expiry (at most 90 days); at use, the owner is re-read and the token's permissions are
intersected with the owner's current ones, so removing a role or deactivating the user takes effect."""

import hashlib
import secrets
from dataclasses import replace
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentUser
from app.core.exceptions import AppError, ValidationAppError
from app.core.time import now
from app.crud.users import to_current_user
from app.models import PersonalAccessToken, User

MAX_DAYS = 90
MAX_TOKENS = 20


class TokenInvalidError(AppError):
    status_code, code = 401, "TOKEN_INVALID"


class TokenExpiredError(AppError):
    status_code, code = 401, "TOKEN_EXPIRED"


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


async def create(
    db: AsyncSession, actor: CurrentUser, name: str, permissions: list[str], days: int
) -> tuple[PersonalAccessToken, str]:
    if not 1 <= days <= MAX_DAYS:
        raise ValidationAppError(f"Expiry must be 1 to {MAX_DAYS} days")
    wanted = sorted(set(permissions))
    extra = [p for p in wanted if not actor.can(p)]
    if not wanted or extra:
        raise ValidationAppError("Choose some of your own permissions", {"not_yours": extra})
    active = await db.scalar(
        select(func.count())
        .select_from(PersonalAccessToken)
        .where(
            PersonalAccessToken.user_id == actor.id,
            PersonalAccessToken.revoked_at.is_(None),
            PersonalAccessToken.expires_at > now(),
        )
    )
    if (active or 0) >= MAX_TOKENS:
        raise ValidationAppError(f"At most {MAX_TOKENS} active tokens")
    prefix = secrets.token_hex(4)
    raw = f"osk_{prefix}_{secrets.token_urlsafe(32)}"
    token = PersonalAccessToken(
        user_id=actor.id,
        name=name.strip()[:80],
        token_hash=hash_token(raw),
        prefix=prefix,
        permissions=wanted,
        expires_at=now() + timedelta(days=days),
        created_at=now(),
    )
    db.add(token)
    await db.flush()
    return token, raw


async def resolve(db: AsyncSession, raw: str | None) -> tuple[CurrentUser, PersonalAccessToken]:
    """Bearer token → (owner narrowed to the token's permissions, token). Raises 401 errors."""
    if not raw or not raw.startswith("osk_"):
        raise TokenInvalidError("Missing or malformed access token")
    token = await db.scalar(
        select(PersonalAccessToken).where(PersonalAccessToken.token_hash == hash_token(raw))
    )
    if token is None or token.revoked_at is not None:
        raise TokenInvalidError("Unknown or revoked access token")
    if token.expires_at <= now():
        raise TokenExpiredError("This access token has expired")
    user = await db.get(User, token.user_id)
    if user is None or not user.is_active:
        raise TokenInvalidError("The token's user is inactive")
    actor = to_current_user(user)
    token.last_used_at = now()
    return replace(actor, permissions=frozenset(actor.permissions & set(token.permissions))), token


def token_out(t: PersonalAccessToken) -> dict:
    return {
        "id": t.id,
        "name": t.name,
        "prefix": t.prefix,
        "permissions": list(t.permissions),
        "created_at": t.created_at,
        "expires_at": t.expires_at,
        "last_used_at": t.last_used_at,
        "revoked_at": t.revoked_at,
        "active": t.revoked_at is None and t.expires_at > now(),
    }
