from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentUser
from app.models import LoginAttempt, Role, Route, User


def to_current_user(user: User) -> CurrentUser:
    is_admin = user.role.code == "admin"
    return CurrentUser(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role.code,
        permissions=frozenset(p.code for p in user.role.permissions),
        route_ids=None if is_admin else frozenset(r.id for r in user.routes),
    )


async def load_current_user(db: AsyncSession, user_id: int) -> CurrentUser | None:
    user = await db.scalar(select(User).where(User.id == user_id, User.is_active.is_(True)))
    return to_current_user(user) if user else None


async def get_by_email(db: AsyncSession, email: str) -> User | None:
    return await db.scalar(select(User).where(func.lower(User.email) == email.lower()))


async def get_by_id(db: AsyncSession, user_id: int) -> User | None:
    return await db.get(User, user_id)


async def get_role(db: AsyncSession, code: str) -> Role | None:
    return await db.scalar(select(Role).where(Role.code == code))


async def get_routes(db: AsyncSession, route_ids: list[int]) -> list[Route]:
    if not route_ids:
        return []
    return list(await db.scalars(select(Route).where(Route.id.in_(route_ids))))


async def list_users(
    db: AsyncSession, *, q: str | None, role: str | None, is_active: bool | None, page: int, page_size: int
) -> tuple[list[User], int]:
    stmt = select(User).join(User.role)
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(func.lower(User.email).like(like) | func.lower(User.full_name).like(like))
    if role:
        stmt = stmt.where(Role.code == role)
    if is_active is not None:
        stmt = stmt.where(User.is_active.is_(is_active))
    total = await db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = await db.scalars(
        stmt.order_by(User.full_name, User.id).offset((page - 1) * page_size).limit(page_size)
    )
    return list(rows), total


async def recent_failed_logins(db: AsyncSession, email_lower: str, since: datetime) -> int:
    stmt = select(func.count()).where(
        LoginAttempt.email_lower == email_lower,
        LoginAttempt.attempted_at >= since,
        LoginAttempt.success.is_(False),
    )
    return await db.scalar(stmt) or 0
