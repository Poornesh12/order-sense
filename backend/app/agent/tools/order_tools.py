from typing import Literal

from pydantic import BaseModel, Field

from app.agent.tools.base import ToolContext, ToolError, tool
from app.agent.tools.common import (
    location_by_code,
    location_ref,
    order_by_number,
    order_detail,
    order_for_change,
    order_ref,
    parse_date,
)
from app.crud import orders as orders_crud
from app.services import orders as orders_service


class ListOrdersArgs(BaseModel):
    location_code: str | None = None
    status: Literal["DRAFT", "PLACED", "CANCELLED"] | None = None
    date_from: str | None = Field(default=None, description="ISO date, inclusive")
    date_to: str | None = Field(default=None, description="ISO date, inclusive")


@tool(
    "list_orders",
    """List orders on the user's routes, newest delivery date first, filtered by location, status and
delivery date range. Returns order numbers, status, date and totals.""",
    ListOrdersArgs,
    "order:view",
    "read",
)
async def list_orders(ctx: ToolContext, args: ListOrdersArgs) -> dict:
    async with ctx.session() as db:
        loc = await location_by_code(db, ctx, args.location_code) if args.location_code else None
        orders, total = await orders_crud.list_orders(
            db,
            ctx.actor,
            location_id=loc.id if loc else None,
            status=args.status,
            date_from=parse_date(args.date_from, "date_from") if args.date_from else None,
            date_to=parse_date(args.date_to, "date_to") if args.date_to else None,
            page_size=50,
        )
        return {
            "total": total,
            "orders": [
                {
                    "order_number": o.order_number,
                    "status": o.status,
                    "location": o.location.code,
                    "location_name": o.location.name,
                    "delivery_date": o.delivery_date.isoformat(),
                    "total_quantity": o.total_quantity,
                    "total_amount": f"{o.total_amount:.2f}",
                }
                for o in orders
            ],
            "_refs": [order_ref(o) for o in orders[:10]],
        }


class OrderArgs(BaseModel):
    order_number: str = Field(min_length=3, max_length=32, description="e.g. OS-2026-000123")


@tool(
    "get_order",
    """Full details of one order: status, lines, totals, cutoff, publish status and what can still be done
with it (edit / place / cancel).""",
    OrderArgs,
    "order:view",
    "read",
)
async def get_order(ctx: ToolContext, args: OrderArgs) -> dict:
    async with ctx.session() as db:
        order = await order_by_number(db, ctx, args.order_number)
        return {"order": await order_detail(db, ctx, order), "_refs": [order_ref(order)]}


class LineArg(BaseModel):
    sku: str = Field(min_length=1, max_length=32)
    quantity: float = Field(description="Whole number of units")


class CreateDraftArgs(BaseModel):
    location_code: str = Field(min_length=1, max_length=32)
    delivery_date: str = Field(description="ISO date of delivery")
    lines: list[LineArg] = Field(default_factory=list, max_length=100)
    use_suggestions: bool = Field(default=False, description="Fill the draft with suggested quantities")


@tool(
    "create_draft_order",
    """Create a DRAFT order for a location and delivery date, either with the given lines or filled with
suggested quantities (use_suggestions=true). Fails with ORDER_EXISTS if an order already exists for that
location and date — then edit that order instead. Does NOT place the order.""",
    CreateDraftArgs,
    "order:edit",
    "write",
)
async def create_draft_order(ctx: ToolContext, args: CreateDraftArgs) -> dict:
    async with ctx.session() as db:
        loc = await location_by_code(db, ctx, args.location_code)
        lines = [] if args.use_suggestions else [{"sku": x.sku, "quantity": x.quantity} for x in args.lines]
        order = await orders_service.create_draft(
            db,
            ctx.actor,
            "assistant",
            loc.id,
            parse_date(args.delivery_date),
            lines,
            autopilot=ctx.trigger == "autopilot",
        )
        if args.use_suggestions:
            order = await orders_service.apply_suggestions(
                db, ctx.actor, "assistant", order.id, order.version
            )
        return {
            "created": await order_detail(db, ctx, order),
            "_refs": [order_ref(order), location_ref(loc)],
            "_changed_order": order.order_number,
        }


class UpdateLinesArgs(BaseModel):
    order_number: str = Field(min_length=3, max_length=32)
    changes: list[LineArg] = Field(min_length=1, max_length=100)
    mode: Literal["set", "add"] = Field(
        default="set",
        description="set: the given quantity becomes the line quantity (0 removes it); "
        "add: the quantity is added to the current one (negative to reduce)",
    )


@tool(
    "update_draft_lines",
    """Change quantities on a DRAFT order. Only the listed SKUs change; other lines stay as they are.
Always uses the latest version of the order.""",
    UpdateLinesArgs,
    "order:edit",
    "write",
)
async def update_draft_lines(ctx: ToolContext, args: UpdateLinesArgs) -> dict:
    async with ctx.session() as db:
        order = await order_for_change(db, ctx, args.order_number)
        current = {line.product.sku.upper(): line.quantity for line in order.lines}
        for change in args.changes:
            sku = change.sku.strip().upper()
            new = change.quantity if args.mode == "set" else current.get(sku, 0) + change.quantity
            if new < 0:
                raise ToolError("INVALID_QUANTITY", f"{sku} would go below zero")
            current[sku] = new
        lines = [{"sku": sku, "quantity": q} for sku, q in current.items() if q]
        order = await orders_service.replace_lines(db, ctx.actor, "assistant", order.id, order.version, lines)
        return {
            "updated": await order_detail(db, ctx, order),
            "_refs": [order_ref(order)],
            "_changed_order": order.order_number,
        }


class CopyArgs(BaseModel):
    order_number: str = Field(min_length=3, max_length=32, description="The DRAFT to fill")
    source_order_number: str = Field(
        min_length=3, max_length=32, description="A previous order of the same location"
    )


@tool(
    "copy_previous_order",
    """Replace a DRAFT's lines with the lines of a previous order of the same location, at current prices.
Reports products that were skipped (no longer on the menu) or adjusted to current limits.""",
    CopyArgs,
    "order:edit",
    "write",
)
async def copy_previous_order(ctx: ToolContext, args: CopyArgs) -> dict:
    async with ctx.session() as db:
        order = await order_for_change(db, ctx, args.order_number)
        source = await order_by_number(db, ctx, args.source_order_number)
        order, report = await orders_service.copy_from(
            db, ctx.actor, "assistant", order.id, order.version, source.id
        )
        return {
            "updated": await order_detail(db, ctx, order),
            "skipped": report.skipped,
            "adjusted": report.adjusted,
            "_refs": [order_ref(order)],
            "_changed_order": order.order_number,
        }
