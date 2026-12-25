"""Order lifecycle. Every write function is one transaction that checks scope, version, status and
cutoff, applies the change, bumps `version`, writes audit (and the outbox row when an order leaves the
system). Routers and assistant tools call these the same way."""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import transaction
from app.core.dependencies import CurrentUser, Source
from app.core.errors_ordering import (
    OrderEmptyError,
    OrderExistsError,
    OrderNotDraftError,
    OrderNotPlacedError,
    VersionConflictError,
)
from app.core.exceptions import ForbiddenError, NotFoundError
from app.core.time import business_tz, now, today
from app.crud import orders as orders_crud
from app.events import outbox
from app.events.contracts import Cancellation, EventLine, OrderSnapshot, Ref, UserRef
from app.models import DeliveryLocation, Order, OrderLine
from app.services import audit, catalog, suggestions
from app.services import ordering_rules as rules

# ---------------------------------------------------------------- read models


@dataclass(frozen=True)
class AllowedActions:
    can_edit: bool
    can_place: bool
    can_cancel: bool
    can_delete: bool


@dataclass
class OrderView:
    order: Order
    cutoff_at: datetime
    cutoff_passed: bool
    publish_status: str
    allowed: AllowedActions


def allowed_actions(actor: CurrentUser, order: Order, cutoff_passed: bool) -> AllowedActions:
    """The single answer to "what may this user do with this order now" (UI and assistant alike)."""
    draft, placed, open_ = order.status == "DRAFT", order.status == "PLACED", not cutoff_passed
    return AllowedActions(
        can_edit=draft and open_ and actor.can("order:edit"),
        can_place=draft and open_ and actor.can("order:place") and len(order.lines) > 0,
        can_cancel=placed and open_ and actor.can("order:cancel"),
        can_delete=draft and open_ and actor.can("order:edit"),
    )


def cutoff_of(order: Order) -> datetime:
    return rules.cutoff_at(order.location, order.delivery_date, business_tz())


async def view(
    db: AsyncSession, actor: CurrentUser, order: Order, publish_status: str | None = None
) -> OrderView:
    cutoff = cutoff_of(order)
    passed = now() >= cutoff
    if publish_status is None:
        publish_status = (await orders_crud.publish_statuses(db, [order.id])).get(order.id, "NOT_APPLICABLE")
    return OrderView(order, cutoff, passed, publish_status, allowed_actions(actor, order, passed))


async def views(db: AsyncSession, actor: CurrentUser, orders: list[Order]) -> list[OrderView]:
    statuses = await orders_crud.publish_statuses(db, [o.id for o in orders])
    return [await view(db, actor, o, statuses.get(o.id, "NOT_APPLICABLE")) for o in orders]


async def get(db: AsyncSession, actor: CurrentUser, order_id: uuid.UUID) -> Order:
    order = await orders_crud.get(db, actor, order_id)
    if order is None:
        raise NotFoundError("Order not found")
    return order


async def reload(db: AsyncSession, order_id: uuid.UUID) -> Order:
    stmt = select(Order).where(Order.id == order_id).execution_options(populate_existing=True)
    order = await db.scalar(stmt)
    assert order is not None
    return order


# ---------------------------------------------------------------- helpers


def _need(actor: CurrentUser, permission: str) -> None:
    if not actor.can(permission):
        raise ForbiddenError(f"Missing permission {permission}")


async def _load_for_change(db: AsyncSession, actor: CurrentUser, order_id: uuid.UUID, version: int) -> Order:
    order = await orders_crud.get(db, actor, order_id, for_update=True)
    if order is None:
        raise NotFoundError("Order not found")
    if order.version != version:
        raise VersionConflictError(
            "This order was changed by someone else. Reload it and try again.",
            {"current_version": order.version},
        )
    return order


def _require_draft(order: Order) -> None:
    if order.status != "DRAFT":
        raise OrderNotDraftError(f"Order {order.order_number} is {order.status.lower()}, not a draft")


def _touch(order: Order, actor: CurrentUser) -> None:
    order.version += 1
    order.updated_by = actor.id
    order.updated_at = now()


def _apply_lines(
    order: Order, validated: list[rules.ValidatedLine], suggested: dict[int, int] | None = None
) -> list[dict]:
    """Update lines in place (keeps UNIQUE(order_id, product_id) safe) and return before/after changes."""
    existing = {line.product_id: line for line in order.lines}
    wanted = {v.product_id: v for v in validated}
    changes: list[dict] = []
    for pid, line in list(existing.items()):
        if pid not in wanted:
            changes.append({"sku": line.product.sku, "before": line.quantity, "after": 0})
            order.lines.remove(line)
    for v in validated:
        line = existing.get(v.product_id)
        if line is None:
            order.lines.append(
                OrderLine(
                    product_id=v.product_id,
                    quantity=v.quantity,
                    unit_price=v.unit_price,
                    line_amount=v.line_amount,
                    suggested_qty=(suggested or {}).get(v.product_id),
                )
            )
            changes.append({"sku": v.sku, "before": 0, "after": v.quantity})
        else:
            if line.quantity != v.quantity:
                changes.append({"sku": v.sku, "before": line.quantity, "after": v.quantity})
            line.quantity, line.unit_price, line.line_amount = v.quantity, v.unit_price, v.line_amount
            if suggested is not None:
                line.suggested_qty = suggested.get(v.product_id)
    order.total_quantity, order.total_amount = rules.totals(validated)
    return changes


def snapshot(order: Order, menu: dict[int, rules.MenuEntry] | None = None) -> OrderSnapshot:
    loc: DeliveryLocation = order.location
    lines = []
    for line in order.lines:
        name = menu[line.product_id].name if menu and line.product_id in menu else line.product.name
        sku = menu[line.product_id].sku if menu and line.product_id in menu else line.product.sku
        lines.append(
            EventLine(
                sku=sku,
                product_name=name,
                quantity=line.quantity,
                unit_price=line.unit_price,
                line_amount=line.line_amount,
            )
        )
    placer = order.placer
    return OrderSnapshot(
        order_id=order.id,
        order_number=order.order_number,
        status=order.status,  # type: ignore[arg-type]
        delivery_date=order.delivery_date,
        currency=order.currency,
        delivery_location=Ref(id=loc.id, code=loc.code, name=loc.name),
        route=Ref(id=loc.route.id, code=loc.route.code, name=loc.route.name),
        account=Ref(id=loc.account.id, code=loc.account.code, name=loc.account.name),
        total_quantity=order.total_quantity,
        total_amount=order.total_amount,
        notes=order.notes,
        placed_at=order.placed_at,
        placed_by=UserRef(id=placer.id, name=placer.full_name) if placer else None,
        source=(order.placed_source or order.created_source),  # type: ignore[arg-type]
        lines=lines,
    )


def _lines_input(lines: list[dict]) -> list[rules.LineInput]:
    return [
        rules.LineInput(product_id=x.get("product_id"), sku=x.get("sku"), quantity=x["quantity"])
        for x in lines
    ]


# ---------------------------------------------------------------- drafts


async def create_draft(
    db: AsyncSession,
    actor: CurrentUser,
    source: Source,
    location_id: int,
    delivery_date: date,
    lines: list[dict] | None = None,
    notes: str | None = None,
    autopilot: bool = False,
) -> Order:
    _need(actor, "order:edit")
    try:
        async with transaction(db):
            location = await catalog.require_location(db, actor, location_id)
            await catalog.check_date_for_order(db, location, delivery_date)
            existing = await orders_crud.active_for(db, location.id, delivery_date)
            if existing:
                raise OrderExistsError(
                    f"An order already exists for {location.name} on {delivery_date.isoformat()}",
                    {"order_id": str(existing.id), "order_number": existing.order_number},
                )
            validated = rules.validate_lines(
                _lines_input(lines or []), await catalog.menu_map(db, location, delivery_date)
            )
            order = Order(
                id=uuid.uuid4(),
                order_number=await orders_crud.next_order_number(db, today().year),
                delivery_location_id=location.id,
                delivery_date=delivery_date,
                status="DRAFT",
                notes=notes,
                created_by_autopilot=autopilot,
                created_by=actor.id,
                created_source=source,
                updated_by=actor.id,
                version=1,
                lines=[],
            )
            order.location = location
            db.add(order)
            _apply_lines(order, validated)
            await db.flush()
            await audit.record(
                db,
                actor,
                "order.created",
                "order",
                order.id,
                {
                    "order_number": order.order_number,
                    "delivery_date": delivery_date.isoformat(),
                    "location": location.code,
                    "lines": len(validated),
                },
                source,
            )
    except IntegrityError:
        # Lost a race with a concurrent create for the same location and date.
        existing = await orders_crud.active_for(db, location_id, delivery_date)
        raise OrderExistsError(
            "An order already exists for this location and date",
            {"order_id": str(existing.id) if existing else None},
        ) from None
    return await reload(db, order.id)


async def replace_lines(
    db: AsyncSession, actor: CurrentUser, source: Source, order_id: uuid.UUID, version: int, lines: list[dict]
) -> Order:
    _need(actor, "order:edit")
    async with transaction(db):
        order = await _load_for_change(db, actor, order_id, version)
        _require_draft(order)
        await catalog.check_date_for_order(db, order.location, order.delivery_date, existing=True)
        validated = rules.validate_lines(
            _lines_input(lines), await catalog.menu_map(db, order.location, order.delivery_date)
        )
        changes = _apply_lines(order, validated)
        _touch(order, actor)
        if changes:
            await audit.record(
                db, actor, "order.lines_changed", "order", order.id, {"changes": changes}, source
            )
    return await reload(db, order.id)


async def update_notes(
    db: AsyncSession, actor: CurrentUser, source: Source, order_id: uuid.UUID, version: int, notes: str | None
) -> Order:
    _need(actor, "order:edit")
    async with transaction(db):
        order = await _load_for_change(db, actor, order_id, version)
        _require_draft(order)
        await catalog.check_date_for_order(db, order.location, order.delivery_date, existing=True)
        before = order.notes
        order.notes = notes or None
        _touch(order, actor)
        await audit.record(
            db,
            actor,
            "order.notes_changed",
            "order",
            order.id,
            {"before": before, "after": order.notes},
            source,
        )
    return await reload(db, order.id)


async def delete_draft(
    db: AsyncSession, actor: CurrentUser, source: Source, order_id: uuid.UUID, version: int
) -> None:
    _need(actor, "order:edit")
    async with transaction(db):
        order = await _load_for_change(db, actor, order_id, version)
        _require_draft(order)
        await catalog.check_date_for_order(db, order.location, order.delivery_date, existing=True)
        await audit.record(
            db, actor, "order.draft_deleted", "order", order.id, {"order_number": order.order_number}, source
        )
        await db.delete(order)


async def apply_suggestions(
    db: AsyncSession, actor: CurrentUser, source: Source, order_id: uuid.UUID, version: int
) -> Order:
    _need(actor, "order:edit")
    async with transaction(db):
        order = await _load_for_change(db, actor, order_id, version)
        _require_draft(order)
        await catalog.check_date_for_order(db, order.location, order.delivery_date, existing=True)
        menu = await catalog.menu_map(db, order.location, order.delivery_date)
        result = await suggestions.compute(db, order.location, order.delivery_date, menu)
        wanted = [
            rules.LineInput(product_id=s.product_id, quantity=s.quantity)
            for s in result
            if s.quantity > 0 and menu[s.product_id].unavailable_reason is None  # can't be made that day
        ]
        validated = rules.validate_lines(wanted, menu)
        changes = _apply_lines(order, validated, suggested={s.product_id: s.quantity for s in result})
        _touch(order, actor)
        await audit.record(
            db,
            actor,
            "order.suggestions_applied",
            "order",
            order.id,
            {"changes": changes, "lines": len(validated)},
            source,
        )
    return await reload(db, order.id)


@dataclass
class CopyReport:
    skipped: list[dict] = field(default_factory=list)  # {sku, name, reason}
    adjusted: list[dict] = field(default_factory=list)  # {sku, name, from, to}


async def copy_from(
    db: AsyncSession,
    actor: CurrentUser,
    source: Source,
    order_id: uuid.UUID,
    version: int,
    source_order_id: uuid.UUID,
) -> tuple[Order, CopyReport]:
    _need(actor, "order:edit")
    report = CopyReport()
    async with transaction(db):
        order = await _load_for_change(db, actor, order_id, version)
        _require_draft(order)
        await catalog.check_date_for_order(db, order.location, order.delivery_date, existing=True)
        src = await orders_crud.get(db, actor, source_order_id)
        if src is None or src.delivery_location_id != order.delivery_location_id or src.id == order.id:
            raise NotFoundError("Source order not found for this location")
        menu = await catalog.menu_map(db, order.location, order.delivery_date)
        wanted: list[rules.LineInput] = []
        for line in src.lines:
            entry = menu.get(line.product_id)
            if entry is None or not entry.is_available or entry.unavailable_reason:
                reason = (
                    "not on menu"
                    if entry is None
                    else "not available"
                    if not entry.is_available
                    else f"unavailable on this date ({entry.unavailable_reason})"
                )
                report.skipped.append({"sku": line.product.sku, "name": line.product.name, "reason": reason})
                continue
            qty = rules.clamp(line.quantity, entry)
            if qty != line.quantity:
                report.adjusted.append(
                    {"sku": entry.sku, "name": entry.name, "from": line.quantity, "to": qty}
                )
            wanted.append(rules.LineInput(product_id=entry.product_id, quantity=qty))
        changes = _apply_lines(order, rules.validate_lines(wanted, menu))
        _touch(order, actor)
        await audit.record(
            db,
            actor,
            "order.copied",
            "order",
            order.id,
            {
                "source_order": src.order_number,
                "changes": changes,
                "skipped": report.skipped,
                "adjusted": report.adjusted,
            },
            source,
        )
    return await reload(db, order.id), report


# ---------------------------------------------------------------- place / cancel


async def place(
    db: AsyncSession, actor: CurrentUser, source: Source, order_id: uuid.UUID, version: int
) -> tuple[Order, list[dict]]:
    """Re-validate, re-price, mark PLACED and enqueue OrderPlaced — all in one transaction."""
    _need(actor, "order:place")
    async with transaction(db):
        order = await _load_for_change(db, actor, order_id, version)
        _require_draft(order)
        await catalog.check_date_for_order(db, order.location, order.delivery_date, existing=True)
        if not order.lines:
            raise OrderEmptyError("Add at least one product before placing the order")
        menu = await catalog.menu_map(db, order.location, order.delivery_date)
        before = {line.product_id: line.unit_price for line in order.lines}
        validated = rules.validate_lines(
            [rules.LineInput(product_id=line.product_id, quantity=line.quantity) for line in order.lines],
            menu,
        )
        repriced = [
            {
                "sku": v.sku,
                "name": menu[v.product_id].name,
                "old_price": str(before[v.product_id]),
                "new_price": str(v.unit_price),
            }
            for v in validated
            if before[v.product_id] != v.unit_price
        ]
        _apply_lines(order, validated)
        order.status = "PLACED"
        order.placed_by = actor.id
        order.placed_at = now()
        order.placed_source = source
        _touch(order, actor)
        await db.flush()
        await db.refresh(order, ["placer"])
        await audit.record(
            db,
            actor,
            "order.placed",
            "order",
            order.id,
            {
                "order_number": order.order_number,
                "total_amount": str(order.total_amount),
                "repriced": repriced,
            },
            source,
        )
        await outbox.enqueue(db, "OrderPlaced", snapshot(order, menu))
    return await reload(db, order.id), repriced


async def cancel(
    db: AsyncSession, actor: CurrentUser, source: Source, order_id: uuid.UUID, version: int, reason: str
) -> Order:
    _need(actor, "order:cancel")
    async with transaction(db):
        order = await _load_for_change(db, actor, order_id, version)
        if order.status != "PLACED":
            raise OrderNotPlacedError(
                f"Order {order.order_number} is {order.status.lower()}; only placed orders can be cancelled"
            )
        rules.check_before_cutoff(order.location, order.delivery_date, now(), business_tz())
        order.status = "CANCELLED"
        order.cancelled_by = actor.id
        order.cancelled_at = now()
        order.cancel_reason = reason
        _touch(order, actor)
        await db.flush()
        await audit.record(
            db,
            actor,
            "order.cancelled",
            "order",
            order.id,
            {"order_number": order.order_number, "reason": reason},
            source,
        )
        await outbox.enqueue(
            db,
            "OrderCancelled",
            snapshot(order),
            Cancellation(
                reason=reason,
                cancelled_at=order.cancelled_at,
                cancelled_by=UserRef(id=actor.id, name=actor.full_name),
            ),
        )
    return await reload(db, order.id)
