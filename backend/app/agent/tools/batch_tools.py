"""Route batch tools (spec 05, Req 2): build a whole route's drafts in one call, place them with one card."""

from typing import Literal

from pydantic import BaseModel, Field

from app.agent.tools.base import ToolContext, tool
from app.agent.tools.common import order_for_change, order_ref, parse_date
from app.services import assistant_actions


class BuildRouteArgs(BaseModel):
    route_code: str = Field(min_length=2, max_length=32, description="Route code such as R-101")
    delivery_date: str = Field(description="ISO delivery date")
    strategy: Literal["suggestions", "copy_same_weekday_last_week", "par"] = Field(
        default="suggestions",
        description="suggestions: usual quantities for that weekday; copy_same_weekday_last_week: the order "
        "placed for the same weekday last week; par: each product's par level",
    )
    location_codes: list[str] | None = Field(
        default=None,
        max_length=30,
        description="Only these locations of the route (default: all that need one)",
    )


@tool(
    "build_route_drafts",
    """Build draft orders for every location on a route that delivers on the date and has no placed order,
in one call, then have each draft checked by a reviewer. Existing drafts are kept, never overwritten.
Returns a short report per location (order number, lines, total, review status, notes) and the order
numbers that are ready to place. It places nothing: use request_place_orders for that.""",
    BuildRouteArgs,
    "order:edit",
    "write",
    timeout_s=300,
)
async def build_route_drafts(ctx: ToolContext, args: BuildRouteArgs) -> dict:
    from app.agent.workflows import route_batch  # imports the runner (sub-agents): load lazily

    outcomes = await route_batch.build_drafts(
        ctx, args.route_code, parse_date(args.delivery_date), args.strategy, args.location_codes
    )
    if not outcomes:
        return {
            "locations": [],
            "note": "Every location on that route already has a placed order or no delivery.",
        }
    reviews = await route_batch.review_drafts(ctx, outcomes)
    out = route_batch.report(outcomes, reviews)
    out["_refs"] = [
        {"type": "order", "code": o.order_number, "label": o.order_number, "key": str(o.order_id)}
        for o in outcomes
        if o.order_id is not None
    ]
    changed = [o.order_number for o in outcomes if o.action in ("created", "filled") or o.changes]
    if changed:
        out["_changed_orders"] = changed
    return out


class PlaceManyArgs(BaseModel):
    order_numbers: list[str] = Field(min_length=1, max_length=30)


@tool(
    "request_place_orders",
    """Ask the user to confirm placing several DRAFT orders with one confirmation card (up to 30). This does
NOT place anything: each order is placed only if the user presses Confirm, and the card shows each order's
lines, total and review notes.""",
    PlaceManyArgs,
    "order:place",
    "confirm",
)
async def request_place_orders(ctx: ToolContext, args: PlaceManyArgs) -> dict:
    numbers = list(dict.fromkeys(n.strip().upper() for n in args.order_numbers))
    async with ctx.session() as db:
        orders = [await order_for_change(db, ctx, n) for n in numbers]
        reviews = await _latest_reviews(db, ctx, numbers)
        action = await assistant_actions.create_batch_pending(
            db, ctx.actor, ctx.conversation_id, orders, reviews, ctx.trigger
        )
    return {
        "status": "awaiting_user_confirmation",
        "action": "place_orders",
        "summary": action.summary,
        "orders": [
            {"order_number": i["order_number"], "location": i["location"]["name"]} for i in action.items
        ],
        "expires_at": action.expires_at.isoformat(),
        "_refs": [
            *[order_ref(o) for o in orders],
            {
                "type": "pending_action",
                "code": str(action.id),
                "label": "Place orders",
                "key": str(action.id),
            },
        ],
    }


async def _latest_reviews(db, ctx: ToolContext, numbers: list[str]) -> dict[str, dict]:
    """The review status and notes the last build_route_drafts in this turn reported, per order."""
    from sqlalchemy import select

    from app.models import AssistantMessage

    rows = await db.scalars(
        select(AssistantMessage.tool_result)
        .where(
            AssistantMessage.conversation_id == ctx.conversation_id,
            AssistantMessage.tool_name == "build_route_drafts",
        )
        .order_by(AssistantMessage.id.desc())
        .limit(3)
    )
    out: dict[str, dict] = {}
    for result in rows:
        for loc in (result or {}).get("locations", []):
            n = loc.get("order_number")
            if n in numbers and n not in out:
                out[n] = {"review": loc.get("review"), "notes": loc.get("notes", [])}
    return out
