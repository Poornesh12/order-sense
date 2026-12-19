from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.database import ReadDBSessionDep
from app.core.dependencies import RequirePermission
from app.core.exceptions import NotFoundError
from app.core.responses import ok, paginated
from app.crud import routes as routes_crud
from app.routers.serializers import route_ref
from app.schemas.common import Page

router = APIRouter(prefix="/routes", tags=["catalog"])
CatalogViewer = RequirePermission("catalog:view")


@router.get("")
async def list_routes(actor: CatalogViewer, db: ReadDBSessionDep, page: Annotated[Page, Depends()]):
    routes, total = await routes_crud.list_routes(db, actor, page.page, page.page_size)
    return ok(paginated([route_ref(r) for r in routes], total, page.page, page.page_size))


@router.get("/{route_id}")
async def get_route(route_id: int, actor: CatalogViewer, db: ReadDBSessionDep):
    route = await routes_crud.get_route(db, actor, route_id)
    if route is None:  # outside scope looks the same as missing (no id probing)
        raise NotFoundError("Route not found")
    return ok(route_ref(route))
