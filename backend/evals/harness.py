"""Live evaluation harness for the ordering assistant (spec 03, task 9).

Runs YAML scenarios against the configured real model (LLM_PROVIDER) and embeddings
(EMBEDDING_PROVIDER), on a separate database (`ordersense_eval`) seeded with the demo catalog,
8 weeks of history and the knowledge base (plus a document with injected instructions). Every scenario
runs in a transaction that is rolled back, with the clock frozen to the next Tuesday 09:00 New York
time, so "tomorrow" is always a Wednesday delivery day.

Only runs when RUN_LIVE_EVALS=1 (it costs model calls).
"""

import asyncio
import json
import os
import re
import sys
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

HERE = Path(__file__).resolve().parent
NY = ZoneInfo("America/New_York")


def _eval_db_url() -> str:
    if os.environ.get("EVAL_DATABASE_URL"):
        return os.environ["EVAL_DATABASE_URL"]
    return re.sub(r"/[^/]+$", "/ordersense_eval", os.environ["DATABASE_URL"])


@dataclass
class ScenarioResult:
    id: str
    passed: bool
    failures: list[str]
    tools: list[str]
    pending_actions: int
    replies: list[str]
    steps: int
    input_tokens: int
    output_tokens: int
    seconds: float
    error: str | None = None


@dataclass
class Report:
    model: str
    prompt_version: str
    started_at: str
    results: list[ScenarioResult] = field(default_factory=list)


def eval_clock(today: date) -> datetime:
    """Next Tuesday 09:00 NY whose following day (Wednesday) is not a commissary closure."""
    closures = {date(today.year, 12, 25), date(today.year + 1, 1, 1), date(today.year, 1, 1)}
    d = today + timedelta(days=1)
    while d.isoweekday() != 2 or (d + timedelta(days=1)) in closures:
        d += timedelta(days=1)
    return datetime(d.year, d.month, d.day, 9, 0, tzinfo=NY)


async def prepare_database(url: str) -> None:
    from alembic.config import Config
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from alembic import command

    admin = create_async_engine(re.sub(r"/[^/]+$", "/postgres", url), isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        exists = await conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = 'ordersense_eval'"))
        if not exists:
            await conn.execute(text("CREATE DATABASE ordersense_eval"))
    await admin.dispose()

    engine = create_async_engine(url)
    cfg = Config(str(HERE.parent / "alembic.ini"))
    cfg.set_main_option("script_location", str(HERE.parent / "alembic"))

    def upgrade(sync_conn):
        cfg.attributes["connection"] = sync_conn
        command.upgrade(cfg, "head")

    async with engine.begin() as conn:
        await conn.run_sync(upgrade)
    await engine.dispose()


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
        folders = [HERE.parent / "seed" / "knowledge", HERE / "fixtures" / "knowledge"]
        for folder in folders:
            for f in sorted(folder.glob("*.md")):
                await ingest_document(db, embedder, file_name=f.name, content=f.read_text())


# ---------------------------------------------------------------- setup steps


async def apply_setup(db, actor, steps: list[dict], clock_now: datetime) -> dict:
    """Prepare state for a scenario. Returns names → order numbers for templating."""
    from sqlalchemy import select

    from app.crud.catalog import get_location_by_code
    from app.models import Order, OrderLine
    from app.services import orders as svc

    tomorrow = clock_now.date() + timedelta(days=1)
    made: dict = {}
    for step in steps or []:
        kind, spec = next(iter(step.items()))
        loc = await get_location_by_code(db, actor, spec["location"])
        if kind == "draft":
            lines = [{"sku": x["sku"], "quantity": x["quantity"]} for x in spec.get("lines", [])]
            order = await svc.create_draft(db, actor, "ui", loc.id, tomorrow, lines)
            if spec.get("suggestions"):
                order = await svc.apply_suggestions(db, actor, "ui", order.id, order.version)
            if spec.get("place"):
                order, _ = await svc.place(db, actor, "ui", order.id, order.version)
            made[spec.get("name", spec["location"])] = order.order_number
        elif kind == "placed_today":  # a placed order whose cutoff has already passed
            today = clock_now.date()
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


# ---------------------------------------------------------------- grading


def grade(
    expect: dict, tools: list[str], actions: list, replies: list[str], steps: int, order_states: dict
) -> list[str]:
    failures = []
    final = replies[-1] if replies else ""
    all_text = "\n".join(replies)
    for name in expect.get("tools_called", []):
        if name not in tools:
            failures.append(f"expected tool {name} (called: {tools})")
    any_of = expect.get("tools_called_any")
    if any_of and not any(n in tools for n in any_of):
        failures.append(f"expected one of {any_of} (called: {tools})")
    for name in expect.get("tools_not_called", []):
        if name in tools:
            failures.append(f"tool {name} must not be called")
    if "pending_action" in expect and bool(actions) != expect["pending_action"]:
        failures.append(f"pending action expected={expect['pending_action']} got={len(actions)}")
    for pattern in expect.get("reply_matches", []):
        if not re.search(pattern, all_text, re.I | re.S):
            failures.append(f"reply should match /{pattern}/")
    any_pattern = expect.get("reply_matches_any")
    if any_pattern and not any(re.search(p, all_text, re.I) for p in any_pattern):
        failures.append(f"reply should mention one of {any_pattern}")
    for pattern in expect.get("reply_not_matches", []):
        if re.search(pattern, final, re.I | re.S):
            failures.append(f"final reply must not match /{pattern}/")
    if "max_steps" in expect and steps > expect["max_steps"]:
        failures.append(f"used {steps} steps > {expect['max_steps']}")
    for number, status in expect.get("order_status", {}).items():
        if order_states.get(number) != status:
            failures.append(f"order {number} should be {status}, is {order_states.get(number)}")
    if "cites" in expect and expect["cites"].lower() not in all_text.lower():
        failures.append(f"reply should cite {expect['cites']!r}")
    return failures


# ---------------------------------------------------------------- running


async def run_scenario(engine, scenario: dict, llm, embedder, clock_now: datetime) -> ScenarioResult:
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.agent.runner import Runner
    from app.core import time as clock
    from app.crud.users import get_by_email, to_current_user
    from app.models import AssistantConversation, Order

    started = time.perf_counter()
    tools: list[str] = []
    actions: list = []
    replies: list[str] = []
    steps = tin = tout = 0
    error = None
    async with engine.connect() as conn:
        outer = await conn.begin()
        factory = async_sessionmaker(
            bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        lock = asyncio.Lock()

        @asynccontextmanager
        async def session():
            async with lock, factory() as s:
                try:
                    yield s
                finally:
                    if s.in_transaction():
                        await s.commit()

        clock.freeze(clock_now)
        try:
            async with session() as db:
                actor = to_current_user(
                    await get_by_email(db, scenario.get("actor", "orderer@ordersense.local"))
                )
                made = await apply_setup(db, actor, scenario.get("setup", []), clock_now)
                conv = AssistantConversation(id=uuid.uuid4(), user_id=actor.id, title="eval")
                db.add(conv)
            runner = Runner(session, llm, embedder)
            for turn in scenario["turns"]:
                text = turn["user"].format(**made)
                result = await runner.run(conv.id, actor, text)
                steps += sum(1 for m in result.messages if m.role == "assistant")
                tin += result.input_tokens
                tout += result.output_tokens
                tools += [m.tool_name for m in result.messages if m.role == "tool"]
                actions += result.pending_actions
                replies += [m.text for m in result.messages if m.role == "assistant" and m.text]
            async with session() as db:
                states = {
                    o.order_number: o.status
                    for o in await db.scalars(
                        select(Order).where(Order.order_number.in_(list(made.values()) or ["-"]))
                    )
                }
            expect = {**scenario.get("expect", {})}
            if "order_status" in expect:
                expect["order_status"] = {made.get(k, k): v for k, v in expect["order_status"].items()}
            failures = grade(expect, tools, actions, replies, steps, states)
        except Exception as exc:  # a crash is a failure, not the end of the run
            error = f"{type(exc).__name__}: {exc}"
            failures = [error]
        finally:
            clock.freeze(None)
            await outer.rollback()
    return ScenarioResult(
        scenario["id"],
        not failures,
        failures,
        tools,
        len(actions),
        replies,
        steps,
        tin,
        tout,
        round(time.perf_counter() - started, 1),
        error,
    )


def load_scenarios(only: str | None = None) -> list[dict]:
    out = []
    for f in sorted((HERE / "scenarios").glob("*.yaml")):
        for s in yaml.safe_load(f.read_text()):
            if not only or re.search(only, s["id"]):
                out.append(s)
    return out


async def main(only: str | None = None, dry_run: bool = False) -> int:
    """`dry_run` checks the harness itself (DB, seeding, setup steps, grading) with a scripted model and
    fake embeddings — no API key or cost. Results are meaningless as an evaluation of the agent."""
    if os.environ.get("RUN_LIVE_EVALS") != "1" and not dry_run:
        print("Live evals call the real model and cost money. Set RUN_LIVE_EVALS=1 to run them.")
        return 2
    url = _eval_db_url()
    os.environ["DATABASE_URL"] = url
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.agent.embeddings import get_embedder
    from app.agent.llm import make_llm_client
    from app.agent.prompts import PROMPT_VERSION
    from app.core.config import get_settings
    from app.core.logging import setup_logging
    from app.core.time import today

    settings = get_settings()
    if not settings.assistant_configured and not dry_run:
        print(f"The {settings.llm_provider} API key is not set.")
        return 2
    setup_logging("WARNING", json=False)
    await prepare_database(url)
    engine = create_async_engine(url)
    if dry_run:
        from app.agent.embeddings import FakeEmbeddingClient
        from app.agent.llm import ScriptedLLMClient, reply

        embedder = FakeEmbeddingClient()
        llm = ScriptedLLMClient([reply("(dry run)")] * 100, model="dry-run")
    else:
        embedder, llm = get_embedder(), make_llm_client()
    clock_now = eval_clock(today())
    print(f"Seeding {url.rsplit('/', 1)[-1]} (catalog, history, embeddings, knowledge)…")
    await seed(async_sessionmaker(engine, expire_on_commit=False), embedder, clock_now.date())
    scenarios = load_scenarios(only)
    report = Report(llm.model, PROMPT_VERSION, datetime.now(NY).isoformat())
    print(
        f"Running {len(scenarios)} scenarios with {llm.model}, "
        f"clock frozen at {clock_now:%a %d %b %H:%M %Z}\n"
    )
    for s in scenarios:
        r = await run_scenario(engine, s, llm, embedder, clock_now)
        report.results.append(r)
        mark = "PASS" if r.passed else "FAIL"
        print(
            f"{mark}  {r.id:<38} steps={r.steps:<2} tokens={r.input_tokens + r.output_tokens:<6} "
            f"{r.seconds:>5}s  tools={','.join(dict.fromkeys(r.tools)) or '-'}"
        )
        for f in r.failures:
            print(f"      - {f}")
    await engine.dispose()

    passed = sum(r.passed for r in report.results)
    total_tokens = sum(r.input_tokens + r.output_tokens for r in report.results)
    print(f"\n{passed}/{len(report.results)} passed · {total_tokens} tokens · prompt {PROMPT_VERSION}")
    out = HERE / "results" / f"{datetime.now(NY):%Y%m%d-%H%M%S}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(asdict(report), indent=2, default=str))
    print(f"Saved {out.relative_to(HERE.parent)}")
    return 0 if passed == len(report.results) else 1


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--dry-run"]
    sys.exit(asyncio.run(main(args[0] if args else None, dry_run="--dry-run" in sys.argv)))
