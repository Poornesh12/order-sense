"""Spec 04, Req 3 / 6.4 / 9.1: replay a recorded turn (recorded tool results, divergence, live reads,
never writing to the original conversation) and scenario-from-turn."""

import uuid

import pytest
import yaml
from sqlalchemy import func, select

from app.agent.providers.fakes import ScriptedLLMClient, call, reply
from app.agent.replay import format_replay, replay_turn
from app.agent.scenario_export import scenario_skeleton, write_skeleton
from app.agent.timeline import load_turn
from app.models import AssistantMessage, AssistantTurn, Order
from evals.harness.scenario import Scenario
from tests.integration.agent_fixtures import agent_sessions, assistant_app, embedder, llm  # noqa: F401
from tests.integration.conftest import OPEN_DATE, auth, login

A = "/api/v1/assistant"


@pytest.fixture
async def recorded(assistant_app, llm, world, db):
    """A two-turn conversation; the second turn calls two read tools and is the one we replay."""
    tok = await login(assistant_app, world.orderer.email)
    conv = (await assistant_app.post(f"{A}/conversations", headers=auth(tok))).json()["result"]["id"]
    llm.queue(reply("Hi! How can I help?"))
    await assistant_app.post(f"{A}/conversations/{conv}/messages", headers=auth(tok), json={"text": "hello"})
    llm.queue(
        call(("list_delivery_locations", {"text": "Location A"}), ("get_missing_orders", {})),
        reply("Location A still needs an order.", input_tokens=40, output_tokens=12),
    )
    body = (
        await assistant_app.post(
            f"{A}/conversations/{conv}/messages",
            headers=auth(tok),
            json={"text": "what still needs ordering?"},
        )
    ).json()["result"]
    await assistant_app.post(
        f"{A}/messages/{body['messages'][-1]['id']}/feedback",
        headers=auth(tok),
        json={"rating": "down", "comment": "It should name the cutoff"},
    )
    return uuid.UUID(body["turn_id"]), conv


async def counts(db, conv):
    msgs = await db.scalar(
        select(func.count()).select_from(AssistantMessage).where(AssistantMessage.conversation_id == conv)
    )
    turns = await db.scalar(
        select(func.count()).select_from(AssistantTurn).where(AssistantTurn.conversation_id == conv)
    )
    return msgs, turns


async def test_replay_uses_recorded_results_and_matches(recorded, agent_sessions, db):
    turn_id, conv = recorded
    before = await counts(db, conv)
    new_model = ScriptedLLMClient(
        [
            call(
                ("get_missing_orders", {}), ("list_delivery_locations", {"text": "Location A"})
            ),  # other order
            reply("Location A still needs an order."),
        ],
        model="candidate",
    )
    result = await replay_turn(agent_sessions, turn_id, new_model)
    assert result.diverged is None and result.final_reply == "Location A still needs an order."
    assert [src for s in result.steps for *_, src in s.calls] == ["recorded", "recorded"]
    sent = new_model.requests[0]["messages"]
    assert [m.role for m in sent] == ["user", "assistant", "user"]  # history before the turn + the message
    assert sent[-1].text == "what still needs ordering?"
    tool_msgs = [m for m in new_model.requests[1]["messages"] if m.role == "tool"]
    assert {m.tool_name for m in tool_msgs} == {"get_missing_orders", "list_delivery_locations"}
    assert await counts(db, conv) == before  # nothing written
    text = format_replay(result)
    assert "ORIGINAL (scripted" in text and "REPLAY (candidate" in text
    assert "+ " in text and "- get_missing_orders({})" in text  # same calls, different order
    assert "Result: different" in text
    assert "replay 20 in / 10 out (2 steps)" in text


async def test_replay_reports_divergence(recorded, agent_sessions):
    turn_id, _ = recorded
    new_model = ScriptedLLMClient([call(("get_order", {"order_number": "OS-1"})), reply("x")])
    result = await replay_turn(agent_sessions, turn_id, new_model)
    assert result.diverged is not None and result.diverged.step == 1
    assert "diverged at step 1: unrecorded call get_order" in str(result.diverged)
    assert "⚠ diverged at step 1" in format_replay(result)


async def test_live_tools_run_reads_but_never_writes(recorded, agent_sessions, db):
    turn_id, _ = recorded
    reads = ScriptedLLMClient([call(("list_orders", {})), reply("ok")])
    result = await replay_turn(agent_sessions, turn_id, reads, live_tools=True)
    assert result.diverged is None and result.steps[0].calls[0][2] == "live"

    args = {"location_code": "LOC-A", "delivery_date": OPEN_DATE.isoformat()}
    writes = ScriptedLLMClient([call(("create_draft_order", args)), reply("made it")])
    result = await replay_turn(agent_sessions, turn_id, writes, live_tools=True)
    assert result.diverged is not None and "refusing to run a write/confirm tool live" in str(result.diverged)
    assert await db.scalar(select(func.count()).select_from(Order)) == 0


async def test_scenario_from_turn(recorded, agent_sessions, tmp_path):
    turn_id, _ = recorded
    async with agent_sessions() as db:
        rec = await load_turn(db, turn_id)
    text = scenario_skeleton(rec)
    assert "# User feedback: 👎 It should name the cutoff" in text
    assert "# - tools_called: [list_delivery_locations, get_missing_orders]" in text
    assert "# - tool_args: {tool: list_delivery_locations, path: \"$.text\", equals: 'Location A'}" in text
    data = yaml.safe_load(text)
    scenario = Scenario.model_validate(data[0])  # a valid skeleton
    assert [t.user for t in scenario.turns] == ["hello", "what still needs ordering?"]
    assert scenario.actor.endswith("@test.local") or "@" in scenario.actor
    path = write_skeleton(rec, tmp_path)
    assert path.name == f"turn_{str(turn_id)[:8]}.yaml" and path.read_text() == text
