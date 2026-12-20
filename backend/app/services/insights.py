from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Date, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.dependencies import CurrentUser
from app.core.time import business_tz, now, today
from app.crud import catalog as catalog_crud
from app.crud.scope import scope_to_routes
from app.models import DeliveryLocation, Order, OrderLine, Product, Route, ServiceException
from app.services import ordering_rules as rules


@dataclass
class MissingOrder:
    location: DeliveryLocation
    cutoff_at: datetime
    seconds_left: int
    draft: Order | None


async def _exceptions(db: AsyncSession, start: date, end: date) -> dict[date, set[int | None]]:
    rows = (
        await db.execute(
            select(ServiceException.date, ServiceException.delivery_location_id).where(
                ServiceException.date.between(start, end)
            )
        )
    ).all()
    out: dict[date, set[int | None]] = {}
    for d, loc in rows:
        out.setdefault(d, set()).add(loc)
    return out


def _delivers(loc: DeliveryLocation, d: date, exc: dict[date, set[int | None]]) -> bool:
    blocked = exc.get(d, set())
    return d.isoweekday() in loc.delivery_weekdays and None not in blocked and loc.id not in blocked


async def next_open_delivery_date(db: AsyncSession, actor: CurrentUser) -> date | None:
    """First date on which some in-scope location receives a delivery and its cutoff hasn't passed."""
    locations = await catalog_crud.all_locations(db, actor)
    start, horizon = today(), get_settings().order_horizon_days
    exc = await _exceptions(db, start, start + timedelta(days=horizon))
    tz, current = business_tz(), now()
    for i in range(horizon + 1):
        d = start + timedelta(days=i)
        if any(_delivers(loc, d, exc) and rules.cutoff_at(loc, d, tz) > current for loc in locations):
            return d
    return None


async def missing_orders(
    db: AsyncSession, actor: CurrentUser, d: date | None
) -> tuple[date | None, list[MissingOrder]]:
    if d is None:
        d = await next_open_delivery_date(db, actor)
        if d is None:
            return None, []
    locations = await catalog_crud.all_locations(db, actor)
    exc = await _exceptions(db, d, d)
    delivering = [loc for loc in locations if _delivers(loc, d, exc)]
    orders = {
        o.delivery_location_id: o
        for o in await db.scalars(
            select(Order).where(
                Order.delivery_date == d,
                Order.status != "CANCELLED",
                Order.delivery_location_id.in_([loc.id for loc in delivering]),
            )
        )
    }
    tz, current = business_tz(), now()
    out = []
    for loc in delivering:
        order = orders.get(loc.id)
        if order is not None and order.status == "PLACED":
            continue
        cutoff = rules.cutoff_at(loc, d, tz)
        out.append(MissingOrder(loc, cutoff, max(0, int((cutoff - current).total_seconds())), order))
    out.sort(key=lambda m: (m.cutoff_at, m.location.name))
    return d, out


async def summary(db: AsyncSession, actor: CurrentUser, start: date, end: date) -> dict:
    base = scope_to_routes(
        select(Order).join(Order.location).where(Order.delivery_date.between(start, end)),
        actor,
        DeliveryLocation.route_id,
    ).subquery()

    by_status = (
        await db.execute(
            select(base.c.status, func.count(), func.coalesce(func.sum(base.c.total_amount), 0)).group_by(
                base.c.status
            )
        )
    ).all()

    placed = select(base).where(base.c.status == "PLACED").subquery()
    by_route = (
        await db.execute(
            select(
                Route.code,
                Route.name,
                func.count(placed.c.id),
                func.coalesce(func.sum(placed.c.total_amount), 0),
            )
            .join(DeliveryLocation, DeliveryLocation.route_id == Route.id)
            .join(placed, placed.c.delivery_location_id == DeliveryLocation.id)
            .group_by(Route.code, Route.name)
            .order_by(Route.code)
        )
    ).all()
    by_day = (
        await db.execute(
            select(
                cast(placed.c.delivery_date, Date),
                func.count(),
                func.coalesce(func.sum(placed.c.total_amount), 0),
            )
            .group_by(placed.c.delivery_date)
            .order_by(placed.c.delivery_date)
        )
    ).all()
    top = (
        await db.execute(
            select(
                Product.sku,
                Product.name,
                func.sum(OrderLine.quantity).label("qty"),
                func.sum(OrderLine.line_amount),
            )
            .join(OrderLine, OrderLine.product_id == Product.id)
            .join(placed, placed.c.id == OrderLine.order_id)
            .group_by(Product.sku, Product.name)
            .order_by(func.sum(OrderLine.quantity).desc())
            .limit(10)
        )
    ).all()

    def money(v) -> str:
        return f"{Decimal(v):.2f}"

    return {
        "from": start,
        "to": end,
        "by_status": [{"status": s, "orders": n, "amount": money(a)} for s, n, a in by_status],
        "by_route": [{"code": c, "name": nm, "orders": n, "amount": money(a)} for c, nm, n, a in by_route],
        "by_day": [{"date": d, "orders": n, "amount": money(a)} for d, n, a in by_day],
        "top_products": [
            {"sku": s, "name": nm, "quantity": int(q), "amount": money(a)} for s, nm, q, a in top
        ],
    }
