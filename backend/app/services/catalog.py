from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.dependencies import CurrentUser
from app.core.exceptions import NotFoundError
from app.core.time import business_tz, now, today
from app.crud import catalog as catalog_crud
from app.models import DeliveryLocation, MenuItem, Order, ProductUnavailability
from app.services import ordering_rules as rules


def to_entry(item: MenuItem) -> rules.MenuEntry:
    return rules.MenuEntry(
        product_id=item.product_id,
        sku=item.product.sku,
        name=item.product.name,
        unit_price=item.unit_price,
        min_qty=item.min_qty,
        max_qty=item.max_qty,
        par_qty=item.par_qty,
        is_available=item.is_available and item.product.is_active,
    )


async def require_location(db: AsyncSession, actor: CurrentUser, location_id: int) -> DeliveryLocation:
    location = await catalog_crud.get_location(db, actor, location_id)
    if location is None:
        raise NotFoundError("Delivery location not found")
    return location


async def unavailable_on(db: AsyncSession, on: date) -> dict[int, str]:
    """product_id → reason, for products production can't make on that date (spec 05)."""
    rows = await db.execute(
        select(ProductUnavailability.product_id, ProductUnavailability.reason).where(
            ProductUnavailability.from_date <= on, ProductUnavailability.to_date >= on
        )
    )
    return {pid: reason or "unavailable" for pid, reason in rows.all()}


async def menu_map(
    db: AsyncSession, location: DeliveryLocation, on: date | None = None
) -> dict[int, rules.MenuEntry]:
    """The location's menu; with `on`, products unavailable that day carry `unavailable_reason`."""
    menu = {i.product_id: to_entry(i) for i in await catalog_crud.menu_items(db, location.menu_id)}
    if on is not None:
        for pid, reason in (await unavailable_on(db, on)).items():
            if pid in menu:
                menu[pid] = replace(menu[pid], unavailable_reason=reason)
    return menu


@dataclass
class DeliveryDateInfo:
    delivery_date: date
    cutoff_at: datetime
    cutoff_passed: bool
    order: Order | None


async def delivery_dates(db: AsyncSession, actor: CurrentUser, location_id: int) -> list[DeliveryDateInfo]:
    location = await require_location(db, actor, location_id)
    horizon = get_settings().order_horizon_days
    start = today()
    exceptions = await catalog_crud.exceptions_between(
        db, location.id, start, start + timedelta(days=horizon)
    )
    dates = rules.delivery_dates(location, exceptions, start, horizon)
    orders = {
        o.delivery_date: o
        for o in await db.scalars(
            select(Order).where(
                Order.delivery_location_id == location.id,
                Order.delivery_date.in_(dates),
                Order.status != "CANCELLED",
            )
        )
    }
    tz, current = business_tz(), now()
    out = []
    for d in dates:
        cutoff = rules.cutoff_at(location, d, tz)
        out.append(DeliveryDateInfo(d, cutoff, current >= cutoff, orders.get(d)))
    return out


async def check_date_for_order(
    db: AsyncSession, location: DeliveryLocation, d: date, *, existing: bool = False
) -> None:
    """Raise INVALID_DELIVERY_DATE or ORDER_CUTOFF_PASSED if an order can't be created/changed for `d`.

    For an existing order the cutoff is checked first: "cutoff passed" explains more than "in the past".
    """
    horizon = get_settings().order_horizon_days
    exceptions = await catalog_crud.exceptions_between(db, location.id, d, d)
    if existing:
        rules.check_before_cutoff(location, d, now(), business_tz())
    rules.check_delivery_date(location, d, exceptions, today(), horizon)
    rules.check_before_cutoff(location, d, now(), business_tz())
