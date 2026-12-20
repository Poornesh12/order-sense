from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.database import ReadDBSessionDep
from app.core.dependencies import RequirePermission
from app.core.responses import ok, paginated
from app.crud import catalog as catalog_crud
from app.routers.serializers_orders import location_out, menu_item_out
from app.schemas.common import Page
from app.services import catalog, suggestions

router = APIRouter(prefix="/delivery-locations", tags=["catalog"])
CatalogViewer = RequirePermission("catalog:view")
OrderViewer = RequirePermission("order:view")


@router.get("")
async def list_locations(
    actor: CatalogViewer,
    db: ReadDBSessionDep,
    page: Annotated[Page, Depends()],
    route_id: int | None = None,
    q: str | None = None,
    delivers_on: date | None = None,
):
    items, total = await catalog_crud.list_locations(
        db,
        actor,
        route_id=route_id,
        q=q,
        weekday=delivers_on.isoweekday() if delivers_on else None,
        page=page.page,
        page_size=page.page_size,
    )
    if delivers_on:  # also drop locations with a service exception that day
        all_blocked, blocked_ids = await catalog_crud.exceptions_on(db, delivers_on)
        if all_blocked:
            items = []
        items = [loc for loc in items if loc.id not in blocked_ids]
    return ok(paginated([location_out(loc) for loc in items], total, page.page, page.page_size))


@router.get("/{location_id}")
async def get_location(location_id: int, actor: CatalogViewer, db: ReadDBSessionDep):
    return ok(location_out(await catalog.require_location(db, actor, location_id)))


@router.get("/{location_id}/menu")
async def get_menu(
    location_id: int,
    actor: CatalogViewer,
    db: ReadDBSessionDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    category: str | None = None,
):
    location = await catalog.require_location(db, actor, location_id)
    items = await catalog_crud.menu_items(db, location.menu_id, q=q, category=category)
    categories = sorted({i.product.category for i in await catalog_crud.menu_items(db, location.menu_id)})
    return ok(
        {
            "location": {"id": location.id, "code": location.code, "name": location.name},
            "categories": categories,
            "search_mode": "keyword",
            "items": [menu_item_out(i) for i in items],
        }
    )


@router.get("/{location_id}/delivery-dates")
async def get_delivery_dates(location_id: int, actor: CatalogViewer, db: ReadDBSessionDep):
    infos = await catalog.delivery_dates(db, actor, location_id)
    return ok(
        [
            {
                "delivery_date": i.delivery_date,
                "weekday": i.delivery_date.strftime("%A"),
                "cutoff_at": i.cutoff_at,
                "cutoff_passed": i.cutoff_passed,
                "order": {
                    "id": str(i.order.id),
                    "order_number": i.order.order_number,
                    "status": i.order.status,
                }
                if i.order
                else None,
            }
            for i in infos
        ]
    )


@router.get("/{location_id}/suggestions")
async def get_suggestions(location_id: int, delivery_date: date, actor: OrderViewer, db: ReadDBSessionDep):
    result, menu, history_dates = await suggestions.for_location(db, actor, location_id, delivery_date)
    return ok(
        {
            "delivery_date": delivery_date,
            "history_dates": history_dates,
            "items": [
                {
                    "product_id": s.product_id,
                    "sku": s.sku,
                    "name": menu[s.product_id].name,
                    "quantity": s.quantity,
                    "basis": s.basis,
                    "history": s.history,
                }
                for s in result
            ],
        }
    )
