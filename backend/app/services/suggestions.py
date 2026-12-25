from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentUser
from app.crud import orders as orders_crud
from app.models import DeliveryLocation
from app.services import catalog
from app.services import ordering_rules as rules


async def compute(
    db: AsyncSession, location: DeliveryLocation, delivery_date: date, menu: dict[int, rules.MenuEntry]
) -> list[rules.Suggestion]:
    history_orders = await orders_crud.history_for_suggestions(db, location.id, delivery_date)
    history: dict[int, list[int]] = {}
    for i, order in enumerate(history_orders):
        for line in order.lines:
            history.setdefault(line.product_id, [0] * len(history_orders))[i] = line.quantity
    return rules.suggest(menu.values(), history, len(history_orders))


async def for_location(
    db: AsyncSession, actor: CurrentUser, location_id: int, delivery_date: date
) -> tuple[list[rules.Suggestion], dict[int, rules.MenuEntry], list[date]]:
    location = await catalog.require_location(db, actor, location_id)
    menu = await catalog.menu_map(db, location, delivery_date)
    history_orders = await orders_crud.history_for_suggestions(db, location.id, delivery_date)
    return await compute(db, location, delivery_date, menu), menu, [o.delivery_date for o in history_orders]
