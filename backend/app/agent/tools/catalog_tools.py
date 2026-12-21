from typing import Annotated

from pydantic import BaseModel, Field

from app.agent import search
from app.agent.tools.base import ToolContext, tool
from app.agent.tools.common import location_brief, location_by_code, location_ref, parse_date
from app.crud import catalog as catalog_crud
from app.crud import routes as routes_crud
from app.services import catalog as catalog_service
from app.services import suggestions as suggestions_service

Code = Annotated[str, Field(min_length=1, max_length=32)]


class ListLocationsArgs(BaseModel):
    route_code: str | None = Field(default=None, description="Route code such as R-101")
    text: str | None = Field(default=None, description="Part of the location name or code")
    delivers_on: str | None = Field(default=None, description="ISO date; only locations delivering that day")


@tool(
    "list_delivery_locations",
    """List the delivery locations on the user's routes, with their codes, delivery weekdays and cutoff rule.
Use this to turn a location name the user mentions into a location code. If several match, ask which one.""",
    ListLocationsArgs,
    "catalog:view",
    "read",
)
async def list_delivery_locations(ctx: ToolContext, args: ListLocationsArgs) -> dict:
    async with ctx.session() as db:
        route_id = None
        if args.route_code:
            routes, _ = await routes_crud.list_routes(db, ctx.actor, 1, 100)
            match = [r for r in routes if r.code.upper() == args.route_code.strip().upper()]
            if not match:
                return {"locations": [], "note": f"Route {args.route_code} is not one of your routes."}
            route_id = match[0].id
        weekday = parse_date(args.delivers_on, "delivers_on").isoweekday() if args.delivers_on else None
        locs, _ = await catalog_crud.list_locations(
            db, ctx.actor, route_id=route_id, q=args.text, weekday=weekday, page_size=100
        )
        if args.delivers_on:
            all_blocked, blocked = await catalog_crud.exceptions_on(
                db, parse_date(args.delivers_on, "delivers_on")
            )
            locs = [] if all_blocked else [loc for loc in locs if loc.id not in blocked]
        return {
            "locations": [location_brief(loc) for loc in locs],
            "_refs": [location_ref(loc) for loc in locs],
        }


class LocationArgs(BaseModel):
    location_code: Code


@tool(
    "get_delivery_dates",
    """Upcoming delivery dates for a location (next 14 days) with each date's cutoff time, whether the cutoff
has passed, and the existing order (number and status) if there is one.""",
    LocationArgs,
    "catalog:view",
    "read",
)
async def get_delivery_dates(ctx: ToolContext, args: LocationArgs) -> dict:
    async with ctx.session() as db:
        loc = await location_by_code(db, ctx, args.location_code)
        infos = await catalog_service.delivery_dates(db, ctx.actor, loc.id)
        return {
            "location": {"code": loc.code, "name": loc.name},
            "dates": [
                {
                    "delivery_date": i.delivery_date.isoformat(),
                    "weekday": i.delivery_date.strftime("%A"),
                    "cutoff_at": i.cutoff_at.isoformat(),
                    "cutoff_passed": i.cutoff_passed,
                    "order": {"order_number": i.order.order_number, "status": i.order.status}
                    if i.order
                    else None,
                }
                for i in infos
            ],
            "_refs": [location_ref(loc)],
        }


class MenuArgs(BaseModel):
    location_code: Code
    category: str | None = Field(default=None, description="Optional category filter, e.g. Drinks")


@tool(
    "get_location_menu",
    """The products a location may order: SKU, name, category, unit price, min/max quantity, allergens and
availability. Use the SKUs from here (or search_products) in order lines.""",
    MenuArgs,
    "catalog:view",
    "read",
)
async def get_location_menu(ctx: ToolContext, args: MenuArgs) -> dict:
    async with ctx.session() as db:
        loc = await location_by_code(db, ctx, args.location_code)
        items = await catalog_crud.menu_items(db, loc.menu_id, category=args.category)
        return {
            "location": {"code": loc.code, "name": loc.name, "menu": loc.menu.name},
            "items": [
                {
                    "sku": i.product.sku,
                    "name": i.product.name,
                    "category": i.product.category,
                    "unit_price": f"{i.unit_price:.2f}",
                    "min_qty": i.min_qty,
                    "max_qty": i.max_qty,
                    "allergens": i.product.allergens,
                    "available": i.is_available,
                }
                for i in items
            ],
            "_refs": [location_ref(loc)],
        }


class SearchArgs(BaseModel):
    query: str = Field(
        min_length=1, max_length=200, description="What the user is looking for, in their words"
    )
    location_code: str | None = Field(default=None, description="Restrict to this location's menu")


@tool(
    "search_products",
    """Find products by meaning, e.g. "vegan lunch", "something with chicken", "high-protein drinks".
Returns the best matches with SKU, category, allergens and (with a location) the menu price.
Check allergens yourself when the user mentions dietary needs.""",
    SearchArgs,
    "catalog:view",
    "read",
)
async def search_products(ctx: ToolContext, args: SearchArgs) -> dict:
    async with ctx.session() as db:
        loc = await location_by_code(db, ctx, args.location_code) if args.location_code else None
        hits, mode = await search.search_products(db, args.query, location=loc, embedder=ctx.embedder)
        return {
            "search_mode": mode,
            "location": loc.code if loc else None,
            "products": [
                {
                    "sku": h.product.sku,
                    "name": h.product.name,
                    "category": h.product.category,
                    "description": h.product.description,
                    "allergens": h.product.allergens,
                    "unit_price": f"{h.unit_price:.2f}" if h.unit_price is not None else None,
                    "score": round(h.score, 3),
                }
                for h in hits
            ],
        }


class SuggestionArgs(BaseModel):
    location_code: Code
    delivery_date: str = Field(description="ISO date, e.g. 2027-03-10")


@tool(
    "get_suggestions",
    """Suggested quantity per menu product for a location and delivery date, from the average of the last 4
same-weekday orders (or par level). Shows the basis and the history used.""",
    SuggestionArgs,
    "order:view",
    "read",
)
async def get_suggestions(ctx: ToolContext, args: SuggestionArgs) -> dict:
    async with ctx.session() as db:
        loc = await location_by_code(db, ctx, args.location_code)
        result, menu, history_dates = await suggestions_service.for_location(
            db, ctx.actor, loc.id, parse_date(args.delivery_date)
        )
        items = [
            {
                "sku": s.sku,
                "name": menu[s.product_id].name,
                "quantity": s.quantity,
                "basis": s.basis,
                "history": s.history,
            }
            for s in result
            if s.quantity > 0
        ]
        return {
            "location": loc.code,
            "delivery_date": args.delivery_date,
            "history_dates": [d.isoformat() for d in history_dates],
            "suggestions": items,
            "_refs": [location_ref(loc)],
        }
