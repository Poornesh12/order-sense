from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentUser
from app.crud.scope import scope_to_routes
from app.models import Route


async def list_routes(
    db: AsyncSession, actor: CurrentUser, page: int, page_size: int
) -> tuple[list[Route], int]:
    stmt = scope_to_routes(select(Route), actor, Route.id)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.scalars(stmt.order_by(Route.code).offset((page - 1) * page_size).limit(page_size))
    return list(rows), total


async def get_route(db: AsyncSession, actor: CurrentUser, route_id: int) -> Route | None:
    return await db.scalar(scope_to_routes(select(Route).where(Route.id == route_id), actor, Route.id))


async def all_routes(db: AsyncSession) -> list[Route]:
    return list(await db.scalars(select(Route).order_by(Route.code)))
