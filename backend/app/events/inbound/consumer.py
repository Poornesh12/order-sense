"""SQS consumer for inbound events (spec 05, Req 5.2, 5.7).

Long-polls `ordersense-inbound`, stores each event in `inbound_events` (deduplicated by event id) and
deletes the message only after the row is committed. The row, not the queue, is the retry source
(`POST /admin/inbound-events/{id}/retry`). Malformed or unknown events are stored as REJECTED and raise
an alert; a handler error marks the event FAILED and raises an alert. Nothing crashes the worker."""

import asyncio
import hashlib
import json
import uuid
from functools import lru_cache

import boto3
from botocore.config import Config
from loguru import logger
from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import insert

from app.agent.runner import SessionFactory
from app.core.config import get_settings
from app.core.database import transaction
from app.core.time import now
from app.events.inbound import handlers
from app.events.inbound.contracts import DETAIL_MODELS, PRODUCT_AVAILABILITY_CHANGED
from app.models import InboundEvent
from app.services import alerts


@lru_cache
def sqs_client():
    s = get_settings()
    return boto3.client(
        "sqs",
        endpoint_url=s.aws_endpoint_url or None,
        region_name=s.aws_region,
        config=Config(connect_timeout=3, read_timeout=30, retries={"max_attempts": 2}),
    )


def queue_url() -> str:
    return sqs_client().get_queue_url(QueueName=get_settings().inbound_queue_name)["QueueUrl"]


def parse(raw: str) -> tuple[uuid.UUID, str, str, dict, str | None]:
    """EventBridge envelope → (id, source, detail-type, payload, error). Never raises."""
    fallback = uuid.uuid5(uuid.NAMESPACE_URL, "inbound:" + hashlib.sha256(raw.encode()).hexdigest())
    try:
        envelope = json.loads(raw)
        if not isinstance(envelope, dict):
            raise ValueError("not a JSON object")
    except ValueError as exc:
        return fallback, "unknown", "unknown", {"raw": raw[:2000]}, f"invalid JSON: {exc}"
    try:
        event_id = uuid.UUID(str(envelope.get("id")))
    except ValueError:
        event_id = fallback
    source, detail_type = str(envelope.get("source", "unknown")), str(envelope.get("detail-type", "unknown"))
    detail = envelope.get("detail")
    if not isinstance(detail, dict):
        return event_id, source, detail_type, {"envelope": envelope}, "missing detail"
    model = DETAIL_MODELS.get((source, detail_type))
    if model is None:
        return event_id, source, detail_type, detail, f"unknown event {source}/{detail_type}"
    try:
        model.model_validate(detail)
    except ValidationError as exc:
        return event_id, source, detail_type, detail, f"invalid detail: {exc.errors()[0]['msg']}"
    return event_id, source, detail_type, detail, None


async def _alert(db, event_id: uuid.UUID, status: str, error: str) -> None:
    await alerts.raise_alert(
        db,
        type=f"INBOUND_EVENT_{status}",
        severity="medium",
        title=f"Inbound event {status.lower()}",
        message=error[:500],
        entity_type="inbound_event",
        entity_id=str(event_id),
        route_id=None,
    )


async def store(session_factory: SessionFactory, raw: str) -> tuple[uuid.UUID, str]:
    """Insert the event once. Returns (id, status); status DUPLICATE if it was already stored."""
    event_id, source, detail_type, payload, error = parse(raw)
    status = "REJECTED" if error else "RECEIVED"
    async with session_factory() as db, transaction(db):
        inserted = (
            await db.execute(
                insert(InboundEvent)
                .values(
                    id=event_id,
                    source=source,
                    detail_type=detail_type,
                    payload=payload,
                    status=status,
                    error=error,
                )
                .on_conflict_do_nothing(index_elements=["id"])
                .returning(InboundEvent.id)
            )
        ).scalar_one_or_none()
        if inserted is None:
            return event_id, "DUPLICATE"
        if error:
            await _alert(db, event_id, "REJECTED", error)
    return event_id, status


async def process(session_factory: SessionFactory, event_id: uuid.UUID, llm, embedder) -> str:
    """Run the handler for a stored event; PROCESSED or FAILED (+ alert)."""
    async with session_factory() as db:
        event = await db.get(InboundEvent, event_id)
    model = DETAIL_MODELS[(event.source, event.detail_type)]
    try:
        if event.detail_type == PRODUCT_AVAILABILITY_CHANGED:
            outcome = await handlers.product_availability(
                session_factory, event, model.model_validate(event.payload), llm, embedder
            )
            logger.info("inbound event handled", event_id=str(event_id), affected=len(outcome.affected))
        status, error = "PROCESSED", None
    except Exception as exc:  # the row is the retry source; the worker keeps going
        logger.exception("inbound event failed", event_id=str(event_id))
        status, error = "FAILED", f"{type(exc).__name__}: {exc}"
    async with session_factory() as db, transaction(db):
        row = await db.get(InboundEvent, event_id, with_for_update=True)
        row.status, row.error, row.processed_at = status, error, now()
        if error:
            await _alert(db, event_id, "FAILED", error)
    return status


async def handle_message(session_factory: SessionFactory, raw: str, llm, embedder) -> str:
    event_id, status = await store(session_factory, raw)
    if status == "RECEIVED":
        status = await process(session_factory, event_id, llm, embedder)
    return status


async def poll_once(session_factory: SessionFactory, llm, embedder, wait_s: int = 20) -> int:
    client, url = sqs_client(), await asyncio.to_thread(queue_url)
    res = await asyncio.to_thread(
        client.receive_message, QueueUrl=url, MaxNumberOfMessages=10, WaitTimeSeconds=wait_s
    )
    messages = res.get("Messages", [])
    for m in messages:
        try:
            status = await handle_message(session_factory, m["Body"], llm, embedder)
        except Exception:
            logger.exception("could not store inbound message; it will be redelivered")
            continue
        await asyncio.to_thread(client.delete_message, QueueUrl=url, ReceiptHandle=m["ReceiptHandle"])
        logger.info("inbound message", status=status)
    return len(messages)
