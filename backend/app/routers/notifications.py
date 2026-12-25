from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, update

from app.core.database import DBSessionDep, ReadDBSessionDep, transaction
from app.core.dependencies import CurrentUserDep
from app.core.exceptions import NotFoundError
from app.core.responses import ok, paginated
from app.core.time import now
from app.models import Notification
from app.schemas.common import Page
from app.services import notifications

router = APIRouter(prefix="/notifications", tags=["notifications"])


def out(n: Notification) -> dict:
    return {
        "id": n.id,
        "type": n.type,
        "title": n.title,
        "body": n.body,
        "link": n.link,
        "read_at": n.read_at,
        "created_at": n.created_at,
    }


@router.get("")
async def list_notifications(user: CurrentUserDep, db: ReadDBSessionDep, page: Annotated[Page, Depends()]):
    """The user's own notifications, unread first, newest first."""
    stmt = select(Notification).where(Notification.user_id == user.id)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.scalars(
        stmt.order_by(
            Notification.read_at.is_not(None), Notification.created_at.desc(), Notification.id.desc()
        )
        .offset((page.page - 1) * page.page_size)
        .limit(page.page_size)
    )
    result = paginated([out(n) for n in rows], total, page.page, page.page_size)
    result["unread"] = await notifications.unread_count(db, user.id)
    return ok(result)


@router.post("/{notification_id}/read")
async def mark_read(notification_id: int, user: CurrentUserDep, db: DBSessionDep):
    async with transaction(db):
        n = await db.get(Notification, notification_id)
        if n is None or n.user_id != user.id:
            raise NotFoundError("Notification not found")
        n.read_at = n.read_at or now()
    return ok(out(n))


@router.post("/read-all")
async def mark_all_read(user: CurrentUserDep, db: DBSessionDep):
    async with transaction(db):
        res = await db.execute(
            update(Notification)
            .where(Notification.user_id == user.id, Notification.read_at.is_(None))
            .values(read_at=now())
        )
    return ok({"marked": res.rowcount})
