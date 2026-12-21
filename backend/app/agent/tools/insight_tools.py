from pydantic import BaseModel, Field

from app.agent.tools.base import ToolContext, tool
from app.agent.tools.common import location_ref, parse_date
from app.services import insights


class MissingArgs(BaseModel):
    delivery_date: str | None = Field(default=None, description="ISO date; default = next open delivery date")


@tool(
    "get_missing_orders",
    """Locations on the user's routes that deliver on a date but have no PLACED order yet, with cutoff,
time left and any existing draft. Default date: the next delivery date whose cutoff hasn't passed.""",
    MissingArgs,
    "order:view",
    "read",
)
async def get_missing_orders(ctx: ToolContext, args: MissingArgs) -> dict:
    async with ctx.session() as db:
        d, items = await insights.missing_orders(
            db, ctx.actor, parse_date(args.delivery_date) if args.delivery_date else None
        )
        return {
            "delivery_date": d.isoformat() if d else None,
            "missing": [
                {
                    "location": m.location.code,
                    "location_name": m.location.name,
                    "route": m.location.route.code,
                    "cutoff_at": m.cutoff_at.isoformat(),
                    "hours_left": round(m.seconds_left / 3600, 1),
                    "draft_order_number": m.draft.order_number if m.draft else None,
                }
                for m in items
            ],
            "_refs": [location_ref(m.location) for m in items],
        }


class InsightArgs(BaseModel):
    date_from: str = Field(description="ISO date")
    date_to: str = Field(description="ISO date, at most one year after date_from")


@tool(
    "get_order_insights",
    """Order statistics for a delivery date range: orders and amounts by status, route and day, and the top
products by quantity.""",
    InsightArgs,
    "insights:view",
    "read",
)
async def get_order_insights(ctx: ToolContext, args: InsightArgs) -> dict:
    async with ctx.session() as db:
        start, end = parse_date(args.date_from, "date_from"), parse_date(args.date_to, "date_to")
        summary = await insights.summary(db, ctx.actor, start, end)
        summary["from"], summary["to"] = start.isoformat(), end.isoformat()
        summary["by_day"] = [{**d, "date": d["date"].isoformat()} for d in summary["by_day"]]
        return summary
