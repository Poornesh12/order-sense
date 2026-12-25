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
from app.core.errors_ordering import (
    OrderEmptyError,
    OrderNotDraftError,
    OrderNotPlacedError,
    VersionConflictError,
)
from app.core.exceptions import AppError, ForbiddenError, NotFoundError, ValidationAppError
from app.core.time import business_tz, now
from app.models import AssistantConversation, AssistantMessage, AssistantPendingAction, Order
from app.services import ordering_rules as rules
from app.services import orders as orders_service

PERMISSION = {
    "PLACE_ORDER": "order:place",
    "CANCEL_ORDER": "order:cancel",
    "PLACE_ORDERS": "order:place",
    "UPDATE_DRAFT": "order:edit",
}
MAX_BATCH = 30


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


async def create_batch_pending(
    db: AsyncSession,
    actor: CurrentUser,
    conversation_id: uuid.UUID,
    orders: list[Order],
    reviews: dict[str, dict] | None = None,
    trigger: str | None = None,
) -> AssistantPendingAction:
    """One confirmation card for several drafts (spec 05, Req 2.6). Each order's current version is stored;
    nothing is placed until the user confirms."""
    if not actor.can("order:place"):
        raise ForbiddenError("Missing permission order:place")
    if not 1 <= len(orders) <= MAX_BATCH:
        raise ValidationAppError(f"A batch holds 1 to {MAX_BATCH} orders")
    problems = []
    for o in orders:
        if o.status != "DRAFT":
            problems.append({"order_number": o.order_number, "problem": f"is {o.status.lower()}"})
        elif not o.lines:
            problems.append({"order_number": o.order_number, "problem": "has no lines"})
        elif orders_service.cutoff_of(o) <= now():
            problems.append({"order_number": o.order_number, "problem": "cutoff has passed"})
    if problems:
        raise ValidationAppError("Some orders can't be placed", {"orders": problems})
    reviews = reviews or {}
    items = [
        {
            "order_id": str(o.id),
            "order_number": o.order_number,
            "order_version": o.version,
            "location": {"code": o.location.code, "name": o.location.name},
            "delivery_date": o.delivery_date.isoformat(),
            "cutoff_at": orders_service.cutoff_of(o).isoformat(),
            "line_count": len(o.lines),
            "total_quantity": o.total_quantity,
            "total_amount": f"{o.total_amount:.2f}",
            "review": reviews.get(o.order_number, {}).get("review"),
            "notes": reviews.get(o.order_number, {}).get("notes", [])[:2],
            "result": None,
        }
        for o in sorted(orders, key=lambda o: (o.delivery_date, o.location.name))
    ]
    earliest = min(orders_service.cutoff_of(o) for o in orders)
    ttl = now() + timedelta(minutes=get_settings().assistant_action_ttl_min)
    async with transaction(db):
        action = AssistantPendingAction(
            id=uuid.uuid4(),
            conversation_id=conversation_id,
            user_id=actor.id,
            action_type="PLACE_ORDERS",
            items=items,
            params={},
            summary={
                "count": len(items),
                "total_quantity": sum(i["total_quantity"] for i in items),
                "total_amount": f"{sum(o.total_amount for o in orders):.2f}",
                "currency": orders[0].currency,
                "delivery_dates": sorted({i["delivery_date"] for i in items}),
                "earliest_cutoff_at": earliest.isoformat(),
                "needs_attention": sum(i["review"] == "needs_attention" for i in items),
            },
            status="PENDING",
            created_by_trigger=trigger,
            expires_at=earliest if trigger == "autopilot" else min(earliest, ttl),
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
    kind = await db.scalar(
        select(AssistantPendingAction.action_type).where(AssistantPendingAction.id == action_id)
    )
    if kind == "PLACE_ORDERS":
        return await _confirm_batch(db, actor, action_id)
    if kind == "UPDATE_DRAFT":
        return await _confirm_update(db, actor, action_id)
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
        what = {
            "PLACE_ORDER": f"placing order {action.summary.get('order_number')}",
            "CANCEL_ORDER": f"cancelling order {action.summary.get('order_number')}",
            "PLACE_ORDERS": f"placing {action.summary.get('count')} orders",
            "UPDATE_DRAFT": f"the proposed changes to {action.summary.get('order_number')}",
        }[action.action_type]
        await _note(db, action.conversation_id, f"You rejected {what}.")
    metrics.PENDING_ACTIONS.labels(action.action_type, "REJECTED").inc()
    return action


async def _confirm_batch(
    db: AsyncSession, actor: CurrentUser, action_id: uuid.UUID
) -> AssistantPendingAction:
    """Place each order of a batch in its own transaction, against the version the user saw. Partial
    success is allowed and reported per order (spec 05, Req 2.7)."""
    async with transaction(db):
        action = await _claim(db, actor, action_id)
        if not actor.can("order:place"):
            raise ForbiddenError("Missing permission order:place")
        if now() >= action.expires_at:
            action.status, action.decided_at = "EXPIRED", now()
            await _note(db, action.conversation_id, "The batch confirmation expired before it was confirmed.")
            expired = True
        else:
            action.decided_at, expired = now(), False  # claimed
    if expired:
        metrics.PENDING_ACTIONS.labels("PLACE_ORDERS", "EXPIRED").inc()
        raise ActionExpiredError("This confirmation has expired. Ask the assistant to prepare it again.")

    items = [dict(i) for i in action.items or []]
    for item in items:
        try:
            order, _ = await orders_service.place(
                db, actor, "assistant", uuid.UUID(item["order_id"]), item["order_version"]
            )
            item["result"] = {"status": "CONFIRMED", "order_status": order.status}
        except VersionConflictError:
            item["result"] = {"status": "STALE", "code": "ACTION_STALE", "message": "changed since prepared"}
        except AppError as exc:
            item["result"] = {"status": "FAILED", "code": exc.code, "message": exc.message}
    placed = [i for i in items if i["result"]["status"] == "CONFIRMED"]
    status = "CONFIRMED" if len(placed) == len(items) else ("PARTIAL" if placed else "FAILED")
    lines = [
        f"{i['order_number']} ({i['location']['name']}): "
        + ("placed" if i["result"]["status"] == "CONFIRMED" else f"not placed — {i['result']['message']}")
        for i in items
    ]
    async with transaction(db):
        action = await db.get(AssistantPendingAction, action_id, with_for_update=True)
        action.items = items
        action.status = status
        action.result = {"placed": len(placed), "not_placed": len(items) - len(placed)}
        await _note(
            db,
            action.conversation_id,
            f"Placed {len(placed)} of {len(items)} orders after your confirmation: " + "; ".join(lines) + ".",
        )
    metrics.PENDING_ACTIONS.labels("PLACE_ORDERS", status).inc()
    return action


# ---------------------------------------------------------------- proposals (spec 05, Req 6)


def proposed_lines(order: Order, changes: list[dict]) -> tuple[list[dict], list[dict]]:
    """Apply `changes` ({sku, quantity}; 0 removes) to the order's lines. Returns (new lines, diff)."""
    current = {line.product.sku.upper(): (line.product.name, line.quantity) for line in order.lines}
    new = {sku: qty for sku, (_, qty) in current.items()}
    for change in changes:
        new[change["sku"].strip().upper()] = int(change["quantity"])
    diff = [
        {
            "sku": sku,
            "name": current.get(sku, (change_name(changes, sku), 0))[0],
            "from": current.get(sku, (None, 0))[1],
            "to": qty,
        }
        for sku, qty in new.items()
        if qty != current.get(sku, (None, 0))[1]
    ]
    return [{"sku": sku, "quantity": q} for sku, q in new.items() if q], diff


def change_name(changes: list[dict], sku: str) -> str:
    return next((c.get("name") or sku for c in changes if c["sku"].strip().upper() == sku), sku)


async def create_proposal(
    db: AsyncSession,
    actor: CurrentUser,
    conversation_id: uuid.UUID,
    order: Order,
    changes: list[dict],
    rationale: str,
    trigger: str | None = None,
) -> AssistantPendingAction:
    """A suggested set of line changes the user can apply with one click. Changes nothing now. For a placed
    order it is advice only: a person has to cancel and re-place (Autopilot never cancels)."""
    if not actor.can("order:edit"):
        raise ForbiddenError("Missing permission order:edit")
    if order.status not in ("DRAFT", "PLACED"):
        raise OrderNotDraftError(f"Order {order.order_number} is {order.status.lower()}")
    rules.check_before_cutoff(order.location, order.delivery_date, now(), business_tz())
    lines, diff = proposed_lines(order, changes)
    if not diff:
        raise ValidationAppError("The proposal doesn't change anything")
    from app.services import catalog

    menu = await catalog.menu_map(db, order.location, order.delivery_date)
    validated = rules.validate_lines(
        [rules.LineInput(sku=x["sku"], quantity=x["quantity"]) for x in lines], menu
    )
    by_sku = {m.sku.upper(): m for m in menu.values()}
    for d in diff:
        if d["sku"] in by_sku:
            d["name"] = by_sku[d["sku"]].name
    manual = order.status == "PLACED"
    cutoff = orders_service.cutoff_of(order)
    total = sum((v.line_amount for v in validated), start=0)
    async with transaction(db):
        action = AssistantPendingAction(
            id=uuid.uuid4(),
            conversation_id=conversation_id,
            user_id=actor.id,
            action_type="UPDATE_DRAFT",
            order_id=order.id,
            order_version=order.version,
            params={"changes": changes, "rationale": rationale, "manual": manual},
            summary={
                "order_number": order.order_number,
                "order_status": order.status,
                "location": {"code": order.location.code, "name": order.location.name},
                "delivery_date": order.delivery_date.isoformat(),
                "cutoff_at": cutoff.isoformat(),
                "rationale": rationale,
                "diff": diff,
                "manual": manual,
                "total_before": f"{order.total_amount:.2f}",
                "total_after": f"{total:.2f}",
                "currency": order.currency,
            },
            status="PENDING",
            created_by_trigger=trigger,
            expires_at=cutoff,  # Req 6.4: proposals expire at the order's cutoff
        )
        db.add(action)
    metrics.PENDING_ACTIONS.labels("UPDATE_DRAFT", "created").inc()
    return action


async def _confirm_update(
    db: AsyncSession, actor: CurrentUser, action_id: uuid.UUID
) -> AssistantPendingAction:
    """Apply a proposal to the exact version it was made for (stale → ACTION_STALE, as in spec 03)."""
    async with transaction(db):
        action = await _claim(db, actor, action_id)
        if not actor.can("order:edit"):
            raise ForbiddenError("Missing permission order:edit")
        order = await db.get(Order, action.order_id)
        number = action.summary["order_number"]
        outcome = None
        if now() >= action.expires_at:
            action.status, action.decided_at, outcome = "EXPIRED", now(), "expired"
            await _note(db, action.conversation_id, f"The proposal for {number} expired at the cutoff.")
        elif action.params.get("manual") or (order is not None and order.status != "DRAFT"):
            action.status, action.decided_at, outcome = "FAILED", now(), "manual"
            action.result = {
                "code": "ORDER_NOT_DRAFT",
                "message": "Placed orders must be changed by a person.",
            }
        elif order is None or order.version != action.order_version:
            action.status, action.decided_at, outcome = "STALE", now(), "stale"
            await _note(
                db, action.conversation_id, f"{number} changed after the proposal was made; not applied."
            )
        else:
            action.decided_at = now()
    if outcome:
        metrics.PENDING_ACTIONS.labels("UPDATE_DRAFT", action.status).inc()
        if outcome == "expired":
            raise ActionExpiredError("This proposal has expired.")
        if outcome == "stale":
            raise ActionStaleError("The order changed since this proposal was made. Review it again.")
        raise OrderNotDraftError(
            f"{number} is placed: cancel and re-place it yourself if you want these changes."
        )
    lines, _ = proposed_lines(order, action.params["changes"])
    try:
        order = await orders_service.replace_lines(
            db, actor, "assistant", order.id, action.order_version, lines
        )
    except AppError as exc:
        async with transaction(db):
            action = await db.get(AssistantPendingAction, action_id, with_for_update=True)
            action.status, action.result = "FAILED", {"code": exc.code, "message": exc.message}
        metrics.PENDING_ACTIONS.labels("UPDATE_DRAFT", "FAILED").inc()
        raise
    async with transaction(db):
        action = await db.get(AssistantPendingAction, action_id, with_for_update=True)
        action.status = "CONFIRMED"
        action.result = {"order_number": number, "status": order.status, "version": order.version}
        await _note(db, action.conversation_id, f"The proposed changes to {number} were applied.")
    metrics.PENDING_ACTIONS.labels("UPDATE_DRAFT", "CONFIRMED").inc()
    return action
