"""What happens when production says a product can't be made (spec 05, Req 5.3–5.5)."""

from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import select

from app.agent import autopilot
from app.agent.runner import SessionFactory
from app.agent.tools.policy import inbound_policy
from app.core.database import transaction
from app.core.time import now
from app.events.inbound.contracts import ProductAvailabilityChanged
from app.models import InboundEvent, Order, OrderLine, Product, ProductUnavailability
from app.services import notifications
from app.services import orders as orders_service

TRIGGER = "PRODUCT_UNAVAILABLE"


class HandlerError(Exception):
    pass


@dataclass
class HandlerResult:
    affected: list[str] = field(default_factory=list)
    runs: list[str] = field(default_factory=list)  # autopilot outcome statuses
    notified: list[int] = field(default_factory=list)


async def product_availability(
    session_factory: SessionFactory, event: InboundEvent, detail: ProductAvailabilityChanged, llm, embedder
) -> HandlerResult:
    result = HandlerResult()
    async with session_factory() as db, transaction(db):
        product = await db.scalar(select(Product).where(Product.sku == detail.sku.upper()))
        if product is None:
            raise HandlerError(f"unknown SKU {detail.sku}")
        exists = await db.scalar(
            select(ProductUnavailability.id).where(ProductUnavailability.inbound_event_id == event.id)
        )
        if exists is None:
            db.add(
                ProductUnavailability(
                    product_id=product.id,
                    from_date=detail.unavailable_from,
                    to_date=detail.unavailable_to,
                    reason=detail.reason,
                    inbound_event_id=event.id,
                )
            )
        orders = list(
            await db.scalars(
                select(Order)
                .join(OrderLine, OrderLine.order_id == Order.id)
                .where(
                    OrderLine.product_id == product.id,
                    Order.status.in_(("DRAFT", "PLACED")),
                    Order.delivery_date.between(detail.unavailable_from, detail.unavailable_to),
                )
            )
        )
        product_name = product.name
    current = now()
    affected = [o for o in orders if orders_service.cutoff_of(o) > current]  # can still be changed
    result.affected = [o.order_number for o in affected]
    by_owner: dict[int, list[Order]] = defaultdict(list)
    for o in affected:
        by_owner[o.created_by].append(o)

    dates = (
        f"{detail.unavailable_from:%a %d %b}"
        if detail.unavailable_from == detail.unavailable_to
        else f"{detail.unavailable_from:%a %d %b} – {detail.unavailable_to:%a %d %b}"
    )
    for owner, owned in by_owner.items():
        numbers = sorted(o.order_number for o in owned)
        async with session_factory() as db:
            actor, _ = await autopilot.delegated_actor(db, owner, TRIGGER)
        in_scope = [o for o in owned if actor is not None and o.location.route_id in actor.route_ids]
        if in_scope and llm is not None:
            listing = "\n".join(
                f"- {o.order_number}: {o.location.name} ({o.location.code}), delivery {o.delivery_date}, "
                f"status {o.status}"
                for o in in_scope
            )
            task = (
                f"Production can't make {product_name} ({detail.sku.upper()}) on {dates}"
                f"{': ' + detail.reason if detail.reason else ''}. These orders contain it:\n{listing}\n\n"
                "For each order: find a substitute in the same category that is on that location's menu and "
                "compatible with the location's saved preferences (search_products, get_location_menu), "
                "then call propose_draft_update once per order with the change and a one-sentence rationale "
                "(remove the unavailable product, add the substitute in a similar quantity). For a PLACED "
                "order, still propose: the proposal will tell the user it must be cancelled and re-placed by "
                "a person. Never cancel. Finish with a short summary."
            )
            outcome = await autopilot.run(
                session_factory,
                llm,
                embedder,
                owner,
                TRIGGER,
                task,
                title=f"Autopilot · {product_name} unavailable · {dates}",
                key=autopilot.idempotency_key(owner, TRIGGER, str(event.id), numbers),
                policy=inbound_policy(),
                notify=(
                    "autopilot.proposals_ready",
                    f"{product_name} can't be made {dates}: substitutes proposed",
                    f"Review the suggested changes for {', '.join(o.order_number for o in in_scope)}.",
                ),
            )
            result.runs.append(outcome.status)
        rest = [o for o in owned if o not in in_scope]
        if rest:
            async with session_factory() as db, transaction(db):
                link = f"/orders/{rest[0].id}" if len(rest) == 1 else "/orders"
                await notifications.create(
                    db,
                    owner,
                    "product.unavailable",
                    f"{product_name} can't be made {dates}",
                    f"Affected: {', '.join(o.order_number for o in rest)}. Change them before cutoff.",
                    link=link,
                    dedupe_key=f"unavailable:{event.id}:{owner}",
                )
            result.notified.append(owner)
    return result
