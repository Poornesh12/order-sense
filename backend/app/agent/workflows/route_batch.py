"""Route batch build (spec 05, Req 2): workflow first, agents second.

Plain service calls build the drafts (fast, cheap, deterministic). Model calls are used only for the
per-draft review, where judgment helps: one `draft_reviewer` sub-agent per draft, in parallel with
bounded concurrency. The orchestrator gets back a compact report, not the reviewers' conversations."""

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal

from sqlalchemy import select

from app.agent.reviewer import DRAFT_REVIEWER, merged_status, review_facts
from app.agent.subagents import SubAgentResult, run_many
from app.agent.tools.base import ToolContext, ToolError
from app.core.exceptions import AppError
from app.models import Order, Route
from app.services import catalog, insights
from app.services import orders as orders_service

Strategy = Literal["suggestions", "copy_same_weekday_last_week", "par"]
MAX_LOCATIONS = 30


@dataclass
class LocationOutcome:
    code: str
    name: str
    action: str  # created | filled | kept | skipped
    order_number: str | None = None
    order_id: object = None
    reason: str | None = None
    line_count: int = 0
    total: str = "0.00"
    skipped_products: list[dict] = field(default_factory=list)
    clamped: list[dict] = field(default_factory=list)
    review: str = "not_reviewed"
    notes: list[str] = field(default_factory=list)
    changes: list[dict] = field(default_factory=list)

    def brief(self) -> dict:
        out = {
            "location": self.code,
            "location_name": self.name,
            "action": self.action,
            "order_number": self.order_number,
            "lines": self.line_count,
            "total": self.total,
            "review": self.review,
            "notes": self.notes[:2],
        }
        if self.reason:
            out["reason"] = self.reason
        if self.skipped_products:
            out["skipped_products"] = [p["sku"] for p in self.skipped_products][:5]
        if self.changes:
            out["reviewer_changes"] = [f"{c['sku']}: {c['from']}→{c['to']}" for c in self.changes][:5]
        return out


async def _route(db, ctx: ToolContext, code: str) -> Route:
    route = await db.scalar(select(Route).where(Route.code == code.strip().upper(), Route.is_active))
    if route is None or (ctx.actor.route_ids is not None and route.id not in ctx.actor.route_ids):
        raise ToolError("NOT_FOUND", f"No route {code!r} among your routes.")
    return route


async def _fill(db, ctx: ToolContext, order: Order, strategy: Strategy, outcome: LocationOutcome) -> Order:
    actor, src = ctx.actor, "assistant"
    if strategy == "copy_same_weekday_last_week":
        last = await db.scalar(
            select(Order).where(
                Order.delivery_location_id == order.delivery_location_id,
                Order.delivery_date == order.delivery_date - timedelta(days=7),
                Order.status == "PLACED",
            )
        )
        if last is not None:
            order, report = await orders_service.copy_from(db, actor, src, order.id, order.version, last.id)
            outcome.skipped_products, outcome.clamped = report.skipped, report.adjusted
            return order
        outcome.notes.append("No order on the same weekday last week; used suggestions instead.")
        strategy = "suggestions"
    if strategy == "par":
        menu = await catalog.menu_map(db, order.location, order.delivery_date)
        lines = [
            {"sku": e.sku, "quantity": e.par_qty}
            for e in menu.values()
            if e.par_qty and e.is_available and e.unavailable_reason is None
        ]
        return await orders_service.replace_lines(db, actor, src, order.id, order.version, lines)
    return await orders_service.apply_suggestions(db, actor, src, order.id, order.version)


async def build_drafts(
    ctx: ToolContext,
    route_code: str,
    delivery_date: date,
    strategy: Strategy,
    location_codes: list[str] | None = None,
) -> list[LocationOutcome]:
    """Step 1 (no model): one draft per in-scope location delivering that day without a placed order.

    Existing drafts are kept as they are (a person's work is never overwritten); an empty draft is filled.
    Autopilot runs skip drafts made by a person. Each location is its own transaction."""
    wanted = {c.strip().upper() for c in location_codes or []}
    async with ctx.session() as db:
        route = await _route(db, ctx, route_code)
        _, missing = await insights.missing_orders(db, ctx.actor, delivery_date)
    targets = [
        m for m in missing if m.location.route_id == route.id and (not wanted or m.location.code in wanted)
    ]
    if len(targets) > MAX_LOCATIONS:
        raise ToolError("TOO_MANY_LOCATIONS", f"At most {MAX_LOCATIONS} locations per batch")
    outcomes: list[LocationOutcome] = []
    for m in targets:
        loc = m.location
        out = LocationOutcome(loc.code, loc.name, "skipped")
        outcomes.append(out)
        if m.seconds_left <= 0:
            out.reason = "cutoff passed"
            continue
        try:
            async with ctx.session() as db:
                draft = m.draft and await db.get(Order, m.draft.id)
                if draft is not None:
                    out.order_number, out.order_id = draft.order_number, draft.id
                    if ctx.trigger == "autopilot" and not draft.created_by_autopilot:
                        out.reason = "a person's draft; left unchanged"
                        continue
                    if draft.lines:
                        out.action = "kept"
                    else:
                        draft = await _fill(db, ctx, draft, strategy, out)
                        out.action = "filled"
                else:
                    draft = await orders_service.create_draft(
                        db,
                        ctx.actor,
                        "assistant",
                        loc.id,
                        delivery_date,
                        autopilot=ctx.trigger == "autopilot",
                    )
                    draft = await _fill(db, ctx, draft, strategy, out)
                    out.action = "created"
                out.order_number, out.order_id = draft.order_number, draft.id
                out.line_count, out.total = len(draft.lines), f"{draft.total_amount:.2f}"
                if not draft.lines:
                    out.notes.append("Nothing to order from this strategy; the draft is empty.")
        except AppError as exc:
            out.action, out.reason = "skipped", f"{exc.code}: {exc.message}"
    return outcomes


async def review_drafts(ctx: ToolContext, outcomes: list[LocationOutcome]) -> list[SubAgentResult]:
    """Step 2 (model): one reviewer sub-agent per draft that has lines, in parallel (bounded)."""
    reviewable = [o for o in outcomes if o.order_id is not None and o.action != "skipped" and o.line_count]
    facts = []
    async with ctx.session() as db:
        for o in reviewable:
            facts.append(await review_facts(db, await db.get(Order, o.order_id)))
    results: list[SubAgentResult] = []
    if ctx.effective_policy.allow_subagents and ctx.llm is not None and facts:
        results = await run_many(ctx, DRAFT_REVIEWER, facts)
    for i, (o, f) in enumerate(zip(reviewable, facts, strict=True)):
        r = results[i] if i < len(results) else None
        status = r.output["status"] if r and r.ok else None
        o.review = merged_status(status, f["checks"] if not (r and r.ok and r.output["changes"]) else [])
        if r and r.ok:
            o.notes = [*r.output["notes"], *o.notes]
            o.changes = r.output["changes"]
        elif r is not None:
            o.notes.append(f"Review failed ({r.error}).")
        if o.review == "needs_attention" and not o.notes:
            o.notes = [c.split(": ", 1)[-1] for c in f["checks"]][:2]
    async with ctx.session() as db:  # reviewers may have changed lines: report the final drafts
        for o in reviewable:
            order = await db.get(Order, o.order_id, populate_existing=True)
            o.line_count, o.total = len(order.lines), f"{order.total_amount:.2f}"
    return results


def report(outcomes: list[LocationOutcome], reviews: list[SubAgentResult]) -> dict:
    drafts = [o for o in outcomes if o.order_number and o.action != "skipped"]
    return {
        "locations": [o.brief() for o in outcomes],
        "totals": {
            "drafts": len(drafts),
            "skipped": sum(o.action == "skipped" for o in outcomes),
            "needs_attention": sum(o.review == "needs_attention" for o in outcomes),
            "amount": f"{sum(float(o.total) for o in drafts):.2f}",
        },
        "ready_to_place": [o.order_number for o in drafts if o.line_count],
        "reviewer_usage": {
            "runs": len(reviews),
            "input_tokens": sum(r.input_tokens for r in reviews),
            "output_tokens": sum(r.output_tokens for r in reviews),
        },
    }
