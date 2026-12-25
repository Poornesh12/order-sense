"""Outbox publisher worker: `python -m app.events.worker`."""

import asyncio
import contextlib
import random
import signal
from datetime import timedelta

from loguru import logger
from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import get_settings
from app.core.database import DatabaseSessionManager, transaction
from app.core.logging import setup_logging
from app.events.publisher import EventBridgePublisher, EventPublisher
from app.models import DeliveryLocation, Order, OutboxEvent
from app.services import alerts

BATCH_SIZE = 10  # EventBridge PutEvents accepts at most 10 entries per call
BACKOFF_BASE_S = 5
BACKOFF_MAX_S = 15 * 60


def backoff_seconds(attempts: int, rng: random.Random | None = None) -> float:
    """5 s · 2^(attempts-1), capped at 15 min, ±20% jitter."""
    base = min(BACKOFF_BASE_S * 2 ** max(attempts - 1, 0), BACKOFF_MAX_S)
    return base * (rng or random).uniform(0.8, 1.2)


def claim_query():
    older = aliased(OutboxEvent)
    blocked = exists().where(
        older.aggregate_id == OutboxEvent.aggregate_id,
        older.status != "PUBLISHED",
        older.created_at < OutboxEvent.created_at,
    )
    return (
        select(OutboxEvent)
        .where(OutboxEvent.status == "PENDING", OutboxEvent.next_attempt_at <= func.now(), ~blocked)
        .order_by(OutboxEvent.created_at)
        .limit(BATCH_SIZE)
        .with_for_update(skip_locked=True)
    )


async def _on_failure(db: AsyncSession, event: OutboxEvent, error: str, max_attempts: int) -> None:
    event.attempts += 1
    event.last_error = error
    if event.attempts >= max_attempts:
        event.status = "FAILED"
        route_id = await db.scalar(
            select(DeliveryLocation.route_id)
            .join(Order, Order.delivery_location_id == DeliveryLocation.id)
            .where(Order.id == event.aggregate_id)
        )
        number = event.payload.get("order", {}).get("order_number", str(event.aggregate_id))
        await alerts.raise_alert(
            db,
            type="EVENT_PUBLISH_FAILED",
            severity="high",
            title=f"Order {number} could not be sent",
            message=f"{event.event_type} failed after {event.attempts} attempts: {error}",
            entity_type="order",
            entity_id=str(event.aggregate_id),
            route_id=route_id,
        )
        logger.error("outbox event failed", event_id=str(event.id), attempts=event.attempts)
    else:
        event.next_attempt_at = func.now() + timedelta(seconds=backoff_seconds(event.attempts))
        logger.warning("outbox publish failed, will retry", event_id=str(event.id), attempts=event.attempts)


async def process_batch(db: AsyncSession, publisher: EventPublisher, max_attempts: int | None = None) -> int:
    """Claim, publish and settle one batch. Row locks are held only for the PutEvents call."""
    max_attempts = max_attempts or get_settings().outbox_max_attempts
    async with transaction(db):
        events = list(await db.scalars(claim_query()))
        if not events:
            return 0
        results = await publisher.publish(events)
        for event, result in zip(events, results, strict=True):
            if result.ok:
                event.status = "PUBLISHED"
                event.published_at = func.now()
                event.last_error = None
                if event.event_type == "OrderPlaced":
                    await db.execute(
                        update(Order).where(Order.id == event.aggregate_id).values(published_at=func.now())
                    )
                await alerts.auto_resolve(
                    db,
                    type="EVENT_PUBLISH_FAILED",
                    entity_id=str(event.aggregate_id),
                    note="Published after retry",
                )
                logger.info("outbox event published", event_id=str(event.id), event_type=event.event_type)
            else:
                await _on_failure(db, event, result.error or "unknown error", max_attempts)
    return len(events)


async def run() -> None:
    settings = get_settings()
    manager = DatabaseSessionManager(settings.database_url, "ordersense-worker", pool_size=2, max_overflow=2)
    publisher = EventBridgePublisher()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    logger.info("outbox publisher started", bus=settings.event_bus_name)
    autopilot_task = asyncio.create_task(autopilot_loop(manager, stop))
    inbound_task = asyncio.create_task(inbound_loop(manager, stop))
    while not stop.is_set():
        try:
            async with manager.session() as db:
                handled = await process_batch(db, publisher)
        except Exception:
            logger.exception("outbox batch crashed")
            handled = 0
        if handled == 0:  # nothing due: sleep (but wake immediately on shutdown)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=settings.outbox_poll_seconds)
    await autopilot_task
    await inbound_task
    await manager.close()
    logger.info("outbox publisher stopped")


async def autopilot_loop(manager: DatabaseSessionManager, stop: asyncio.Event) -> None:
    """Spec 05: the cutoff-approaching scan every AUTOPILOT_SCAN_MINUTES (needs a configured model)."""
    from app.agent.autopilot import scheduler
    from app.agent.providers import create_llm, get_embedder, resolve_llm

    settings = get_settings()
    config = resolve_llm()
    if not settings.autopilot_enabled or not config.configured:
        logger.info("autopilot scan off", enabled=settings.autopilot_enabled, model=config.configured)
        return
    llm, embedder = create_llm(config), get_embedder()
    interval = settings.autopilot_scan_minutes * 60
    while not stop.is_set():
        try:
            async with manager.engine.connect() as lock_conn:
                result = await scheduler.tick(manager.session, lock_conn, llm, embedder)
            if result.runs or result.reminders:
                logger.info("autopilot scan", runs=len(result.runs), reminders=result.reminders)
        except Exception:
            logger.exception("autopilot scan crashed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval)


async def inbound_loop(manager: DatabaseSessionManager, stop: asyncio.Event) -> None:
    """Spec 05: consume ordersense-inbound (long polling). Without a model, events are still stored and
    products marked unavailable; owners get plain notifications instead of Autopilot proposals."""
    from app.agent.providers import create_llm, get_embedder, resolve_llm
    from app.events.inbound import consumer

    config = resolve_llm()
    llm = create_llm(config) if config.configured else None
    embedder = get_embedder() if llm is not None else None
    while not stop.is_set():
        try:
            await consumer.poll_once(manager.session, llm, embedder, wait_s=10)
        except Exception:
            logger.exception("inbound poll failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=5)


if __name__ == "__main__":
    setup_logging(get_settings().log_level)
    if get_settings().otel_exporter_otlp_endpoint:
        from app.agent import telemetry
        from app.core.database import writer

        telemetry.setup_tracing("ordersense-worker", engine=writer().engine)
    asyncio.run(run())
