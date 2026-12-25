from pydantic import BaseModel, Field

from app.agent.tools.base import ToolContext, tool
from app.agent.tools.common import order_by_number, order_for_change, order_ref
from app.services import assistant_actions


class PlaceArgs(BaseModel):
    order_number: str = Field(min_length=3, max_length=32)


@tool(
    "request_place_order",
    """Ask the user to confirm placing a DRAFT order. This does NOT place anything: it shows the user a
confirmation card with the lines and totals, and the order is placed only if they press Confirm.
Show the user the totals before calling this.""",
    PlaceArgs,
    "order:place",
    "confirm",
)
async def request_place_order(ctx: ToolContext, args: PlaceArgs) -> dict:
    async with ctx.session() as db:
        order = await order_for_change(db, ctx, args.order_number)
        action = await assistant_actions.create_pending(
            db, ctx.actor, ctx.conversation_id, "PLACE_ORDER", order
        )
        return {
            "status": "awaiting_user_confirmation",
            "action": "place",
            "summary": action.summary,
            "expires_at": action.expires_at.isoformat(),
            "_refs": [
                order_ref(order),
                {
                    "type": "pending_action",
                    "code": str(action.id),
                    "label": "Place order",
                    "key": str(action.id),
                },
            ],
        }


class CancelArgs(BaseModel):
    order_number: str = Field(min_length=3, max_length=32)
    reason: str = Field(min_length=3, max_length=200, description="Why the order is being cancelled")


@tool(
    "request_cancel_order",
    """Ask the user to confirm cancelling a PLACED order before its cutoff. This does NOT cancel anything:
the user sees a confirmation card and the order is cancelled only if they press Confirm.""",
    CancelArgs,
    "order:cancel",
    "confirm",
)
async def request_cancel_order(ctx: ToolContext, args: CancelArgs) -> dict:
    async with ctx.session() as db:
        order = await order_for_change(db, ctx, args.order_number)
        action = await assistant_actions.create_pending(
            db, ctx.actor, ctx.conversation_id, "CANCEL_ORDER", order, reason=args.reason
        )
        return {
            "status": "awaiting_user_confirmation",
            "action": "cancel",
            "summary": action.summary,
            "expires_at": action.expires_at.isoformat(),
            "_refs": [
                order_ref(order),
                {
                    "type": "pending_action",
                    "code": str(action.id),
                    "label": "Cancel order",
                    "key": str(action.id),
                },
            ],
        }


class ProposedLine(BaseModel):
    sku: str = Field(min_length=1, max_length=32)
    quantity: int = Field(ge=0, le=10_000, description="The new quantity; 0 removes the product")


class ProposeArgs(BaseModel):
    order_number: str = Field(min_length=3, max_length=32)
    changes: list[ProposedLine] = Field(min_length=1, max_length=50)
    rationale: str = Field(min_length=10, max_length=500, description="Why, in one or two sentences")


@tool(
    "propose_draft_update",
    """Suggest line changes to an order without making them: the user sees the before → after diff with your
rationale and can Apply or Dismiss it (e.g. a substitute for a product that became unavailable). For a
PLACED order the proposal is advice only: a person must cancel and re-place it.""",
    ProposeArgs,
    "order:edit",
    "confirm",
)
async def propose_draft_update(ctx: ToolContext, args: ProposeArgs) -> dict:
    async with ctx.session() as db:
        order = await order_by_number(db, ctx, args.order_number)
        ctx.effective_policy.check_order(order, proposal=True)
        action = await assistant_actions.create_proposal(
            db,
            ctx.actor,
            ctx.conversation_id,
            order,
            [c.model_dump() for c in args.changes],
            args.rationale,
            ctx.trigger,
        )
        return {
            "status": "awaiting_user_decision",
            "action": "proposal",
            "diff": action.summary["diff"],
            "manual": action.summary["manual"],
            "_refs": [
                order_ref(order),
                {
                    "type": "pending_action",
                    "code": str(action.id),
                    "label": "Proposed changes",
                    "key": str(action.id),
                },
            ],
        }
