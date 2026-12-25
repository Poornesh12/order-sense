"""The cutoff-approaching scan (spec 05, Req 4), run by the worker every AUTOPILOT_SCAN_MINUTES.

For each active delegation with CUTOFF_APPROACHING: the user's delegated locations whose cutoff falls
within the lead time and that have no placed order. One Autopilot run per user and delivery date, with an
idempotency key, so a second scan finds the same set and does nothing. Only one worker scans at a time
(Postgres advisory lock). Reminders for cards still pending 30 minutes before cutoff are a plain query."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta

from loguru import logger
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.agent import autopilot
from app.agent.runner import SessionFactory
from app.core.config import get_settings
from app.core.database import transaction
from app.core.time import business_tz, now, today
from app.models import AssistantPendingAction, AutopilotDelegation
from app.services import insights, notifications

TRIGGER = "CUTOFF_APPROACHING"
SCAN_LOCK = 0x05C0FF  # pg advisory lock id for the scan
REMIND_BEFORE = timedelta(minutes=30)


@dataclass
class TickResult:
    locked: bool = True
    runs: list[autopilot.AutopilotOutcome] = field(default_factory=list)
    reminders: int = 0


async def try_scan_lock(conn: AsyncConnection) -> bool:
    return bool(await conn.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": SCAN_LOCK}))


async def release_scan_lock(conn: AsyncConnection) -> None:
    await conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": SCAN_LOCK})


async def due_locations(session_factory: SessionFactory, user_id: int, lead_hours: int) -> dict:
    """{delivery_date: [MissingOrder]} for the user's delegated locations whose cutoff is within the lead."""
    async with session_factory() as db:
        actor, _ = await autopilot.delegated_actor(db, user_id, TRIGGER)
        if actor is None:
            return {}
        horizon, start = now() + timedelta(hours=lead_hours), now()
        due: dict = defaultdict(list)
        for offset in range(0, 4):  # cutoffs are at most a couple of days before delivery
            d = today() + timedelta(days=offset)
            _, missing = await insights.missing_orders(db, actor, d)
            for m in missing:
                if start < m.cutoff_at <= horizon:
                    due[d].append(m)
    return due


async def tick(session_factory: SessionFactory, lock_conn: AsyncConnection, llm, embedder) -> TickResult:
    settings = get_settings()
    result = TickResult()
    if not settings.autopilot_enabled or llm is None:
        return result
    if not await try_scan_lock(lock_conn):
        result.locked = False
        return result
    try:
        async with session_factory() as db:
            delegations = list(
                await db.scalars(
                    select(AutopilotDelegation).where(
                        AutopilotDelegation.revoked_at.is_(None),
                        AutopilotDelegation.triggers.contains([TRIGGER]),
                    )
                )
            )
        for delegation in delegations:
            due = await due_locations(session_factory, delegation.user_id, delegation.lead_hours)
            for d, items in sorted(due.items()):
                codes = sorted(m.location.code for m in items)
                routes = sorted({m.location.route.code for m in items})
                first = min(m.cutoff_at for m in items).astimezone(business_tz())
                task = (
                    f"Scheduled check: these locations deliver on {d.isoformat()} ({d:%A}) and have no "
                    f"placed order; the first cutoff is {first:%H:%M}. Locations: {', '.join(codes)} "
                    f"(route {', '.join(routes)}).\n"
                    f"1. Call build_route_drafts for each route with delivery_date {d.isoformat()}, strategy "
                    "suggestions, and location_codes limited to these locations.\n"
                    "2. Call request_place_orders once with every order number the report lists as ready.\n"
                    "3. Summarise what is ready, what needs attention and the cutoff."
                )
                outcome = await autopilot.run(
                    session_factory,
                    llm,
                    embedder,
                    delegation.user_id,
                    TRIGGER,
                    task,
                    title=f"Autopilot · {', '.join(routes)} · {d:%a %d %b}",
                    key=autopilot.idempotency_key(delegation.user_id, TRIGGER, d, codes),
                    notify=(
                        "autopilot.drafts_ready",
                        f"{len(codes)} draft{'s' if len(codes) != 1 else ''} ready for {', '.join(routes)}, "
                        f"cutoff {first:%H:%M} – review and place",
                        f"Delivery {d:%a %d %b}: {', '.join(m.location.name for m in items)}.",
                    ),
                )
                result.runs.append(outcome)
                logger.info("autopilot run", user_id=delegation.user_id, date=str(d), status=outcome.status)
        result.reminders = await send_reminders(session_factory)
    finally:
        await release_scan_lock(lock_conn)
    return result


async def send_reminders(session_factory: SessionFactory) -> int:
    """One reminder per Autopilot batch card still pending 30 minutes before its first cutoff."""
    sent = 0
    current = now()
    async with session_factory() as db, transaction(db):
        pending = await db.scalars(
            select(AssistantPendingAction).where(
                AssistantPendingAction.action_type == "PLACE_ORDERS",
                AssistantPendingAction.created_by_trigger == "autopilot",
                AssistantPendingAction.status == "PENDING",
                AssistantPendingAction.expires_at > current,
                AssistantPendingAction.expires_at <= current + REMIND_BEFORE,
            )
        )
        for action in pending:
            cutoff = action.expires_at.astimezone(business_tz())
            new = await notifications.create(
                db,
                action.user_id,
                "autopilot.reminder",
                f"Reminder: {action.summary['count']} orders still waiting for you, cutoff {cutoff:%H:%M}",
                "The Autopilot confirmation card hasn't been confirmed yet.",
                link=f"/?assistant={action.conversation_id}",
                dedupe_key=f"reminder:{action.id}",
            )
            sent += new is not None
    return sent
