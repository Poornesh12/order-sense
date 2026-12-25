"""Helpers shared by tools: resolving business codes within the actor's scope, and references."""

from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.tools.base import ToolContext, ToolError
from app.core.time import business_tz
from app.crud import catalog as catalog_crud
from app.crud import orders as orders_crud
from app.models import DeliveryLocation, Order
from app.services import orders as orders_service

WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


async def location_by_code(db: AsyncSession, ctx: ToolContext, code: str) -> DeliveryLocation:
    loc = await catalog_crud.get_location_by_code(db, ctx.actor, code.strip())
    if loc is None:
        raise ToolError(
            "NOT_FOUND",
            f"No delivery location with code {code!r} on your routes. "
            "Use list_delivery_locations to find codes.",
        )
    return loc


async def order_by_number(db: AsyncSession, ctx: ToolContext, number: str) -> Order:
    order = await orders_crud.get_by_number(db, ctx.actor, number.strip())
    if order is None:
        raise ToolError("NOT_FOUND", f"No order {number!r} on your routes.")
    return order


async def order_for_change(db: AsyncSession, ctx: ToolContext, number: str) -> Order:
    """An order this run may change: in the user's scope AND allowed by the run's tool policy."""
    order = await order_by_number(db, ctx, number)
    ctx.effective_policy.check_order(order)
    return order


def location_ref(loc: DeliveryLocation) -> dict:
    return {"type": "location", "code": loc.code, "label": loc.name, "key": str(loc.id)}


def order_ref(order: Order) -> dict:
    return {"type": "order", "code": order.order_number, "label": order.order_number, "key": str(order.id)}


def location_brief(loc: DeliveryLocation) -> dict:
    return {
        "code": loc.code,
        "name": loc.name,
        "route": loc.route.code,
        "account": loc.account.name,
        "delivery_days": [WEEKDAY_NAMES[d - 1] for d in sorted(loc.delivery_weekdays)],
        "cutoff_rule": f"{loc.cutoff_days_before} day(s) before at {loc.cutoff_time.strftime('%H:%M')} "
        f"{business_tz().key}",
    }


async def order_detail(db: AsyncSession, ctx: ToolContext, order: Order) -> dict:
    v = await orders_service.view(db, ctx.actor, order)
    return {
        "order_number": order.order_number,
        "status": order.status,
        "location": {"code": order.location.code, "name": order.location.name},
        "delivery_date": order.delivery_date.isoformat(),
        "delivery_weekday": order.delivery_date.strftime("%A"),
        "cutoff_at": v.cutoff_at.isoformat(),
        "cutoff_passed": v.cutoff_passed,
        "version": order.version,
        "publish_status": v.publish_status,
        "total_quantity": order.total_quantity,
        "total_amount": f"{order.total_amount:.2f}",
        "notes": order.notes,
        "lines": [
            {
                "sku": line.product.sku,
                "name": line.product.name,
                "quantity": line.quantity,
                "unit_price": f"{line.unit_price:.2f}",
                "line_amount": f"{line.line_amount:.2f}",
            }
            for line in sorted(order.lines, key=lambda x: x.product.name)
        ],
        "allowed_actions": {
            "edit": v.allowed.can_edit,
            "place": v.allowed.can_place,
            "cancel": v.allowed.can_cancel,
        },
        "created_by": order.creator.full_name,
        "placed_by": order.placer.full_name if order.placer else None,
    }


def parse_date(value: str, field: str = "delivery_date") -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ToolError("INVALID_ARGUMENTS", f"{field} must be an ISO date like 2027-03-10") from None
