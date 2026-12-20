import json
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors_ordering import EventTooLargeError
from app.core.logging import request_id_var
from app.core.time import now
from app.events.contracts import DETAIL_MODELS, MAX_DETAIL_BYTES, Cancellation, EventType, OrderSnapshot
from app.models import OutboxEvent


def build_detail(
    event_type: EventType,
    event_id: uuid.UUID,
    snapshot: OrderSnapshot,
    cancellation: Cancellation | None = None,
) -> dict:
    model = DETAIL_MODELS[event_type](
        event_id=event_id,
        occurred_at=now(),
        correlation_id=request_id_var.get(),
        order=snapshot,
        cancellation=cancellation,
    )
    return model.model_dump(mode="json")


async def enqueue(
    session: AsyncSession,
    event_type: EventType,
    snapshot: OrderSnapshot,
    cancellation: Cancellation | None = None,
) -> OutboxEvent:
    """Write an outbox row in the caller's transaction. Never talks to the event bus."""
    event_id = uuid.uuid4()
    detail = build_detail(event_type, event_id, snapshot, cancellation)
    size = len(json.dumps(detail, separators=(",", ":")).encode())
    if size > MAX_DETAIL_BYTES:
        raise EventTooLargeError("The order is too large to publish as one event", {"bytes": size})
    row = OutboxEvent(
        id=event_id,
        aggregate_type="order",
        aggregate_id=snapshot.order_id,
        event_type=event_type,
        payload=detail,
        status="PENDING",
        attempts=0,
        request_id=request_id_var.get(),
        # created_at / next_attempt_at use the database clock (server defaults), so per-order ordering
        # and "due" checks in the publisher compare like with like.
    )
    session.add(row)
    return row
