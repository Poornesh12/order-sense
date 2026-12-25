"""Spec 05, tasks 2–3: tool policies, sub-agents and the route batch build (Req 1, 2, 10.1)."""

import asyncio
import json
import uuid
from datetime import time

import pytest
from pydantic import BaseModel
from sqlalchemy import func, select

from app.agent import tools as registry
from app.agent.providers import LLMResponse
from app.agent.providers.fakes import ScriptedLLMClient, call, reply
from app.agent.reviewer import excluded_allergens
from app.agent.subagents import SubAgentSpec, run_many, run_subagent
from app.agent.tools.policy import CHAT_POLICY, reviewer_policy
from app.crud.users import to_current_user
from app.models import (
    AssistantConversation,
    AssistantMemory,
    AssistantMessage,
    AssistantPendingAction,
    AssistantTurn,
    AuditEvent,
    DeliveryLocation,
    MenuItem,
    Order,
    OutboxEvent,
    Product,
)
from app.services import orders as orders_service
from tests.integration.agent_fixtures import agent_sessions, assistant_app, embedder, llm  # noqa: F401
from tests.integration.conftest import OPEN_DATE, auth, login

A = "/api/v1/assistant"
OK_REVIEW = json.dumps({"status": "ok", "changes": [], "notes": []})


# ---------------------------------------------------------------- fixtures


@pytest.fixture
async def route12(db, world):
    """Route W-001 with 12 locations: LOC-A plus LOC-01..LOC-11. LOC-11's cutoff (2 days before) has
    passed; LOC-01 sells a nut bar and has a 'no nuts' location memory."""
    nut = Product(
        sku="NUTBAR",
        name="Nut bar",
        description="",
        category="Snacks",
        unit="each",
        allergens=["tree nuts"],
        shelf_life_days=5,
        is_active=True,
    )
    db.add(nut)
    await db.flush()
    db.add(MenuItem(menu_id=world.menu.id, product_id=nut.id, unit_price=2, par_qty=6, is_available=True))
    locations = []
    for i in range(1, 12):
        loc = DeliveryLocation(
            code=f"LOC-{i:02d}",
            name=f"Location {i:02d}",
            account_id=world.location.account_id,
            route_id=world.route.id,
            menu_id=world.menu.id,
            delivery_weekdays=[1, 2, 3, 4, 5],
            cutoff_days_before=2 if i == 11 else 1,
            cutoff_time=time(14, 0),
            is_active=True,
        )
        db.add(loc)
        locations.append(loc)
    await db.flush()
    db.add(
        AssistantMemory(
            user_id=world.orderer.id,
            scope="location",
            location_id=locations[0].id,
            text="Location 01 never wants nut products",
            created_by="user_request",
        )
    )
    await db.commit()
    return locations


async def parent_context(session_factory, db, user, llm, policy=CHAT_POLICY):
    conv = AssistantConversation(id=uuid.uuid4(), user_id=user.id, title="t")
    db.add(conv)
    await db.flush()
    turn = AssistantTurn(
        id=uuid.uuid4(),
        conversation_id=conv.id,
        user_id=user.id,
        status="RUNNING",
        model="scripted",
        prompt_version="t",
    )
    db.add(turn)
    await db.commit()
    actor = to_current_user(await db.get(type(user), user.id))
    return registry.ToolContext(session_factory, actor, conv.id, turn.id, None, None, policy=policy, llm=llm)


class Answer(BaseModel):
    value: int


ECHO = SubAgentSpec(
    name="echo",
    system=lambda d: 'Return JSON {"value": n}.',
    render_input=lambda d: f"n = {d}",
    policy=lambda d: reviewer_policy("OS-NONE"),
    output_model=Answer,
    max_steps=2,
    token_budget=5000,
)


# ---------------------------------------------------------------- policy


async def test_policy_filters_tools_and_denies_other_orders(world, db, agent_sessions):
    actor = to_current_user(world.orderer)
    names = {s.name for s in registry.tools_for(actor, reviewer_policy("OS-1"))}
    assert "update_draft_lines" in names and "get_order" in names
    assert not names & {
        "build_route_drafts",
        "create_draft_order",
        "request_place_order",
        "request_place_orders",
    }

    mine = await orders_service.create_draft(
        db, actor, "ui", world.location.id, OPEN_DATE, [{"sku": "WRAP", "quantity": 4}]
    )
    ctx = await parent_context(agent_sessions, db, world.orderer, None, policy=reviewer_policy("OS-OTHER"))
    out = await registry.execute(
        registry.REGISTRY["update_draft_lines"],
        ctx,
        {"order_number": mine.order_number, "changes": [{"sku": "WRAP", "quantity": 9}]},
    )
    assert out.result["error"]["code"] == "POLICY_DENIED"
    out = await registry.execute(
        registry.REGISTRY["build_route_drafts"],
        ctx,
        {"route_code": "W-001", "delivery_date": OPEN_DATE.isoformat()},
    )
    assert out.result["error"]["code"] == "POLICY_DENIED"
    await db.refresh(mine)
    assert mine.lines[0].quantity == 4  # untouched


# ---------------------------------------------------------------- sub-agents


async def test_subagent_output_child_turn_and_hidden_messages(world, db, agent_sessions, assistant_app):
    llm = ScriptedLLMClient([reply('Sure: {"value": 7}')])
    ctx = await parent_context(agent_sessions, db, world.orderer, llm)
    result = await run_subagent(ctx, ECHO, 7)
    assert result.ok and result.output == {"value": 7} and result.status == "COMPLETED"
    child = await db.get(AssistantTurn, result.turn_id)
    assert (child.kind, child.parent_turn_id, child.subagent_name) == ("subagent", ctx.turn_id, "echo")
    assert llm.requests[0]["system"].startswith("Return JSON") and len(llm.requests[0]["messages"]) == 1
    assert "build_route_drafts" not in llm.requests[0]["tools"]
    # Child messages live in the parent conversation but aren't part of the chat.
    tok = await login(assistant_app, world.orderer.email)
    conv = (await assistant_app.get(f"{A}/conversations/{ctx.conversation_id}", headers=auth(tok))).json()
    assert conv["result"]["messages"] == []
    stored = await db.scalar(
        select(func.count()).select_from(AssistantMessage).where(AssistantMessage.turn_id == child.id)
    )
    assert stored == 2


async def test_subagent_repairs_once_then_fails(world, db, agent_sessions):
    llm = ScriptedLLMClient([reply("seven"), reply('{"value": 7}')])
    ctx = await parent_context(agent_sessions, db, world.orderer, llm)
    fixed = await run_subagent(ctx, ECHO, 7)
    assert fixed.ok and fixed.output == {"value": 7} and len(llm.requests) == 2
    assert "not valid" in llm.requests[1]["messages"][-1].text and llm.requests[1]["tools"] == []

    llm.queue(reply("seven"), reply('{"value": "seven"}'))
    broken = await run_subagent(ctx, ECHO, 7)
    assert not broken.ok and broken.error == "INVALID_SUBAGENT_OUTPUT" and broken.turn_id


async def test_depth_limit_and_concurrency_bound(world, db, agent_sessions):
    class Counting(ScriptedLLMClient):
        active = peak = 0

        async def generate(self, system, messages, tools):
            Counting.active += 1
            Counting.peak = max(Counting.peak, Counting.active)
            await asyncio.sleep(0.02)
            Counting.active -= 1
            return LLMResponse('{"value": 1}', [], None, 3, 2, "scripted")

    llm = Counting()
    ctx = await parent_context(agent_sessions, db, world.orderer, llm)
    results = await run_many(ctx, ECHO, [1, 2, 3, 4, 5], concurrency=2)
    assert all(r.ok for r in results) and Counting.peak == 2

    child_ctx = await parent_context(agent_sessions, db, world.orderer, llm, policy=reviewer_policy("X"))
    nested = await run_subagent(child_ctx, ECHO, 1)
    assert not nested.ok and nested.error == "SUBAGENTS_NOT_ALLOWED"


def test_excluded_allergens_from_memories():
    assert excluded_allergens(["Location 01 never wants nut products"]) >= {"tree nuts", "peanuts"}
    assert excluded_allergens(["No dairy please", "Likes extra wraps"]) == {"dairy"}
    assert excluded_allergens(["Sells lots of nut bars"]) == set()


# ---------------------------------------------------------------- route batch, end to end


class RouteLLM(ScriptedLLMClient):
    """Orchestrator steps come from the script; reviewer sub-agents answer by their input."""

    def __init__(self, script, reviewer=None):
        super().__init__(script)
        self.reviewer = reviewer or (lambda facts: OK_REVIEW)
        self.reviews: list[dict] = []

    async def generate(self, system, messages, tools):
        if system.startswith("You review ONE draft"):
            facts = json.loads(messages[0].text.split("\n", 1)[1])
            self.reviews.append(facts)
            return LLMResponse(self.reviewer(facts), [], None, 50, 10, "scripted")
        return await super().generate(system, messages, tools)


async def test_route_batch_build_review_and_partial_confirm(
    world, db, route12, assistant_app, agent_sessions
):
    from app.agent.deps import get_llm

    actor = to_current_user(world.orderer)
    # A person already has a draft with lines for Location 02: it must be kept as is.
    loc02 = route12[1]
    person = await orders_service.create_draft(
        db, actor, "ui", loc02.id, OPEN_DATE, [{"sku": "SALAD", "quantity": 3}]
    )
    llm = RouteLLM(
        [
            call(("build_route_drafts", {"route_code": "W-001", "delivery_date": OPEN_DATE.isoformat()})),
            # step 2 is filled in below once the order numbers are known
        ]
    )
    assistant_app._transport.app.dependency_overrides[get_llm] = lambda: llm
    tok = await login(assistant_app, world.orderer.email)
    conv = (await assistant_app.post(f"{A}/conversations", headers=auth(tok))).json()["result"]["id"]

    original = llm.generate

    async def orchestrate(system, messages, tools):
        if not system.startswith("You review ONE draft") and len(llm.requests) >= 1 and not llm.script:
            report = next(m.tool_result for m in reversed(messages) if m.role == "tool")
            if any(m.tool_name == "request_place_orders" for m in messages if m.role == "tool"):
                llm.queue(reply("Please confirm the batch card."))
            else:
                llm.queue(call(("request_place_orders", {"order_numbers": report["ready_to_place"]})))
        return await original(system, messages, tools)

    llm.generate = orchestrate
    res = await assistant_app.post(
        f"{A}/conversations/{conv}/messages",
        headers=auth(tok),
        json={"text": "Build tomorrow's orders for W-001 from suggestions, then place them"},
    )
    body = res.json()["result"]
    assert res.status_code == 200 and body["status"] == "COMPLETED", body
    orchestrator_steps = await db.scalar(
        select(AssistantTurn.steps).where(AssistantTurn.id == uuid.UUID(body["turn_id"]))
    )
    assert orchestrator_steps <= 3

    report = next(m for m in llm.requests[1]["messages"] if m.role == "tool").tool_result
    by_loc = {r["location"]: r for r in report["locations"]}
    assert len(by_loc) == 12
    assert by_loc["LOC-11"]["action"] == "skipped" and by_loc["LOC-11"]["reason"] == "cutoff passed"
    assert by_loc["LOC-02"]["action"] == "kept" and by_loc["LOC-02"]["order_number"] == person.order_number
    assert by_loc["LOC-01"]["review"] == "needs_attention"  # nut bar vs. the 'no nuts' memory
    assert any("Nut bar" in n for n in by_loc["LOC-01"]["notes"])
    assert report["totals"]["drafts"] == 11 and report["reviewer_usage"]["runs"] == 11
    assert len(llm.reviews) == 11 and all("checks" in f for f in llm.reviews)

    child_turns = await db.scalar(
        select(func.count())
        .select_from(AssistantTurn)
        .where(AssistantTurn.parent_turn_id == uuid.UUID(body["turn_id"]))
    )
    assert child_turns == 11
    action = await db.scalar(
        select(AssistantPendingAction).where(AssistantPendingAction.action_type == "PLACE_ORDERS")
    )
    assert len(action.items) == 11 and action.summary["needs_attention"] == 1
    assert next(i for i in action.items if i["location"]["code"] == "LOC-01")["review"] == "needs_attention"
    placed_before = await db.scalar(select(func.count()).select_from(Order).where(Order.status == "PLACED"))
    assert placed_before == 0  # nothing placed by the agent

    # Someone edits one draft after the card was made: that order is STALE, the rest are placed.
    stale = await db.scalar(select(Order).where(Order.delivery_location_id == route12[4].id))
    await orders_service.replace_lines(
        db, actor, "ui", stale.id, stale.version, [{"sku": "WRAP", "quantity": 2}]
    )
    res = await assistant_app.post(f"{A}/actions/{action.id}/confirm", headers=auth(tok))
    result = res.json()["result"]
    assert res.status_code == 200 and result["status"] == "PARTIAL"
    await db.refresh(action)
    outcomes = {i["order_number"]: i["result"]["status"] for i in action.items}
    assert outcomes[stale.order_number] == "STALE" and list(outcomes.values()).count("CONFIRMED") == 10
    placed = await db.scalar(select(func.count()).select_from(Order).where(Order.status == "PLACED"))
    events = await db.scalar(select(func.count()).select_from(OutboxEvent))
    assert placed == 10 and events == 10
    sources = set(await db.scalars(select(AuditEvent.source).where(AuditEvent.action == "order.placed")))
    assert sources == {"assistant"}


async def test_batch_with_no_open_locations_and_scope(world, db, assistant_app, agent_sessions):
    ctx = await parent_context(agent_sessions, db, world.orderer, None)
    out = await registry.execute(
        registry.REGISTRY["build_route_drafts"],
        ctx,
        {"route_code": "W-002", "delivery_date": OPEN_DATE.isoformat()},
    )
    assert out.result["error"]["code"] == "NOT_FOUND"  # another user's route
    out = await registry.execute(
        registry.REGISTRY["request_place_orders"], ctx, {"order_numbers": ["OS-2027-999999"]}
    )
    assert out.result["error"]["code"] == "NOT_FOUND"


async def test_subagent_turn_is_nested_in_the_parent_trace(world, db, agent_sessions):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from app.agent import telemetry as tm

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tm.configure(provider)
    try:
        ctx = await parent_context(
            agent_sessions, db, world.orderer, ScriptedLLMClient([reply('{"value": 1}')])
        )
        with tm.tracer().start_as_current_span("tool.build_route_drafts") as parent:
            await run_subagent(ctx, ECHO, 1)
        child = next(s for s in exporter.get_finished_spans() if s.name == "assistant.turn")
        assert child.parent.span_id == parent.get_span_context().span_id
        assert child.attributes[tm.TURN_ID] != str(ctx.turn_id)
    finally:
        tm.configure(None)
