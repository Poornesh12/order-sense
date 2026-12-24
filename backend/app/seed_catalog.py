"""Demo catalog and order-history seed (spec 02). Idempotent: upserts by natural keys."""

import json
import random
import uuid
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import business_tz, today
from app.models import (
    Account,
    DeliveryLocation,
    Menu,
    MenuItem,
    Order,
    OrderLine,
    Product,
    Route,
    ServiceException,
    User,
)
from app.services import ordering_rules as rules

CATALOG_DIR = Path(__file__).resolve().parent.parent / "seed" / "catalog"

# (min, max, par) per category
CATEGORY_LIMITS = {
    "Sandwiches & Wraps": (2, 40, 6),
    "Salads & Bowls": (2, 30, 5),
    "Breakfast & Bakery": (2, 36, 6),
    "Snacks & Sides": (4, 60, 8),
    "Drinks": (6, 96, 12),
}
LOCATION_SIZE = {"CORP": 1.6, "STD": 1.0, "FIT": 1.2}
WEEKDAY_FACTOR = {1: 1.15, 2: 1.0, 3: 1.05, 4: 1.0, 5: 0.85, 6: 0.7, 7: 0.6}
HISTORY_WEEKS = 8


def _load(name: str) -> list[dict]:
    return json.loads((CATALOG_DIR / name).read_text())


async def _upsert(db: AsyncSession, model, key: str, rows: list[dict]) -> dict:
    existing = {getattr(o, key): o for o in await db.scalars(select(model))}
    for row in rows:
        obj = existing.get(row[key])
        if obj is None:
            obj = model(**row)
            db.add(obj)
            existing[row[key]] = obj
        else:
            for k, v in row.items():
                setattr(obj, k, v)
    await db.flush()
    return existing


async def seed_catalog(db: AsyncSession) -> None:
    accounts = await _upsert(db, Account, "code", [{**a, "is_active": True} for a in _load("accounts.json")])
    products = await _upsert(
        db,
        Product,
        "sku",
        [
            {
                "sku": p["sku"],
                "name": p["name"],
                "description": p["description"],
                "category": p["category"],
                "unit": p.get("unit", "each"),
                "allergens": p["allergens"],
                "shelf_life_days": 2,
                "is_active": True,
            }
            for p in _load("products.json")
        ],
    )
    prices = {p["sku"]: Decimal(p["price"]) for p in _load("products.json")}
    menus_cfg = _load("menus.json")
    menus = await _upsert(
        db, Menu, "code", [{"code": m["code"], "name": m["name"], "is_active": True} for m in menus_cfg]
    )
    for cfg in menus_cfg:
        menu = menus[cfg["code"]]
        current = {
            i.product_id: i for i in await db.scalars(select(MenuItem).where(MenuItem.menu_id == menu.id))
        }
        for sku, product in products.items():
            if sku in cfg["exclude_skus"]:
                continue
            lo, hi, par = CATEGORY_LIMITS[product.category]
            price = (prices[sku] * Decimal(cfg["price_factor"])).quantize(Decimal("0.01"), ROUND_HALF_UP)
            values = {
                "unit_price": price,
                "min_qty": lo,
                "max_qty": hi,
                "par_qty": par,
                "is_available": sku not in cfg["unavailable_skus"],
            }
            item = current.get(product.id)
            if item is None:
                db.add(MenuItem(menu_id=menu.id, product_id=product.id, **values))
            else:
                for k, v in values.items():
                    setattr(item, k, v)
    await db.flush()

    routes = {r.code: r for r in await db.scalars(select(Route))}
    await _upsert(
        db,
        DeliveryLocation,
        "code",
        [
            {
                "code": loc["code"],
                "name": loc["name"],
                "account_id": accounts[loc["account"]].id,
                "route_id": routes[loc["route"]].id,
                "menu_id": menus[loc["menu"]].id,
                "address": loc["address"],
                "delivery_notes": loc["delivery_notes"],
                "delivery_weekdays": loc["weekdays"],
                "cutoff_days_before": loc["cutoff_days_before"],
                "cutoff_time": time.fromisoformat(loc["cutoff_time"]),
                "is_active": True,
            }
            for loc in _load("locations.json")
        ],
    )
    locations = {loc.code: loc for loc in await db.scalars(select(DeliveryLocation))}
    existing_exc = {(e.delivery_location_id, e.date) for e in await db.scalars(select(ServiceException))}
    for exc in _load("service_exceptions.json"):
        loc_id = locations[exc["location"]].id if exc["location"] else None
        d = date.fromisoformat(exc["date"])
        if (loc_id, d) not in existing_exc:
            db.add(ServiceException(delivery_location_id=loc_id, date=d, reason=exc["reason"]))
    await db.flush()


def _history_lines(location: DeliveryLocation, menu: list[rules.MenuEntry], d: date, menu_code: str) -> list:
    lines = []
    for entry in menu:
        if not entry.is_available:
            continue
        rng = random.Random(f"{location.code}:{entry.sku}")  # stable per location/product
        if rng.random() > 0.7:  # each location carries ~70% of its menu
            continue
        base = (entry.par_qty or 4) * LOCATION_SIZE[menu_code] * rng.uniform(0.6, 1.6)
        day_rng = random.Random(f"{location.code}:{entry.sku}:{d.isoformat()}")
        qty = round(base * WEEKDAY_FACTOR[d.isoweekday()] * day_rng.uniform(0.8, 1.2))
        qty = rules.clamp(qty, entry)
        if qty > 0:
            lines.append(rules.ValidatedLine(entry.product_id, entry.sku, qty, entry.unit_price))
    return lines


async def seed_history(db: AsyncSession, end: date | None = None) -> int:
    """PLACED orders for the 8 weeks before `end` (default today) on every delivery day.

    Skips dates that already have an order."""
    creator = await db.scalar(
        select(User).join(User.role).where(func.lower(User.email) == "admin@ordersense.local")
    )
    if creator is None:
        return 0
    tz, end = business_tz(), end or today()
    start = end - timedelta(weeks=HISTORY_WEEKS)
    existing = {
        (o.delivery_location_id, o.delivery_date)
        for o in await db.scalars(select(Order).where(Order.delivery_date.between(start, end)))
    }
    exceptions = {(e.delivery_location_id, e.date) for e in await db.scalars(select(ServiceException))}
    created = 0
    for location in await db.scalars(select(DeliveryLocation).order_by(DeliveryLocation.code)):
        items = await db.scalars(select(MenuItem).where(MenuItem.menu_id == location.menu_id))
        menu = [
            rules.MenuEntry(
                i.product_id,
                i.product.sku,
                i.product.name,
                i.unit_price,
                i.min_qty,
                i.max_qty,
                i.par_qty,
                i.is_available,
            )
            for i in items.unique()
        ]
        menu_code = location.menu.code
        d = start
        while d < end:
            blocked = (None, d) in exceptions or (location.id, d) in exceptions
            if (
                d.isoweekday() in location.delivery_weekdays
                and not blocked
                and (location.id, d) not in existing
            ):
                lines = _history_lines(location, menu, d, menu_code)
                qty, amount = rules.totals(lines)
                number = await db.scalar(select(func.nextval("order_number_seq")))
                placed_at = datetime.combine(d - timedelta(days=1), time(10, 30), tzinfo=tz)
                order_id = uuid.uuid4()
                await db.execute(
                    insert(Order).values(
                        id=order_id,
                        order_number=f"OS-{d.year}-{number:06d}",
                        delivery_location_id=location.id,
                        delivery_date=d,
                        status="PLACED",
                        total_quantity=qty,
                        total_amount=amount,
                        version=2,
                        created_by=creator.id,
                        created_source="system",
                        updated_by=creator.id,
                        placed_by=creator.id,
                        placed_at=placed_at,
                        placed_source="system",
                        published_at=placed_at,
                        created_at=placed_at,
                        updated_at=placed_at,
                    )
                )
                if lines:
                    await db.execute(
                        insert(OrderLine),
                        [
                            {
                                "order_id": order_id,
                                "product_id": v.product_id,
                                "quantity": v.quantity,
                                "unit_price": v.unit_price,
                                "line_amount": v.line_amount,
                            }
                            for v in lines
                        ],
                    )
                created += 1
            d += timedelta(days=1)
    return created
