"""Pending actions: the assistant may only *propose* placing or cancelling; the user confirms here."""

import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import metrics
from app.core.config import get_settings
from app.core.database import transaction
from app.core.dependencies import CurrentUser
from app.core.errors_assistant import ActionAlreadyDecidedError, ActionExpiredError, ActionStaleError
from app.core.errors_ordering import OrderEmptyError, OrderNotDraftError, OrderNotPlacedError
from app.core.exceptions import AppError, ForbiddenError, NotFoundError
from app.core.time import business_tz, now
from app.models import AssistantConversation, AssistantMessage, AssistantPendingAction, Order
from app.services import ordering_rules as rules
from app.services import orders as orders_service

PERMISSION = {"PLACE_ORDER": "order:place", "CANCEL_ORDER": "order:cancel"}


def _summary(order: Order, cutoff_iso: str, reason: str | None) -> dict:
    return {
        "order_number": order.order_number,
        "location": {"code": order.location.code, "name": order.location.name},
        "delivery_date": order.delivery_date.isoformat(),
        "cutoff_at": cutoff_iso,
        "total_quantity": order.total_quantity,
        "total_amount": f"{order.total_amount:.2f}",
        "currency": order.currency,
        "lines": [
            {
                "sku": line.product.sku,
                "name": line.product.name,
                "quantity": line.quantity,
                "line_amount": f"{line.line_amount:.2f}",
            }
            for line in sorted(order.lines, key=lambda x: x.product.name)
        ],
        "reason": reason,
    }


async def create_pending(
    db: AsyncSession,
    actor: CurrentUser,
    conversation_id: uuid.UUID,
    action_type: str,
    order: Order,
    reason: str | None = None,
) -> AssistantPendingAction:
    """Check the action is currently allowed, then record it for the user to confirm. Changes no order."""
    if not actor.can(PERMISSION[action_type]):
        raise ForbiddenError(f"Missing permission {PERMISSION[action_type]}")
    if action_type == "PLACE_ORDER":
        if order.status != "DRAFT":
            raise OrderNotDraftError(f"Order {order.order_number} is {order.status.lower()}, not a draft")
        if not order.lines:
            raise OrderEmptyError("The draft has no lines yet")
    elif order.status != "PLACED":
        raise OrderNotPlacedError(
            f"Order {order.order_number} is {order.status.lower()}; only placed orders can be cancelled"
        )
    rules.check_before_cutoff(order.location, order.delivery_date, now(), business_tz())
    cutoff = orders_service.cutoff_of(order)
    async with transaction(db):
        action = AssistantPendingAction(
            id=uuid.uuid4(),
            conversation_id=conversation_id,
            user_id=actor.id,
            action_type=action_type,
            order_id=order.id,
            order_version=order.version,
            params={"reason": reason} if reason else {},
            summary=_summary(order, cutoff.isoformat(), reason),
            status="PENDING",
            expires_at=now() + timedelta(minutes=get_settings().assistant_action_ttl_min),
        )
        db.add(action)
    return action


async def _note(db: AsyncSession, conversation_id: uuid.UUID, text: str) -> AssistantMessage:
    msg = AssistantMessage(conversation_id=conversation_id, role="system_note", text=text)
    db.add(msg)
    conv = await db.get(AssistantConversation, conversation_id)
    if conv:
        conv.updated_at = now()
    return msg


async def _claim(db: AsyncSession, actor: CurrentUser, action_id: uuid.UUID) -> AssistantPendingAction:
    action = await db.scalar(
        select(AssistantPendingAction).where(AssistantPendingAction.id == action_id).with_for_update()
    )
    if action is None or action.user_id != actor.id:
        raise NotFoundError("Action not found")
    if action.status != "PENDING" or action.decided_at is not None:
        raise ActionAlreadyDecidedError("This action was already decided", {"status": action.status})
    return action


async def confirm(db: AsyncSession, actor: CurrentUser, action_id: uuid.UUID) -> AssistantPendingAction:
    # 1) Claim the action (so a double click can't run it twice) and check it is still valid.
    stale = expired = False
    async with transaction(db):
        action = await _claim(db, actor, action_id)
        if not actor.can(PERMISSION[action.action_type]):
            raise ForbiddenError(f"Missing permission {PERMISSION[action.action_type]}")
        order = await db.get(Order, action.order_id)
        if now() >= action.expires_at:
            action.status, action.decided_at, expired = "EXPIRED", now(), True
            await _note(db, action.conversation_id, "The confirmation expired before it was confirmed.")
        elif order is None or order.version != action.order_version:
            action.status, action.decided_at, stale = "STALE", now(), True
            await _note(
                db,
                action.conversation_id,
                f"Order {action.summary['order_number']} changed after the assistant prepared the "
                "confirmation, so it was not confirmed.",
            )
        else:
            action.decided_at = now()  # claimed
    if expired or stale:
        metrics.PENDING_ACTIONS.labels(action.action_type, action.status).inc()
    if expired:
        raise ActionExpiredError("This confirmation has expired. Ask the assistant to prepare it again.")
    if stale:
        raise ActionStaleError("The order changed since this confirmation was prepared. Review it again.")

    # 2) Run the real operation as the user, against exactly the version they saw.
    number = action.summary["order_number"]
    try:
        if action.action_type == "PLACE_ORDER":
            order, _ = await orders_service.place(
                db, actor, "assistant", action.order_id, action.order_version
            )
            message = f"Order {number} was placed after your confirmation."
        else:
            order = await orders_service.cancel(
                db, actor, "assistant", action.order_id, action.order_version, action.params.get("reason", "")
            )
            message = f"Order {number} was cancelled after your confirmation."
    except AppError as exc:
        async with transaction(db):
            action = await db.get(AssistantPendingAction, action_id, with_for_update=True)
            action.status = "FAILED"
            action.result = {"code": exc.code, "message": exc.message}
            await _note(db, action.conversation_id, f"Confirming {number} failed: {exc.message}")
        metrics.PENDING_ACTIONS.labels(action.action_type, "FAILED").inc()
        raise

    # 3) Record the outcome in the conversation (the model sees it as context next turn).
    async with transaction(db):
        action = await db.get(AssistantPendingAction, action_id, with_for_update=True)
        action.status = "CONFIRMED"
        action.result = {"order_number": number, "status": order.status}
        await _note(db, action.conversation_id, message)
    metrics.PENDING_ACTIONS.labels(action.action_type, "CONFIRMED").inc()
    return action


async def reject(db: AsyncSession, actor: CurrentUser, action_id: uuid.UUID) -> AssistantPendingAction:
    async with transaction(db):
        action = await _claim(db, actor, action_id)
        action.status, action.decided_at = "REJECTED", now()
        verb = "placing" if action.action_type == "PLACE_ORDER" else "cancelling"
        await _note(
            db, action.conversation_id, f"You rejected {verb} order {action.summary['order_number']}."
        )
    metrics.PENDING_ACTIONS.labels(action.action_type, "REJECTED").inc()
    return action
