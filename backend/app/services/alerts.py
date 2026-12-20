from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import transaction
from app.core.dependencies import CurrentUser, Source
from app.core.exceptions import NotFoundError
from app.core.time import now
from app.models import Alert
from app.services import audit


async def raise_alert(
    db: AsyncSession,
    *,
    type: str,
    severity: str,
    title: str,
    message: str,
    entity_type: str,
    entity_id: str,
    route_id: int | None,
) -> None:
    """Create an alert unless one is already open for the same thing (call inside a transaction)."""
    stmt = (
        insert(Alert)
        .values(
            type=type,
            severity=severity,
            title=title,
            message=message,
            entity_type=entity_type,
            entity_id=entity_id,
            route_id=route_id,
        )
        .on_conflict_do_nothing(index_elements=["type", "entity_id"], index_where=Alert.resolved_at.is_(None))
    )
    await db.execute(stmt)


async def auto_resolve(db: AsyncSession, *, type: str, entity_id: str, note: str) -> None:
    await db.execute(
        update(Alert)
        .where(Alert.type == type, Alert.entity_id == entity_id, Alert.resolved_at.is_(None))
        .values(resolved_at=now(), resolution_note=note)
    )


def _scoped(actor: CurrentUser):
    stmt = select(Alert)
    if actor.route_ids is not None:
        stmt = stmt.where(or_(Alert.route_id.in_(sorted(actor.route_ids)), Alert.route_id.is_(None)))
    return stmt


async def list_alerts(
    db: AsyncSession, actor: CurrentUser, *, include_resolved: bool, page: int, page_size: int
) -> tuple[list[Alert], int]:
    stmt = _scoped(actor)
    if not include_resolved:
        stmt = stmt.where(Alert.resolved_at.is_(None))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.scalars(
        stmt.order_by(Alert.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    )
    return list(rows), total


async def resolve(
    db: AsyncSession, actor: CurrentUser, source: Source, alert_id: int, note: str | None
) -> Alert:
    async with transaction(db):
        alert = await db.scalar(_scoped(actor).where(Alert.id == alert_id).with_for_update())
        if alert is None:
            raise NotFoundError("Alert not found")
        if alert.resolved_at is None:
            alert.resolved_at, alert.resolved_by, alert.resolution_note = now(), actor.id, note
            await audit.record(db, actor, "alert.resolved", "alert", alert.id, {"note": note}, source)
    return alert
