import uuid
from datetime import date, timedelta

from sqlalchemy import Select, extract, func, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentUser
from app.crud.scope import scope_to_routes
from app.models import DeliveryLocation, Order, OutboxEvent


def scoped_orders(actor: CurrentUser) -> Select:
    stmt = select(Order).join(Order.location)
    return scope_to_routes(stmt, actor, DeliveryLocation.route_id)


async def get(
    db: AsyncSession, actor: CurrentUser, order_id: uuid.UUID, *, for_update: bool = False
) -> Order | None:
    stmt = scoped_orders(actor).where(Order.id == order_id)
    if for_update:
        stmt = stmt.with_for_update(of=Order)
    return await db.scalar(stmt)


async def get_by_number(db: AsyncSession, actor: CurrentUser, number: str) -> Order | None:
    return await db.scalar(scoped_orders(actor).where(func.upper(Order.order_number) == number.upper()))


async def active_for(db: AsyncSession, location_id: int, d: date) -> Order | None:
    return await db.scalar(
        select(Order).where(
            Order.delivery_location_id == location_id, Order.delivery_date == d, Order.status != "CANCELLED"
        )
    )


async def list_orders(
    db: AsyncSession,
    actor: CurrentUser,
    *,
    route_id: int | None = None,
    location_id: int | None = None,
    status: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    q: str | None = None,
    created_by: int | None = None,
    page: int = 1,
    page_size: int = 20,
    newest_first: bool = True,
) -> tuple[list[Order], int]:
    stmt = scoped_orders(actor)
    if route_id is not None:
        stmt = stmt.where(DeliveryLocation.route_id == route_id)
    if location_id is not None:
        stmt = stmt.where(Order.delivery_location_id == location_id)
    if status:
        stmt = stmt.where(Order.status == status)
    if date_from:
        stmt = stmt.where(Order.delivery_date >= date_from)
    if date_to:
        stmt = stmt.where(Order.delivery_date <= date_to)
    if q:
        stmt = stmt.where(or_(Order.order_number.ilike(f"%{q}%"), DeliveryLocation.name.ilike(f"%{q}%")))
    if created_by is not None:
        stmt = stmt.where(Order.created_by == created_by)
    total = await db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    order = (Order.delivery_date.desc(), Order.updated_at.desc()) if newest_first else (Order.delivery_date,)
    rows = await db.scalars(stmt.order_by(*order).offset((page - 1) * page_size).limit(page_size))
    return list(rows.unique()), total


async def history_for_suggestions(db: AsyncSession, location_id: int, delivery_date: date) -> list[Order]:
    """Last ≤4 PLACED orders for the same weekday within 8 weeks before `delivery_date`."""
    stmt = (
        select(Order)
        .where(
            Order.delivery_location_id == location_id,
            Order.status == "PLACED",
            Order.delivery_date < delivery_date,
            Order.delivery_date >= delivery_date - timedelta(weeks=8),
            extract("isodow", Order.delivery_date) == delivery_date.isoweekday(),
        )
        .order_by(Order.delivery_date.desc())
        .limit(4)
    )
    return list((await db.scalars(stmt)).unique())


async def publish_statuses(db: AsyncSession, order_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not order_ids:
        return {}
    stmt = (
        select(OutboxEvent.aggregate_id, OutboxEvent.status)
        .where(OutboxEvent.aggregate_id.in_(order_ids))
        .ext(distinct_on(OutboxEvent.aggregate_id))
        .order_by(OutboxEvent.aggregate_id, OutboxEvent.created_at.desc())
    )
    return {row[0]: row[1] for row in (await db.execute(stmt)).all()}


async def next_order_number(db: AsyncSession, year: int) -> str:
    n = await db.scalar(select(func.nextval("order_number_seq")))
    return f"OS-{year}-{n:06d}"
