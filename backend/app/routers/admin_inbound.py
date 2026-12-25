"""Admin: inbound events (spec 05, Req 5.7): list and retry."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from app.agent.deps import get_embedding_client, get_session_factory
from app.core.database import ReadDBSessionDep
from app.core.dependencies import RequirePermission
from app.core.exceptions import ConflictError, NotFoundError
from app.core.responses import ok, paginated
from app.models import InboundEvent
from app.schemas.common import Page

router = APIRouter(prefix="/admin/inbound-events", tags=["admin"])
Admin = RequirePermission("admin:events")


def out(e: InboundEvent) -> dict:
    return {
        "id": str(e.id),
        "source": e.source,
        "detail_type": e.detail_type,
        "status": e.status,
        "error": e.error,
        "payload": e.payload,
        "received_at": e.received_at,
        "processed_at": e.processed_at,
    }


@router.get("")
async def list_inbound(
    _: Admin,
    db: ReadDBSessionDep,
    page: Annotated[Page, Depends()],
    status: Literal["RECEIVED", "PROCESSED", "REJECTED", "FAILED"] | None = None,
):
    stmt = select(InboundEvent)
    if status:
        stmt = stmt.where(InboundEvent.status == status)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.scalars(
        stmt.order_by(InboundEvent.received_at.desc())
        .offset((page.page - 1) * page.page_size)
        .limit(page.page_size)
    )
    return ok(paginated([out(e) for e in rows], total, page.page, page.page_size))


@router.post("/{event_id}/retry")
async def retry(
    event_id: uuid.UUID,
    _: Admin,
    session_factory=Depends(get_session_factory),
    embedder=Depends(get_embedding_client),
):
    """Run the handler again for a FAILED event (the stored row is the retry source)."""
    from app.agent.providers import create_llm, resolve_llm
    from app.events.inbound import consumer

    async with session_factory() as db:
        event = await db.get(InboundEvent, event_id)
    if event is None:
        raise NotFoundError("Inbound event not found")
    if event.status != "FAILED":
        raise ConflictError("Only failed events can be retried")
    config = resolve_llm()
    status = await consumer.process(
        session_factory, event_id, create_llm(config) if config.configured else None, embedder
    )
    async with session_factory() as db:
        return ok(out(await db.get(InboundEvent, event_id)) | {"status": status})
