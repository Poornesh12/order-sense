import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import transaction
from app.core.dependencies import CurrentUser
from app.core.exceptions import AccountLockedError, InvalidCredentialsError, UnauthenticatedError
from app.core.security import (
    create_access_token,
    hash_password,
    hash_token,
    new_refresh_token,
    verify_password,
)
from app.core.time import now
from app.crud import users as users_crud
from app.models import LoginAttempt, RefreshToken, User

LOCKOUT_WINDOW = timedelta(minutes=15)
LOCKOUT_FAILURES = 5
# Two tabs (or a double-fired request) can refresh with the same cookie at the same moment. A replay
# within this window of the token's rotation is treated as that race, not as theft.
REUSE_GRACE = timedelta(seconds=10)


@dataclass
class Session:
    access_token: str
    expires_in: int
    refresh_token: str
    user: CurrentUser


def _issue_refresh(
    db: AsyncSession, user_id: int, family_id: uuid.UUID, user_agent: str | None, ip: str | None
) -> tuple[RefreshToken, str]:
    raw = new_refresh_token()
    token = RefreshToken(
        id=uuid.uuid4(),
        user_id=user_id,
        family_id=family_id,
        token_hash=hash_token(raw),
        expires_at=now() + timedelta(days=get_settings().refresh_token_ttl_days),
        user_agent=(user_agent or "")[:255] or None,
        ip=ip,
    )
    db.add(token)
    return token, raw


async def login(
    db: AsyncSession, email: str, password: str, user_agent: str | None, ip: str | None
) -> Session:
    email_lower = email.lower()
    async with transaction(db):
        failures = await users_crud.recent_failed_logins(db, email_lower, now() - LOCKOUT_WINDOW)
        if failures >= LOCKOUT_FAILURES:
            raise AccountLockedError("Too many failed sign-in attempts. Try again in 15 minutes.")

        user = await users_crud.get_by_email(db, email)
        valid = verify_password(password, user.password_hash if user else None)
        success = bool(valid and user and user.is_active)
        db.add(LoginAttempt(email_lower=email_lower, attempted_at=now(), success=success))
        if not success or user is None:
            failed = True
        else:
            failed = False
            user.last_login_at = now()
            _, raw = _issue_refresh(db, user.id, uuid.uuid4(), user_agent, ip)
            current = users_crud.to_current_user(user)
    # The failed attempt is committed before we raise, so it counts towards the lockout.
    if failed:
        raise InvalidCredentialsError("Email or password is incorrect")
    access, ttl = create_access_token(current.id, current.role)
    return Session(access, ttl, raw, current)


async def refresh(db: AsyncSession, raw_token: str | None, user_agent: str | None, ip: str | None) -> Session:
    if not raw_token:
        raise UnauthenticatedError("No refresh token")
    reuse_detected = False
    async with transaction(db):
        token = await db.scalar(
            select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw_token)).with_for_update()
        )
        if token is None or token.expires_at <= now():
            raise UnauthenticatedError("Refresh token invalid or expired")
        in_grace = (
            token.revoked_at is not None
            and token.replaced_by_id is not None
            and now() - token.revoked_at <= REUSE_GRACE
        )
        if token.revoked_at is not None and not in_grace:
            # Reuse of a rotated token: assume theft, kill the whole family.
            await db.execute(
                update(RefreshToken)
                .where(RefreshToken.family_id == token.family_id, RefreshToken.revoked_at.is_(None))
                .values(revoked_at=now())
            )
            reuse_detected = True
        else:
            user = await db.get(User, token.user_id)
            if user is None or not user.is_active:
                token.revoked_at = now()
                raise UnauthenticatedError("User inactive")
            new_token, raw = _issue_refresh(db, user.id, token.family_id, user_agent, ip)
            if not in_grace:
                token.revoked_at = now()
                token.replaced_by_id = new_token.id
            current = users_crud.to_current_user(user)
    if reuse_detected:
        raise UnauthenticatedError("Refresh token reuse detected")
    access, ttl = create_access_token(current.id, current.role)
    return Session(access, ttl, raw, current)


async def logout(db: AsyncSession, raw_token: str | None) -> None:
    if not raw_token:
        return
    async with transaction(db):
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.token_hash == hash_token(raw_token), RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now())
        )


async def revoke_all_tokens(db: AsyncSession, user_id: int, keep_hash: str | None = None) -> None:
    """Revoke a user's refresh tokens (call inside a transaction)."""
    stmt = update(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
    if keep_hash:
        stmt = stmt.where(RefreshToken.token_hash != keep_hash)
    await db.execute(stmt.values(revoked_at=now()))


async def change_password(
    db: AsyncSession, actor: CurrentUser, current_password: str, new_password: str, raw_refresh: str | None
) -> None:
    from app.services import audit

    async with transaction(db):
        user = await db.get(User, actor.id, with_for_update={"of": User})
        if user is None or not verify_password(current_password, user.password_hash):
            raise InvalidCredentialsError("Current password is incorrect")
        user.password_hash = hash_password(new_password)
        await revoke_all_tokens(db, user.id, keep_hash=hash_token(raw_refresh) if raw_refresh else None)
        await audit.record(db, actor, "user.password_changed", "user", user.id)
