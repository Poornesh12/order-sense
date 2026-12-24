"""Spec 04: streamed turns (SSE), cancellation, client disconnect and feedback."""

import asyncio
import json
from dataclasses import replace

import pytest
from sqlalchemy import func, select

from app.agent import tasks as agent_tasks
from app.agent.providers import LLMError
from app.agent.providers.fakes import Pause, call, reply
from app.agent.tools import REGISTRY
from app.models import AssistantFeedback, AssistantMessage, AssistantTurn, Order
from tests.integration.agent_fixtures import agent_sessions, assistant_app, embedder, llm  # noqa: F401
from tests.integration.conftest import OPEN_DATE, auth, login

A = "/api/v1/assistant"


def parse_sse(raw: str) -> list[tuple[str, dict]]:
    events = []
    for block in raw.split("\n\n"):
        lines = [x for x in block.split("\n") if x and not x.startswith(":")]
        if not lines:
            continue
        kind = next(x[7:] for x in lines if x.startswith("event: "))
        data = json.loads(next(x[6:] for x in lines if x.startswith("data: ")))
        events.append((kind, data))
    return events


async def running_turn_id(session_factory):
    """Read the turn id with a short session (the long-lived `db` session must not nest inside a running
    request's savepoint)."""
    async with session_factory() as s:
        turn_id = await s.scalar(select(AssistantTurn.id))
        await s.commit()
    return turn_id


@pytest.fixture
async def chat(assistant_app, world):
    tok = await login(assistant_app, world.orderer.email)

    async def new_conversation() -> str:
        return (await assistant_app.post(f"{A}/conversations", headers=auth(tok))).json()["result"]["id"]

    conv = await new_conversation()

    async def send(text: str, conversation: str | None = None):
        return await assistant_app.post(
            f"{A}/conversations/{conversation or conv}/messages", headers=auth(tok), json={"text": text}
        )

    async def stream(text: str, conversation: str | None = None):
        res = await assistant_app.post(
            f"{A}/conversations/{conversation or conv}/messages/stream",
            headers=auth(tok),
            json={"text": text},
        )
        await agent_tasks.drain(5)
        return res

    send.stream, send.token, send.conversation, send.new = stream, tok, conv, new_conversation
    send.client = assistant_app
    return send


async def test_stream_emits_events_in_order(chat, llm, db):
    llm.queue(
        call(("list_delivery_locations", {"text": "Location A"})),
        reply("Location A is on your route.", input_tokens=12, output_tokens=7),
    )
    res = await chat.stream("Where can I order?")
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(res.text)
    kinds = [k for k, _ in events]
    deltas = [d["text"] for k, d in events if k == "text_delta"]
    assert kinds[:5] == [
        "turn_started",
        "step_started",
        "tool_call_started",
        "tool_call_finished",
        "step_started",
    ]
    assert kinds[-1] == "turn_finished" and set(kinds[5:-1]) == {"text_delta"}
    assert "".join(deltas) == "Location A is on your route." and len(deltas) > 1
    started, finished = events[2][1], events[3][1]
    assert started["name"] == finished["name"] == "list_delivery_locations"
    assert started["args_summary"] == "text='Location A'" and finished["ok"] is True
    assert finished["summary"] == "Looked up locations"
    done = events[-1][1]
    assert done["status"] == "COMPLETED" and done["usage"] == {"input_tokens": 22, "output_tokens": 12}
    assert [m["role"] for m in done["messages"]] == ["user", "assistant", "tool", "assistant"]
    assert all(r["streamed"] for r in llm.requests)
    turn = await db.scalar(select(AssistantTurn).where(AssistantTurn.id == done["turn_id"]))
    assert turn.status == "COMPLETED" and turn.toolset_version and turn.duration_ms is not None


async def test_streamed_and_plain_turns_store_identical_rows(chat, llm, db):
    script = [
        call(("get_missing_orders", {}), ("list_delivery_locations", {})),
        reply("Nothing is missing.", chunks=["Nothing ", "is ", "missing."]),
    ]

    async def rows(conversation: str):
        found = await db.scalars(
            select(AssistantMessage)
            .where(AssistantMessage.conversation_id == conversation)
            .order_by(AssistantMessage.id)
        )
        return [
            (m.role, m.text, m.tool_calls, m.tool_name, m.tool_result, m.step, m.input_tokens, m.model)
            for m in found
        ]

    llm.queue(*script)
    await chat("anything missing?")
    other = await chat.new()
    llm.queue(*script)
    await chat.stream("anything missing?", conversation=other)
    plain, streamed = await rows(chat.conversation), await rows(other)
    assert plain == streamed and len(plain) == 5
    assert [r[5] for r in plain] == [None, 1, 1, 1, 2]  # user message has no step
    assert [r["streamed"] for r in llm.requests] == [False, False, True, True]


async def test_stream_reports_errors_and_limits(chat, llm, db):
    llm.queue(LLMError("down"))
    events = parse_sse((await chat.stream("hello")).text)
    assert [k for k, _ in events] == ["turn_started", "step_started", "error"]
    assert events[-1][1]["code"] == "ASSISTANT_UPSTREAM_ERROR"
    assert await db.scalar(select(AssistantTurn.status)) == "FAILED"
    # Errors raised before the stream opens are plain JSON errors.
    res = await chat.client.post(
        f"{A}/conversations/00000000-0000-0000-0000-000000000000/messages/stream",
        headers=auth(chat.token),
        json={"text": "x"},
    )
    assert res.status_code == 404 and res.json()["error"]["code"] == "NOT_FOUND"


async def test_client_disconnect_does_not_stop_the_turn(chat, llm, db):
    """Drive the ASGI app directly so the client can 'disconnect' mid-stream."""
    gate = asyncio.Event()
    # The model is "thinking" (paused, no DB work) while the client goes away. In production the turn and
    # the request use different connections; here they share one, so they must not overlap.
    llm.queue(Pause(gate), call(("get_missing_orders", {})), reply("All done."))
    disconnect = asyncio.Event()
    sent: list[dict] = []
    body = json.dumps({"text": "check"}).encode()
    first = True

    async def receive():
        nonlocal first
        if first:
            first = False
            return {"type": "http.request", "body": body, "more_body": False}
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if message["type"] == "http.response.body" and b"step_started" in message.get("body", b""):
            disconnect.set()  # the user closed the tab while the assistant was working

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": f"{A}/conversations/{chat.conversation}/messages/stream",
        "raw_path": b"",
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"content-type", b"application/json"),
            (b"authorization", f"Bearer {chat.token}".encode()),
        ],
        "client": ("test", 1),
        "server": ("test", 80),
    }
    await asyncio.wait_for(chat.client._transport.app(scope, receive, send), timeout=5)
    assert disconnect.is_set() and agent_tasks.running() == 1
    gate.set()  # the model answers after the client has gone
    await agent_tasks.drain(5)
    turn = await db.scalar(select(AssistantTurn))
    assert turn.status == "COMPLETED"
    texts = list(await db.scalars(select(AssistantMessage.text).order_by(AssistantMessage.id)))
    assert texts[-1] == "All done."


async def test_cancel_between_steps(chat, llm, db, session_factory):
    gate = asyncio.Event()
    pause = Pause(gate)
    llm.queue(pause, call(("get_missing_orders", {})), reply("never sent"))
    running = asyncio.create_task(chat("check"))
    await asyncio.wait_for(pause.reached.wait(), 5)
    turn_id = await running_turn_id(session_factory)
    res = await chat.client.post(f"{A}/turns/{turn_id}/cancel", headers=auth(chat.token))
    assert res.status_code == 200 and res.json()["result"]["cancel_requested"] is True
    gate.set()
    body = (await running).json()["result"]
    assert body["status"] == "CANCELLED" and len(llm.requests) == 1  # stopped before step 2
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "tool", "assistant"]
    assert (
        body["messages"][-1]["text"] == "Stopped as you asked. Before stopping I did: Checked missing orders."
    )
    res = await chat.client.post(f"{A}/turns/{turn_id}/cancel", headers=auth(chat.token))
    assert res.status_code == 409 and res.json()["error"]["code"] == "TURN_NOT_RUNNING"


async def test_cancel_is_checked_before_a_write_tool(chat, llm, db, session_factory):
    gate = asyncio.Event()
    pause = Pause(gate)
    args = {"location_code": "LOC-A", "delivery_date": OPEN_DATE.isoformat()}
    llm.queue(pause, call(("get_missing_orders", {}), ("create_draft_order", args)))
    running = asyncio.create_task(chat("make a draft"))
    await asyncio.wait_for(pause.reached.wait(), 5)
    turn_id = await running_turn_id(session_factory)
    await chat.client.post(f"{A}/turns/{turn_id}/cancel", headers=auth(chat.token))
    gate.set()
    body = (await running).json()["result"]
    assert body["status"] == "CANCELLED"
    tools = {m["tool_name"]: m["ok"] for m in body["messages"] if m["role"] == "tool"}
    assert tools == {
        "get_missing_orders": True,
        "create_draft_order": False,
    }  # the read ran, the write didn't
    assert await db.scalar(select(func.count()).select_from(Order)) == 0


async def test_a_running_write_is_never_interrupted(chat, llm, db, session_factory, monkeypatch):
    spec = REGISTRY["create_draft_order"]
    entered, release = asyncio.Event(), asyncio.Event()

    async def slow_write(ctx, args):
        entered.set()
        await release.wait()
        return await spec.handler(ctx, args)

    monkeypatch.setitem(REGISTRY, "create_draft_order", replace(spec, handler=slow_write))
    args = {"location_code": "LOC-A", "delivery_date": OPEN_DATE.isoformat()}
    llm.queue(call(("create_draft_order", args)), reply("never sent"))
    running = asyncio.create_task(chat("make a draft"))
    await asyncio.wait_for(entered.wait(), 5)
    turn_id = await running_turn_id(session_factory)
    await chat.client.post(f"{A}/turns/{turn_id}/cancel", headers=auth(chat.token))
    release.set()
    body = (await running).json()["result"]
    assert body["status"] == "CANCELLED" and len(llm.requests) == 1
    assert [m["ok"] for m in body["messages"] if m["role"] == "tool"] == [True]
    assert await db.scalar(select(func.count()).select_from(Order)) == 1  # the write completed
    assert body["changed_orders"]


async def test_cancel_other_users_turn_is_404(chat, llm, db, world):
    llm.queue(reply("hi"))
    await chat("hello")
    turn_id = await db.scalar(select(AssistantTurn.id))
    other = await login(chat.client, world.manager.email)
    res = await chat.client.post(f"{A}/turns/{turn_id}/cancel", headers=auth(other))
    assert res.status_code == 404


async def test_feedback_latest_wins_and_shows_in_conversation(chat, llm, db, world):
    llm.queue(reply("Here you go."))
    body = (await chat("hello")).json()["result"]
    user_msg, answer = body["messages"][0]["id"], body["messages"][-1]["id"]
    url = f"{A}/messages/{answer}/feedback"
    assert (await chat.client.post(url, headers=auth(chat.token), json={"rating": "up"})).status_code == 200
    res = await chat.client.post(
        url, headers=auth(chat.token), json={"rating": "down", "comment": "  Wrong location  "}
    )
    assert res.json()["result"] == {"message_id": answer, "rating": "down", "comment": "Wrong location"}
    rows = list(await db.scalars(select(AssistantFeedback)))
    assert [(r.rating, r.comment) for r in rows] == [("down", "Wrong location")]
    conv = (await chat.client.get(f"{A}/conversations/{chat.conversation}", headers=auth(chat.token))).json()
    assert conv["result"]["messages"][-1]["feedback"] == "down"
    # Only assistant replies in your own conversations.
    bad = await chat.client.post(
        f"{A}/messages/{user_msg}/feedback", headers=auth(chat.token), json={"rating": "up"}
    )
    assert bad.status_code == 404
    other = await login(chat.client, world.manager.email)
    assert (await chat.client.post(url, headers=auth(other), json={"rating": "up"})).status_code == 404
    assert (await chat.client.post(url, headers=auth(chat.token), json={"rating": "meh"})).status_code == 400
