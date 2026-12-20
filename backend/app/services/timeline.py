import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentUser
from app.models import AuditEvent, OutboxEvent, User
from app.services import orders as orders_service

LABELS = {
    "order.created": "Draft created",
    "order.lines_changed": "Lines changed",
    "order.suggestions_applied": "Suggestions applied",
    "order.copied": "Copied from another order",
    "order.notes_changed": "Notes changed",
    "order.placed": "Placed",
    "order.cancelled": "Cancelled",
    "event.retried": "Publishing retried",
}


async def timeline(db: AsyncSession, actor: CurrentUser, order_id: uuid.UUID) -> list[dict]:
    order = await orders_service.get(db, actor, order_id)  # scope check
    audits = (
        await db.execute(
            select(AuditEvent, User.full_name)
            .outerjoin(User, User.id == AuditEvent.actor_user_id)
            .where(AuditEvent.entity_type == "order", AuditEvent.entity_id == str(order.id))
        )
    ).all()
    items = [
        {
            "at": a.created_at,
            "kind": a.action,
            "label": LABELS.get(a.action, a.action),
            "user": name,
            "source": a.source,
            "details": a.details,
        }
        for a, name in audits
    ]
    for e in await db.scalars(select(OutboxEvent).where(OutboxEvent.aggregate_id == order.id)):
        if e.status == "PUBLISHED" and e.published_at:
            items.append(
                {
                    "at": e.published_at,
                    "kind": "event.published",
                    "label": f"{e.event_type} published",
                    "user": None,
                    "source": "system",
                    "details": {"event_id": str(e.id)},
                }
            )
        elif e.status == "FAILED":
            items.append(
                {
                    "at": e.created_at,
                    "kind": "event.failed",
                    "label": f"{e.event_type} failed to publish",
                    "user": None,
                    "source": "system",
                    "details": {"event_id": str(e.id), "attempts": e.attempts, "error": e.last_error},
                }
            )
    items.sort(key=lambda x: x["at"])
    return items
