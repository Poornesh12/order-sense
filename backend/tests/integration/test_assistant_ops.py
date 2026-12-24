"""Spec 04: token budgets (Req 7), /metrics, admin turns API (Req 2.6, 6.3)."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.agent.providers.fakes import call, reply
from app.core import time as clock
from app.core.config import get_settings
from app.models import AssistantTurn
from tests.integration.agent_fixtures import agent_sessions, assistant_app, embedder, llm  # noqa: F401
from tests.integration.conftest import NOW, auth, login

A = "/api/v1/assistant"
ADMIN = "/api/v1/admin/assistant"


@pytest.fixture
async def chat(assistant_app, world):
    tok = await login(assistant_app, world.orderer.email)
    conv = (await assistant_app.post(f"{A}/conversations", headers=auth(tok))).json()["result"]["id"]

    async def send(text: str):
        return await assistant_app.post(
            f"{A}/conversations/{conv}/messages", headers=auth(tok), json={"text": text}
        )

    send.token, send.client, send.conversation = tok, assistant_app, conv
    return send


# ---------------------------------------------------------------- budgets


async def test_turn_budget_stops_before_the_next_step(chat, llm, monkeypatch):
    monkeypatch.setattr(get_settings(), "assistant_turn_token_budget", 2500)
    llm.queue(
        call(("get_missing_orders", {}), input_tokens=1000, output_tokens=50),
        call(("list_orders", {}), input_tokens=1200, output_tokens=50),  # 2300 used + ≥1200 next > 2500
        reply("never sent"),
    )
    body = (await chat("check everything")).json()["result"]
    assert body["status"] == "BUDGET_EXCEEDED" and len(llm.requests) == 2
    assert body["messages"][-1]["text"].startswith("I stopped because this request reached its size limit")
    assert "Checked missing orders; Listed orders" in body["messages"][-1]["text"]


async def test_daily_token_limit_and_status(chat, llm, monkeypatch, db):
    llm.queue(reply("hi", input_tokens=700, output_tokens=300))
    await chat("first")
    status = (await chat.client.get(f"{A}/status", headers=auth(chat.token))).json()["result"]
    assert status["tokens_today"] == 1000 and status["daily_token_limit"] == 1_000_000
    assert status["turn_token_budget"] == 60_000
    monkeypatch.setattr(get_settings(), "assistant_daily_token_limit", 1000)
    res = await chat("second")
    assert res.status_code == 429
    err = res.json()["error"]
    assert err["code"] == "ASSISTANT_DAILY_LIMIT" and err["details"]["limit_type"] == "tokens"
    assert len(list(await db.scalars(select(AssistantTurn)))) == 1  # no turn started


# ---------------------------------------------------------------- metrics


async def test_metrics_endpoint(chat, llm, assistant_app):
    llm.queue(call(("get_missing_orders", {})), reply("done"))
    await chat("anything missing?")
    body = (await assistant_app.get("/metrics")).text
    assert 'assistant_turns_total{status="COMPLETED"}' in body
    assert 'assistant_tool_calls_total{outcome="ok",tool="get_missing_orders"}' in body
    assert 'assistant_tokens_total{direction="input",model="scripted"}' in body
    assert "assistant_model_duration_seconds_bucket" in body and "assistant_turn_steps_bucket" in body
    assert "user" not in body.split("# HELP")[0]  # no per-user labels anywhere


async def test_metrics_only_for_local_clients(assistant_app):
    from httpx import ASGITransport, AsyncClient

    app = assistant_app._transport.app
    async with AsyncClient(transport=ASGITransport(app=app, client=("8.8.8.8", 5)), base_url="http://t") as c:
        assert (await c.get("/metrics")).status_code == 404


# ---------------------------------------------------------------- admin turns


async def test_admin_turns_list_filters_and_timeline(chat, llm, assistant_app, world):
    llm.queue(
        call(("get_missing_orders", {}), ("get_order", {"order_number": "OS-404"}), input_tokens=900),
        reply("Here is what I found.", input_tokens=1100),
    )
    good = (await chat("what's missing?")).json()["result"]
    clock.freeze(NOW + timedelta(minutes=5))
    llm.queue(reply("Short answer."))
    other = (await chat("hello")).json()["result"]
    answer_id = good["messages"][-1]["id"]
    await chat.client.post(
        f"{A}/messages/{answer_id}/feedback",
        headers=auth(chat.token),
        json={"rating": "down", "comment": "Too vague"},
    )

    admin = await login(assistant_app, world.admin.email)
    listed = (await assistant_app.get(f"{ADMIN}/turns", headers=auth(admin))).json()["result"]
    assert listed["total"] == 2 and [t["id"] for t in listed["items"]] == [other["turn_id"], good["turn_id"]]
    row = listed["items"][1]
    assert row["user"]["full_name"] == world.orderer.full_name and row["question"] == "what's missing?"
    assert row["total_tokens"] == 2010 and row["feedback"] == {"up": 0, "down": 1, "comment": "Too vague"}
    assert row["toolset_version"] and row["duration_ms"] is not None

    async def ids(**params):
        res = await assistant_app.get(f"{ADMIN}/turns", headers=auth(admin), params=params)
        return [t["id"] for t in res.json()["result"]["items"]]

    assert await ids(feedback="down") == [good["turn_id"]]
    assert await ids(feedback="none") == [other["turn_id"]]
    assert await ids(min_tokens=1000) == [good["turn_id"]]
    assert await ids(status="COMPLETED", user_id=world.orderer.id) == [other["turn_id"], good["turn_id"]]
    assert await ids(has_error=True) == []
    assert await ids(date_from="2027-03-10") == []

    detail = (await assistant_app.get(f"{ADMIN}/turns/{good['turn_id']}", headers=auth(admin))).json()[
        "result"
    ]
    assert detail["user_message"] == "what's missing?" and detail["final_reply"] == "Here is what I found."
    assert [s["step"] for s in detail["timeline"]] == [1, 2]
    calls = detail["timeline"][0]["tool_calls"]
    assert [(c["name"], c["ok"], c["error_code"]) for c in calls] == [
        ("get_missing_orders", True, None),
        ("get_order", False, "NOT_FOUND"),
    ]
    assert calls[1]["arguments"] == {"order_number": "OS-404"} and calls[0]["result"]["ok"] is True
    assert (
        detail["timeline"][0]["input_tokens"] == 900
        and detail["timeline"][1]["text"] == "Here is what I found."
    )
    assert detail["ratings"][0]["comment"] == "Too vague"
    assert detail["feedback"] == {"up": 0, "down": 1, "comment": "Too vague"}


async def test_admin_turns_need_permission(chat, assistant_app, world):
    manager = await login(assistant_app, world.manager.email)
    assert (await assistant_app.get(f"{ADMIN}/turns", headers=auth(manager))).status_code == 403
    admin = await login(assistant_app, world.admin.email)
    missing = await assistant_app.get(
        f"{ADMIN}/turns/00000000-0000-0000-0000-000000000000", headers=auth(admin)
    )
    assert missing.status_code == 404
