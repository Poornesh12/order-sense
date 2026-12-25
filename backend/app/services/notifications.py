"""In-app notifications (spec 05, Req 7): the bell in the header."""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Notification


async def create(
    db: AsyncSession,
    user_id: int,
    type_: str,
    title: str,
    body: str = "",
    link: str | None = None,
    dedupe_key: str | None = None,
) -> int | None:
    """Add a notification inside the caller's transaction. With `dedupe_key`, a second one is skipped.
    Returns the new id, or None when it was a duplicate."""
    stmt = (
        insert(Notification)
        .values(user_id=user_id, type=type_, title=title[:200], body=body, link=link, dedupe_key=dedupe_key)
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
        .returning(Notification.id)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def unread_count(db: AsyncSession, user_id: int) -> int:
    from sqlalchemy import func

    return (
        await db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user_id, Notification.read_at.is_(None))
        )
        or 0
    )
