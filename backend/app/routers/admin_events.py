import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from app.core.database import DBSessionDep, ReadDBSessionDep, transaction
from app.core.dependencies import RequirePermission
from app.core.exceptions import ConflictError, NotFoundError
from app.core.responses import ok, paginated
from app.models import OutboxEvent
from app.routers.serializers_orders import outbox_out
from app.schemas.common import Page
from app.services import audit

router = APIRouter(prefix="/admin/events", tags=["admin"])
Admin = RequirePermission("admin:events")


@router.get("")
async def list_events(
    _: Admin,
    db: ReadDBSessionDep,
    page: Annotated[Page, Depends()],
    status: Literal["PENDING", "PUBLISHED", "FAILED"] | None = None,
    event_type: Literal["OrderPlaced", "OrderCancelled"] | None = None,
    order_id: uuid.UUID | None = None,
):
    stmt = select(OutboxEvent)
    if status:
        stmt = stmt.where(OutboxEvent.status == status)
    if event_type:
        stmt = stmt.where(OutboxEvent.event_type == event_type)
    if order_id:
        stmt = stmt.where(OutboxEvent.aggregate_id == order_id)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.scalars(
        stmt.order_by(OutboxEvent.created_at.desc())
        .offset((page.page - 1) * page.page_size)
        .limit(page.page_size)
    )
    counts = dict(
        (await db.execute(select(OutboxEvent.status, func.count()).group_by(OutboxEvent.status))).all()
    )
    result = paginated([outbox_out(e) for e in rows], total, page.page, page.page_size)
    result["counts"] = {s: counts.get(s, 0) for s in ("PENDING", "PUBLISHED", "FAILED")}
    return ok(result)


@router.get("/{event_id}")
async def get_event(event_id: uuid.UUID, _: Admin, db: ReadDBSessionDep):
    event = await db.get(OutboxEvent, event_id)
    if event is None:
        raise NotFoundError("Event not found")
    return ok(outbox_out(event, include_payload=True))


@router.post("/{event_id}/retry")
async def retry(event_id: uuid.UUID, actor: Admin, db: DBSessionDep):
    async with transaction(db):
        event = await db.get(OutboxEvent, event_id, with_for_update=True)
        if event is None:
            raise NotFoundError("Event not found")
        if event.status != "FAILED":
            raise ConflictError("Only failed events can be retried")
        event.status, event.attempts, event.next_attempt_at = "PENDING", 0, func.now()
        await audit.record(
            db,
            actor,
            "event.retried",
            "order",
            event.aggregate_id,
            {"event_id": str(event.id), "event_type": event.event_type},
            "ui",
        )
    await db.refresh(event)
    return ok(outbox_out(event))
