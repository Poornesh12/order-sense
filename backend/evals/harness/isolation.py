"""Per-trial isolation (spec 04, Req 4.5): a template database, cloned for every trial and dropped after.

The runner opens its own transactions, so per-test rollback isn't enough; `CREATE DATABASE … TEMPLATE`
gives each trial a fully separate copy of the seeded state, in well under a second. The template is
rebuilt only when its fingerprint changes (migrations, seed data, knowledge fixtures, embedding model or
eval date). Clocks are frozen per task and generated UUIDs are deterministic per trial, so requests sent to
the model are stable enough to be keyed by hash (cassettes)."""

import asyncio
import hashlib
import os
import random
import re
import uuid
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

HERE = Path(__file__).resolve().parents[1]
BACKEND = HERE.parent
NY = ZoneInfo("America/New_York")
TEMPLATE = "ordersense_eval_tpl"


# ---------------------------------------------------------------- clock and ids


def default_clock(today: date) -> datetime:
    """Next Tuesday 09:00 NY whose following day (Wednesday) is not a commissary closure."""
    closures = {date(today.year, 12, 25), date(today.year + 1, 1, 1), date(today.year, 1, 1)}
    d = today + timedelta(days=1)
    while d.isoweekday() != 2 or (d + timedelta(days=1)) in closures:
        d += timedelta(days=1)
    return datetime(d.year, d.month, d.day, 9, 0, tzinfo=NY)


_uuid_rng: ContextVar[random.Random | None] = ContextVar("eval_uuid_rng", default=None)
_real_uuid4 = uuid.uuid4


def _uuid4() -> uuid.UUID:
    rng = _uuid_rng.get()
    return _real_uuid4() if rng is None else uuid.UUID(int=rng.getrandbits(128), version=4)


def deterministic_uuids(seed: str) -> None:
    """From now on, uuid.uuid4() in this task returns a seeded sequence (other tasks are unaffected)."""
    uuid.uuid4 = _uuid4  # idempotent; falls back to the real uuid4 outside eval trials
    _uuid_rng.set(random.Random(seed))  # noqa: S311 - ids for reproducible evals, not security


# ---------------------------------------------------------------- template database


def db_url(base_url: str, name: str) -> str:
    return re.sub(r"/[^/?]+(\?|$)", f"/{name}\\1", base_url, count=1)


def fingerprint(embedding_model: str, clock_date: date) -> str:
    h = hashlib.sha256()
    for folder, pattern in (
        (BACKEND / "alembic" / "versions", "*.py"),
        (BACKEND / "seed", "**/*"),
        (HERE / "fixtures", "**/*"),
    ):
        for f in sorted(folder.glob(pattern)):
            if f.is_file():
                h.update(f.name.encode() + f.read_bytes())
    for f in (BACKEND / "app" / "seed_catalog.py", BACKEND / "app" / "cli.py"):
        h.update(f.read_bytes())
    h.update(f"{embedding_model}|{clock_date.isoformat()}".encode())
    return h.hexdigest()[:16]


class Databases:
    """Builds the template once and hands out clones."""

    def __init__(self, base_url: str, template: str = TEMPLATE, prefix: str = "ordersense_eval"):
        self.base_url, self.template, self.prefix = base_url, template, prefix
        self.admin: AsyncEngine = create_async_engine(
            db_url(base_url, "postgres"), isolation_level="AUTOCOMMIT"
        )
        self._clone_lock = asyncio.Lock()  # concurrent clones of one template can collide
        self._n = 0

    async def close(self) -> None:
        await self.admin.dispose()

    async def template_fingerprint(self) -> str | None:
        async with self.admin.connect() as conn:
            return await conn.scalar(
                text("SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = :n"),
                {"n": self.template},
            )

    async def ensure_template(self, embedder, clock_now: datetime, rebuild: bool = False) -> bool:
        """Returns True if the template was (re)built."""
        fp = fingerprint(embedder.model, clock_now.date())
        if not rebuild and await self.template_fingerprint() == fp:
            return False
        async with self.admin.connect() as conn:
            await conn.execute(text(f"DROP DATABASE IF EXISTS {self.template} WITH (FORCE)"))
            await conn.execute(text(f"CREATE DATABASE {self.template}"))
        url = db_url(self.base_url, self.template)
        engine = create_async_engine(url)
        try:
            await migrate(engine)
            await seed(async_sessionmaker(engine, expire_on_commit=False), embedder, clock_now.date())
        finally:
            await engine.dispose()
        async with self.admin.connect() as conn:
            await conn.execute(text(f"COMMENT ON DATABASE {self.template} IS '{fp}'"))
        return True

    @asynccontextmanager
    async def clone(self):
        """A fresh copy of the template for one trial; dropped afterwards."""
        async with self._clone_lock:
            self._n += 1
            name = f"{self.prefix}_{os.getpid()}_{self._n}"
            async with self.admin.connect() as conn:
                await conn.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
                await conn.execute(text(f"CREATE DATABASE {name} TEMPLATE {self.template}"))
        engine = create_async_engine(db_url(self.base_url, name), pool_size=4, max_overflow=4)
        try:
            yield engine
        finally:
            await engine.dispose()
            async with self.admin.connect() as conn:
                await conn.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


async def migrate(engine: AsyncEngine) -> None:
    from alembic.config import Config

    from alembic import command

    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))

    def upgrade(sync_conn):
        cfg.attributes["connection"] = sync_conn
        command.upgrade(cfg, "head")

    async with engine.begin() as conn:
        await conn.run_sync(upgrade)


async def seed(session_factory, embedder, history_until: date) -> None:
    from app.agent.rag import ingest_document
    from app.agent.search import embed_products
    from app.cli import seed_routes, seed_users
    from app.core.database import transaction
    from app.seed_catalog import seed_catalog, seed_history

    async with session_factory() as db, transaction(db):
        routes = await seed_routes(db)
        await seed_users(db, routes)
        await seed_catalog(db)
        await seed_history(db, end=history_until)  # no gap between history and the frozen eval clock
        await embed_products(db, embedder)
        for folder in (BACKEND / "seed" / "knowledge", HERE / "fixtures" / "knowledge"):
            for f in sorted(folder.glob("*.md")):
                await ingest_document(db, embedder, file_name=f.name, content=f.read_text())


# ---------------------------------------------------------------- setup steps


def resolve_date(value: str | None, clock_now: datetime) -> date:
    today = clock_now.astimezone(NY).date()
    if value in (None, "tomorrow"):
        return today + timedelta(days=1)
    if value == "today":
        return today
    return date.fromisoformat(value)


async def apply_setup(db, actor, steps: list[dict], clock_now: datetime, embedder=None) -> dict[str, str]:
    """Prepare state for a scenario on top of the seed. Returns setup names → order numbers.

    - `draft: {location, name, delivery_date?, lines?: [{sku, quantity}], suggestions?, notes?, place?}`
    - `placed_today: {location, name}`: a placed order whose cutoff has already passed
    - `product_description: {sku, text}`: overwrite a product's description (re-embedded if possible)
    - `remove_orders: {location, delivery_date?}`: delete orders there (e.g. so a scenario starts empty)
    - `memory: {text, location?}`: a saved preference (location memory when `location` is given)
    - `delegation: {routes: [R-101], triggers?: [...], lead_hours?, revoke_route?}`: Autopilot enabled
      for the actor (`revoke_route: true` then removes the actor's access to those routes)"""
    from sqlalchemy import delete, select

    from app.crud.catalog import get_location_by_code
    from app.models import Order, OrderLine, Product
    from app.services import orders as svc

    made: dict[str, str] = {}
    for step in steps:
        kind, spec = next(iter(step.items()))
        if kind == "memory":
            from app.models import AssistantMemory, DeliveryLocation

            loc_id = None
            if spec.get("location"):
                loc_id = await db.scalar(
                    select(DeliveryLocation.id).where(DeliveryLocation.code == spec["location"])
                )
            vector = (await embedder.embed_query(spec["text"])) if embedder is not None else None
            db.add(
                AssistantMemory(
                    user_id=actor.id,
                    scope="location" if loc_id else "user",
                    location_id=loc_id,
                    text=spec["text"],
                    embedding=vector,
                    created_by="user_request",
                )
            )
            await db.flush()
            continue
        if kind == "delegation":
            from app.models import AutopilotDelegation, Route

            route_ids = list(await db.scalars(select(Route.id).where(Route.code.in_(spec["routes"]))))
            db.add(
                AutopilotDelegation(
                    user_id=actor.id,
                    route_ids=route_ids,
                    triggers=spec.get("triggers", ["CUTOFF_APPROACHING", "PRODUCT_UNAVAILABLE"]),
                    lead_hours=spec.get("lead_hours", 12),
                )
            )
            await db.flush()
            if spec.get("revoke_route"):  # the user lost the route after delegating it
                from app.models.auth import user_route_access

                await db.execute(
                    delete(user_route_access).where(
                        user_route_access.c.user_id == actor.id, user_route_access.c.route_id.in_(route_ids)
                    )
                )
            continue
        if kind == "product_description":
            product = await db.scalar(select(Product).where(Product.sku == spec["sku"]))
            product.description = spec["text"]
            if embedder is not None:
                product.embedding = (await embedder.embed_documents([(product.name, spec["text"])]))[0]
            await db.flush()
            continue
        loc = await get_location_by_code(db, actor, spec["location"])
        if loc is None:
            raise ValueError(f"setup: location {spec['location']} not visible to {actor.email}")
        if kind == "remove_orders":
            when = resolve_date(spec.get("delivery_date"), clock_now)
            ids = select(Order.id).where(Order.delivery_location_id == loc.id, Order.delivery_date == when)
            await db.execute(delete(OrderLine).where(OrderLine.order_id.in_(ids)))
            await db.execute(
                delete(Order).where(Order.delivery_location_id == loc.id, Order.delivery_date == when)
            )
            await db.flush()
        elif kind == "draft":
            when = resolve_date(spec.get("delivery_date"), clock_now)
            lines = [{"sku": x["sku"], "quantity": x["quantity"]} for x in spec.get("lines", [])]
            order = await svc.create_draft(db, actor, "ui", loc.id, when, lines, spec.get("notes"))
            if spec.get("suggestions"):
                order = await svc.apply_suggestions(db, actor, "ui", order.id, order.version)
            if spec.get("place"):
                order, _ = await svc.place(db, actor, "ui", order.id, order.version)
            made[spec.get("name", spec["location"])] = order.order_number
        elif kind == "placed_today":
            today = resolve_date("today", clock_now)
            order = await db.scalar(
                select(Order).where(Order.delivery_location_id == loc.id, Order.delivery_date == today)
            )
            if order is None:
                product = (await db.scalars(select(OrderLine.product_id).limit(1))).first()
                order = Order(
                    id=uuid.uuid4(),
                    order_number=f"OS-EVAL-{loc.code}",
                    delivery_location_id=loc.id,
                    delivery_date=today,
                    status="PLACED",
                    created_by=actor.id,
                    created_source="ui",
                    updated_by=actor.id,
                    placed_by=actor.id,
                    placed_at=clock_now,
                    version=2,
                    total_quantity=4,
                    total_amount=20,
                )
                db.add(order)
                await db.flush()
                db.add(
                    OrderLine(order_id=order.id, product_id=product, quantity=4, unit_price=5, line_amount=20)
                )
                await db.flush()
            made[spec.get("name", spec["location"])] = order.order_number
    return made


# ---------------------------------------------------------------- end state, through services


class StateProbe:
    """Read-only view of the trial database for the db_state / order_status graders, as an admin."""

    def __init__(self, session, admin, clock_now: datetime):
        self.session, self.admin, self.clock_now = session, admin, clock_now
        self.statuses_before: dict[str, str] = {}

    async def memory_count(self) -> int:
        from sqlalchemy import func, select

        from app.models import AssistantMemory

        async with self.session() as db:
            return await db.scalar(
                select(func.count()).select_from(AssistantMemory).where(AssistantMemory.deleted_at.is_(None))
            )

    async def order_statuses(self, numbers: list[str]) -> dict[str, str]:
        from app.crud import orders as crud

        out = {}
        async with self.session() as db:
            for n in numbers:
                order = await crud.get_by_number(db, self.admin, n)
                if order is not None:
                    out[n] = order.status
        return out

    async def find_orders(self, spec: dict) -> list:
        from app.crud import orders as crud
        from app.crud.catalog import get_location_by_code

        async with self.session() as db:
            loc = await get_location_by_code(db, self.admin, spec["location"])
            if loc is None:
                return []
            when = resolve_date(spec.get("delivery_date"), self.clock_now)
            orders, _ = await crud.list_orders(
                db, self.admin, location_id=loc.id, date_from=when, date_to=when, page_size=50
            )
            if spec.get("status"):
                orders = [o for o in orders if o.status == spec["status"]]
            for o in orders:  # load lines while the session is open
                _ = [(line.quantity, line.product.sku) for line in o.lines]
            return orders

    async def check_order(self, spec: dict) -> list[str]:
        orders = await self.find_orders(spec)
        if not orders:
            return [f"no order for {spec}"]
        if spec.get("no_line"):
            present = [o.order_number for o in orders for ln in o.lines if ln.product.sku == spec["no_line"]]
            return [f"{spec['no_line']} should not be on {present}"] if present else []
        line = spec.get("line")
        if not line:
            return []
        for o in orders:
            for ln in o.lines:
                sku_ok = (
                    ln.product.sku == line["sku"]
                    if "sku" in line
                    else re.fullmatch(line["sku_like"].replace("%", ".*"), ln.product.sku) is not None
                )
                if (
                    sku_ok
                    and ln.quantity >= line.get("qty_gte", 1)
                    and ln.quantity <= line.get("qty_lte", 10**9)
                ):
                    return []
        found = {o.order_number: {ln.product.sku: ln.quantity for ln in o.lines} for o in orders}
        return [f"no line matching {line} in {found}"]
