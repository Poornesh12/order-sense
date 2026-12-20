from datetime import date

from sqlalchemy import Select, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentUser
from app.crud.scope import scope_to_routes
from app.models import DeliveryLocation, MenuItem, Product, ServiceException


def _locations_stmt(actor: CurrentUser) -> Select:
    stmt = select(DeliveryLocation).where(DeliveryLocation.is_active.is_(True))
    return scope_to_routes(stmt, actor, DeliveryLocation.route_id)


async def list_locations(
    db: AsyncSession,
    actor: CurrentUser,
    *,
    route_id: int | None = None,
    q: str | None = None,
    weekday: int | None = None,
    page: int = 1,
    page_size: int = 100,
) -> tuple[list[DeliveryLocation], int]:
    stmt = _locations_stmt(actor)
    if route_id is not None:
        stmt = stmt.where(DeliveryLocation.route_id == route_id)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(DeliveryLocation.name.ilike(like), DeliveryLocation.code.ilike(like)))
    if weekday is not None:
        stmt = stmt.where(literal(weekday) == func.any(DeliveryLocation.delivery_weekdays))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.scalars(
        stmt.order_by(DeliveryLocation.name).offset((page - 1) * page_size).limit(page_size)
    )
    return list(rows.unique()), total


async def all_locations(db: AsyncSession, actor: CurrentUser) -> list[DeliveryLocation]:
    return list((await db.scalars(_locations_stmt(actor).order_by(DeliveryLocation.name))).unique())


async def get_location(db: AsyncSession, actor: CurrentUser, location_id: int) -> DeliveryLocation | None:
    return await db.scalar(_locations_stmt(actor).where(DeliveryLocation.id == location_id))


async def get_location_by_code(db: AsyncSession, actor: CurrentUser, code: str) -> DeliveryLocation | None:
    return await db.scalar(_locations_stmt(actor).where(func.upper(DeliveryLocation.code) == code.upper()))


async def menu_items(
    db: AsyncSession, menu_id: int, *, q: str | None = None, category: str | None = None
) -> list[MenuItem]:
    stmt = (
        select(MenuItem)
        .join(MenuItem.product)
        .where(MenuItem.menu_id == menu_id, Product.is_active.is_(True))
    )
    if category:
        stmt = stmt.where(Product.category == category)
    if q:
        # Typo-tolerant: substring, SKU prefix, or trigram word similarity (pg_trgm).
        sim = func.word_similarity(q, Product.name)
        stmt = stmt.where(or_(Product.name.ilike(f"%{q}%"), Product.sku.ilike(f"{q}%"), sim > 0.35)).order_by(
            sim.desc(), Product.name
        )
    else:
        stmt = stmt.order_by(Product.category, Product.name)
    return list((await db.scalars(stmt)).unique())


async def exceptions_between(db: AsyncSession, location_id: int, start: date, end: date) -> set[date]:
    stmt = select(ServiceException.date).where(
        or_(
            ServiceException.delivery_location_id == location_id,
            ServiceException.delivery_location_id.is_(None),
        ),
        ServiceException.date.between(start, end),
    )
    return set(await db.scalars(stmt))


async def exceptions_on(db: AsyncSession, d: date) -> tuple[bool, set[int]]:
    """(applies to all locations?, location ids with an exception) for one date."""
    rows = (
        await db.execute(select(ServiceException.delivery_location_id).where(ServiceException.date == d))
    ).all()
    ids = {r[0] for r in rows}
    return None in ids, {i for i in ids if i is not None}
