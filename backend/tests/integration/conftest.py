from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker, create_async_engine

from alembic import command
from app.core import time as clock
from app.core.config import get_settings
from app.core.database import get_db_session, get_read_db_session
from app.core.security import hash_password
from app.main import create_app
from app.models import Account, DeliveryLocation, Menu, MenuItem, Product, Role, Route, ServiceException, User

BACKEND_DIR = Path(__file__).resolve().parents[2]
PASSWORD = "correct-horse-battery"


def alembic_config(connection=None) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    if connection is not None:
        cfg.attributes["connection"] = connection
    return cfg


async def run_alembic(engine, fn, *args) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: fn(alembic_config(sync_conn), *args))


@pytest.fixture(scope="session")
async def engine():
    engine = create_async_engine(get_settings().database_url)
    await run_alembic(engine, command.upgrade, "head")
    yield engine
    await engine.dispose()


@pytest.fixture
async def connection(engine) -> AsyncIterator[AsyncConnection]:
    """One connection per test, wrapped in a transaction that is always rolled back."""
    async with engine.connect() as conn:
        trans = await conn.begin()
        yield conn
        await trans.rollback()


@pytest.fixture
def session_factory(connection):
    # Services call session.begin(); in this mode that becomes a SAVEPOINT inside the test transaction.
    return async_sessionmaker(
        bind=connection, expire_on_commit=False, autoflush=False, join_transaction_mode="create_savepoint"
    )


@pytest.fixture
async def db(session_factory) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


@pytest.fixture
async def client(session_factory) -> AsyncIterator[AsyncClient]:
    app = create_app()

    async def _session():
        async with session_factory() as session:
            yield session

    async def _read_session():
        # All sessions share one connection here, so savepoints nest across sessions. A read session's
        # savepoint is opened before the write session's; rolling it back on close would also undo the
        # write. Reads never need a rollback, so release instead. (In production they are separate
        # connections and this doesn't arise.)
        async with session_factory() as session:
            try:
                yield session
            finally:
                if session.in_transaction():
                    await session.commit()

    app.dependency_overrides[get_db_session] = _session
    app.dependency_overrides[get_read_db_session] = _read_session
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://testserver"
    ) as c:
        yield c


@pytest.fixture
def make_route(db):
    counter = {"n": 0}

    async def _make(code: str | None = None) -> Route:
        counter["n"] += 1
        route = Route(code=code or f"T-{counter['n']:03d}", name=f"Test route {counter['n']}", is_active=True)
        db.add(route)
        await db.flush()
        return route

    return _make


@pytest.fixture
def make_user(db):
    counter = {"n": 0}

    async def _make(
        role: str = "orderer",
        routes: list[Route] | None = None,
        *,
        email: str | None = None,
        password: str = PASSWORD,
        is_active: bool = True,
    ) -> User:
        counter["n"] += 1
        role_obj = await db.scalar(select(Role).where(Role.code == role))
        user = User(
            email=email or f"user{counter['n']}@test.local",
            full_name=f"Test User{counter['n']}",
            password_hash=hash_password(password),
            role=role_obj,
            is_active=is_active,
            routes=routes or [],
        )
        db.add(user)
        await db.commit()  # releases the savepoint; outer test transaction still rolls back
        return user

    return _make


async def login(client: AsyncClient, email: str, password: str = PASSWORD) -> str:
    res = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["result"]["access_token"]


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------- spec 02: a small catalog world

# Tuesday 9 March 2027, 10:00 New York. Delivery on Wed 10 Mar has cutoff Tue 9 Mar 14:00 (open);
# delivery today (Tue 9 Mar) had cutoff Mon 8 Mar 14:00 (passed).
NOW = datetime(2027, 3, 9, 10, 0, tzinfo=ZoneInfo("America/New_York"))
OPEN_DATE = date(2027, 3, 10)
NEXT_DATE = date(2027, 3, 11)
PASSED_DATE = date(2027, 3, 9)


@pytest.fixture
def frozen_clock():
    clock.freeze(NOW)
    yield NOW
    clock.freeze(None)


@dataclass
class World:
    route: Route
    other_route: Route
    location: DeliveryLocation
    other_location: DeliveryLocation
    menu: Menu
    products: dict[str, Product]
    orderer: User
    outsider: User
    manager: User
    admin: User


@pytest.fixture
async def world(db, make_route, make_user, frozen_clock) -> World:
    route, other_route = await make_route("W-001"), await make_route("W-002")
    account = Account(code="ACC-T", name="Test Account", is_active=True)
    menu = Menu(code="M-T", name="Test Menu", is_active=True)
    db.add_all([account, menu])
    await db.flush()
    products = {}
    spec = [  # sku, category, price, min, max, par, available
        ("WRAP", "Wraps", "7.50", 2, 20, 6, True),
        ("SALAD", "Salads", "8.25", None, 10, 4, True),
        ("JUICE", "Drinks", "4.00", None, None, None, True),
        ("GONE", "Drinks", "3.00", None, None, None, False),
    ]
    for sku, cat, price, mn, mx, par, available in spec:
        p = Product(
            sku=sku,
            name=f"{sku.title()} item",
            description="",
            category=cat,
            unit="each",
            allergens=[],
            shelf_life_days=1,
            is_active=True,
        )
        db.add(p)
        await db.flush()
        db.add(
            MenuItem(
                menu_id=menu.id,
                product_id=p.id,
                unit_price=Decimal(price),
                min_qty=mn,
                max_qty=mx,
                par_qty=par,
                is_available=available,
            )
        )
        products[sku] = p
    loc = DeliveryLocation(
        code="LOC-A",
        name="Location A",
        account_id=account.id,
        route_id=route.id,
        menu_id=menu.id,
        delivery_weekdays=[1, 2, 3, 4, 5],
        cutoff_days_before=1,
        cutoff_time=time(14, 0),
        is_active=True,
    )
    other = DeliveryLocation(
        code="LOC-B",
        name="Location B",
        account_id=account.id,
        route_id=other_route.id,
        menu_id=menu.id,
        delivery_weekdays=[1, 2, 3, 4, 5],
        cutoff_days_before=1,
        cutoff_time=time(14, 0),
        is_active=True,
    )
    db.add_all([loc, other])
    await db.flush()
    db.add(ServiceException(delivery_location_id=loc.id, date=date(2027, 3, 12), reason="Closed"))
    await db.commit()
    return World(
        route=route,
        other_route=other_route,
        location=loc,
        other_location=other,
        menu=menu,
        products=products,
        orderer=await make_user("orderer", [route]),
        outsider=await make_user("orderer", [other_route]),
        manager=await make_user("manager", [route]),
        admin=await make_user("admin"),
    )
