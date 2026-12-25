"""OrderSense command line: python -m app.cli <command>."""

import argparse
import asyncio
import getpass
import json
import sys
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import close_db, transaction, writer
from app.core.logging import setup_logging
from app.core.security import hash_password
from app.crud import users as users_crud
from app.models import Route, User

SEED_DIR = Path(__file__).resolve().parent.parent / "seed"


def _load(name: str) -> list[dict]:
    return json.loads((SEED_DIR / name).read_text())


async def seed_routes(db) -> dict[str, Route]:
    existing = {r.code: r for r in await db.scalars(select(Route))}
    for row in _load("routes.json"):
        route = existing.get(row["code"])
        if route is None:
            route = Route(code=row["code"], name=row["name"], is_active=True)
            db.add(route)
            existing[row["code"]] = route
        else:
            route.name = row["name"]
    await db.flush()
    return existing


async def seed_users(db, routes: dict[str, Route]) -> None:
    for row in _load("users.json"):
        role = await users_crud.get_role(db, row["role"])
        assert role is not None, row["role"]
        user = await users_crud.get_by_email(db, row["email"])
        if user is None:
            # Password is only set on first creation, so re-running seed never resets a changed password.
            user = User(email=row["email"], password_hash=hash_password(row["password"]), is_active=True)
            db.add(user)
        user.full_name = row["full_name"]
        user.role = role
        user.routes = [routes[c] for c in row["routes"]]
    await db.flush()


async def seed() -> None:
    if get_settings().app_env == "prod":
        sys.exit("Refusing to seed: APP_ENV is prod")
    from app.seed_catalog import seed_catalog, seed_history

    async with writer().session() as db, transaction(db):
        routes = await seed_routes(db)
        await seed_users(db, routes)
        await seed_catalog(db)
        history = await seed_history(db)
    print(f"seed: ok (history orders created: {history})")
    from app.agent.providers import resolve_embeddings

    if resolve_embeddings().configured:
        # Optional AI extras: a failure here must never stop the app from starting.
        for step in (lambda: embed_products_cmd(False), lambda: ingest_knowledge_cmd(None, False)):
            try:
                await step()
            except Exception as exc:
                print(f"seed: skipped an AI step ({type(exc).__name__}: {exc}); run it later by hand")


async def create_admin(email: str, name: str) -> None:
    password = getpass.getpass("Password (min 10 chars): ")
    if len(password) < 10 or password != getpass.getpass("Repeat password: "):
        sys.exit("Passwords must match and be at least 10 characters")
    async with writer().session() as db, transaction(db):
        if await users_crud.get_by_email(db, email):
            sys.exit(f"User {email} already exists")
        role = await users_crud.get_role(db, "admin")
        db.add(
            User(
                email=email, full_name=name, password_hash=hash_password(password), role=role, is_active=True
            )
        )
    print(f"created admin {email}")


def export_event_schemas() -> None:
    from app.events.contracts import json_schemas

    target = SEED_DIR.parent / "docs" / "events"
    target.mkdir(parents=True, exist_ok=True)
    for name, schema in json_schemas().items():
        (target / name).parent.mkdir(parents=True, exist_ok=True)
        (target / name).write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n")
        print(f"wrote {target / name}")


async def embed_products_cmd(all_: bool) -> None:
    from app.agent.providers import get_embedder
    from app.agent.search import embed_products

    embedder = get_embedder()
    if embedder is None:
        sys.exit("Embeddings are not available with the current EMBEDDING_PROVIDER (missing API key?)")
    async with writer().session() as db, transaction(db):
        print(f"embedded {await embed_products(db, embedder, all_=all_)} products with {embedder.model}")


async def ingest_knowledge_cmd(path: str | None, reindex: bool) -> None:
    from app.agent.providers import get_embedder
    from app.agent.rag import ingest_document

    embedder = get_embedder()
    if embedder is None:
        sys.exit("Embeddings are not available with the current EMBEDDING_PROVIDER (missing API key?)")
    folder = Path(path) if path else SEED_DIR / "knowledge"
    async with writer().session() as db, transaction(db):
        for f in sorted(folder.glob("*.md")) + sorted(folder.glob("*.txt")):
            doc, embedded = await ingest_document(
                db, embedder, file_name=f.name, content=f.read_text(), force=reindex
            )
            print(f"{'embedded' if embedded else 'unchanged'}: {f.name} ({doc.chunk_count} chunks)")


async def replay_turn_cmd(
    turn_id: str, model: str | None, prompt_version: str | None, live_tools: bool
) -> int:
    import uuid

    from app.agent.prompts import PROMPT_VERSION
    from app.agent.providers import create_llm, get_embedder, resolve_llm
    from app.agent.replay import format_replay, replay_turn

    if prompt_version and prompt_version != PROMPT_VERSION:
        sys.exit(
            f"This checkout has prompt {PROMPT_VERSION}, not {prompt_version}. Check out the commit "
            "with that PROMPT_VERSION to replay against it."
        )
    settings = get_settings().model_copy(update={"llm_model": model}) if model else get_settings()
    config = resolve_llm(settings)
    if not config.configured:
        sys.exit(f"LLM provider {config.provider!r} needs {config.missing}.")
    result = await replay_turn(
        writer().session,
        uuid.UUID(turn_id),
        create_llm(config),
        live_tools=live_tools,
        embedder=get_embedder(),
    )
    print(format_replay(result))
    return 1 if result.diverged else 0


async def scenario_from_turn_cmd(turn_id: str) -> None:
    import uuid

    from app.agent.scenario_export import write_skeleton
    from app.agent.timeline import load_turn

    async with writer().session() as db:
        path = write_skeleton(await load_turn(db, uuid.UUID(turn_id)))
    print(f"wrote {path.relative_to(Path.cwd()) if path.is_relative_to(Path.cwd()) else path}")


def publish_test_event(sku: str, date_from: str, date_to: str, reason: str) -> None:
    """Send a ProductAvailabilityChanged event to the bus, as production would (spec 05, Req 5.6)."""
    from datetime import date

    from app.events.inbound.contracts import PRODUCT_AVAILABILITY_CHANGED, SOURCE, ProductAvailabilityChanged
    from app.events.publisher import events_client

    detail = ProductAvailabilityChanged(
        sku=sku,
        unavailable_from=date.fromisoformat(date_from),
        unavailable_to=date.fromisoformat(date_to),
        reason=reason,
    )
    res = events_client().put_events(
        Entries=[
            {
                "Source": SOURCE,
                "DetailType": PRODUCT_AVAILABILITY_CHANGED,
                "EventBusName": get_settings().event_bus_name,
                "Detail": detail.model_dump_json(),
            }
        ]
    )
    print(f"published {PRODUCT_AVAILABILITY_CHANGED} for {sku}: {res['Entries'][0].get('EventId', res)}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("seed", help="load demo data (idempotent)")
    sub.add_parser("export-event-schemas", help="write docs/events/*.json from the event contracts")
    emb = sub.add_parser("embed-products", help="embed products that are missing or out of date")
    emb.add_argument("--all", action="store_true", help="re-embed every product")
    ing = sub.add_parser("ingest-knowledge", help="load knowledge documents (.md/.txt)")
    ing.add_argument("--path", default=None)
    ing.add_argument("--reindex", action="store_true")
    admin = sub.add_parser("create-admin", help="create an admin user")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    rep = sub.add_parser("replay-turn", help="re-run a recorded assistant turn (prints a trajectory diff)")
    rep.add_argument("turn_id")
    rep.add_argument("--model", help="model id for the same provider (default: the configured model)")
    rep.add_argument("--prompt-version", help="fail unless this checkout has that PROMPT_VERSION")
    rep.add_argument("--live-tools", action="store_true", help="run unrecorded READ tools on the current DB")
    pte = sub.add_parser("publish-test-event", help="send a test inbound event to LocalStack")
    pte.add_argument("kind", choices=["product-unavailable"])
    pte.add_argument("--sku", required=True)
    pte.add_argument("--from", dest="date_from", required=True)
    pte.add_argument("--to", dest="date_to", required=True)
    pte.add_argument("--reason", default="Test: production can't make it")
    sft = sub.add_parser(
        "scenario-from-turn", help="write an eval scenario skeleton to evals/scenarios/inbox/"
    )
    sft.add_argument("turn_id")
    args = parser.parse_args(argv)

    setup_logging(get_settings().log_level)
    if args.command == "export-event-schemas":
        export_event_schemas()
        return
    if args.command == "publish-test-event":
        publish_test_event(args.sku, args.date_from, args.date_to, args.reason)
        return

    async def run() -> None:
        try:
            if args.command == "seed":
                await seed()
            elif args.command == "create-admin":
                await create_admin(args.email, args.name)
            elif args.command == "embed-products":
                await embed_products_cmd(args.all)
            elif args.command == "ingest-knowledge":
                await ingest_knowledge_cmd(args.path, args.reindex)
            elif args.command == "replay-turn":
                code = await replay_turn_cmd(args.turn_id, args.model, args.prompt_version, args.live_tools)
                if code:
                    raise SystemExit(code)
            elif args.command == "scenario-from-turn":
                await scenario_from_turn_cmd(args.turn_id)
        finally:
            await close_db()

    asyncio.run(run())


if __name__ == "__main__":
    main()
