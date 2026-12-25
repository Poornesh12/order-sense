"""Spec 05, task 10: personal access tokens and the MCP server (SDK in-process client + HTTP auth)."""

import json
from datetime import timedelta

import pytest
from mcp.client.client import Client
from sqlalchemy import func, select

from app.core import time as clock
from app.crud.users import to_current_user
from app.mcp.server import Principal, build_server
from app.models import (
    AssistantPendingAction,
    AssistantTurn,
    AuditEvent,
    KnowledgeDocument,
    PersonalAccessToken,
)
from app.services import access_tokens
from app.services import orders as orders_service
from tests.integration.agent_fixtures import agent_sessions, assistant_app, embedder, llm  # noqa: F401
from tests.integration.conftest import NOW, OPEN_DATE, auth, login

TOKENS = "/api/v1/me/access-tokens"


# ---------------------------------------------------------------- tokens


async def test_token_lifecycle_shown_once_hashed_and_scoped(assistant_app, world, db):
    tok = await login(assistant_app, world.orderer.email)
    res = await assistant_app.post(
        TOKENS,
        headers=auth(tok),
        json={"name": "Claude Code", "permissions": ["catalog:view", "order:view"], "days": 30},
    )
    assert res.status_code == 201
    created = res.json()["result"]
    raw = created["token"]
    assert raw.startswith(f"osk_{created['prefix']}_") and created["permissions"] == [
        "catalog:view",
        "order:view",
    ]
    row = await db.get(PersonalAccessToken, created["id"])
    assert row.token_hash == access_tokens.hash_token(raw) and raw not in json.dumps(created["permissions"])
    listed = (await assistant_app.get(TOKENS, headers=auth(tok))).json()["result"]["items"]
    assert "token" not in listed[0] and listed[0]["active"]  # never shown again

    bad = await assistant_app.post(
        TOKENS, headers=auth(tok), json={"name": "x", "permissions": ["admin:users"], "days": 5}
    )
    assert bad.status_code == 400  # not the user's permission
    too_long = await assistant_app.post(
        TOKENS, headers=auth(tok), json={"name": "x", "permissions": ["order:view"], "days": 91}
    )
    assert too_long.status_code == 400
    revoked = await assistant_app.delete(f"{TOKENS}/{created['id']}", headers=auth(tok))
    assert revoked.json()["result"]["active"] is False
    other = await login(assistant_app, world.manager.email)
    assert (await assistant_app.delete(f"{TOKENS}/{created['id']}", headers=auth(other))).status_code == 404
    actions = list(
        await db.scalars(select(AuditEvent.action).where(AuditEvent.action.like("access_token.%")))
    )
    assert actions == ["access_token.created", "access_token.revoked"]


async def test_resolve_intersects_permissions_and_checks_expiry(world, db):
    actor = to_current_user(world.orderer)
    token, raw = await access_tokens.create(db, actor, "t", ["order:view", "order:place"], 1)
    await db.commit()
    narrowed, _ = await access_tokens.resolve(db, raw)
    assert (
        narrowed.permissions == frozenset({"order:view", "order:place"})
        and narrowed.route_ids == actor.route_ids
    )
    clock.freeze(NOW + timedelta(days=2))
    with pytest.raises(access_tokens.TokenExpiredError):
        await access_tokens.resolve(db, raw)
    clock.freeze(NOW)
    token.revoked_at = NOW
    await db.commit()
    with pytest.raises(access_tokens.TokenInvalidError):
        await access_tokens.resolve(db, raw)
    with pytest.raises(access_tokens.TokenInvalidError):
        await access_tokens.resolve(db, "osk_nope_nope")


# ---------------------------------------------------------------- MCP, in-process client


def principal(world, permissions, token_id=1):
    from dataclasses import replace

    actor = to_current_user(world.orderer)
    return Principal(replace(actor, permissions=frozenset(permissions)), token_id, "tests")


async def test_tool_listing_follows_token_permissions(world, agent_sessions):
    reader = build_server(
        agent_sessions, resolve=lambda ctx: principal(world, {"catalog:view", "order:view"})
    )
    async with Client(reader, raise_exceptions=True) as client:
        names = {t.name for t in (await client.list_tools()).tools}
    assert "list_orders" in names and "search_products" in names
    assert not names & {"create_draft_order", "request_place_order", "save_memory", "build_route_drafts"}

    full = to_current_user(world.orderer).permissions
    placer = build_server(agent_sessions, resolve=lambda ctx: principal(world, full))
    async with Client(placer, raise_exceptions=True) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert "request_place_order" in tools and "create_draft_order" in tools
    assert "save_memory" not in tools and "build_route_drafts" in tools  # memory only in chats
    assert tools["get_order"].annotations.read_only_hint is True
    assert "web app" in tools["request_place_order"].description
    assert not any("confirm" in n and not n.startswith("request") for n in tools)  # nothing that confirms


async def test_calls_use_the_same_tools_scope_and_confirmation(world, db, agent_sessions):
    actor = to_current_user(world.orderer)
    draft = await orders_service.create_draft(
        db, actor, "ui", world.location.id, OPEN_DATE, [{"sku": "WRAP", "quantity": 4}]
    )
    await db.commit()
    server = build_server(agent_sessions, resolve=lambda ctx: principal(world, actor.permissions, token_id=7))
    async with Client(server, raise_exceptions=True) as client:
        got = await client.call_tool("get_order", {"order_number": draft.order_number})
        assert got.is_error is False and got.structured_content["order"]["order_number"] == draft.order_number
        other = await client.call_tool("get_delivery_dates", {"location_code": "LOC-B"})  # another route
        assert other.is_error and other.structured_content["error"]["code"] == "NOT_FOUND"
        placed = await client.call_tool("request_place_order", {"order_number": draft.order_number})
        assert placed.structured_content["status"] == "awaiting_user_confirmation"
        assert (
            "confirm_url" in placed.structured_content and "web app" in placed.structured_content["next_step"]
        )
        edit = await client.call_tool(
            "update_draft_lines",
            {"order_number": draft.order_number, "changes": [{"sku": "WRAP", "quantity": 6}]},
        )
        assert edit.is_error is False
    await db.refresh(draft)
    assert draft.status == "DRAFT"  # MCP can't place
    assert await db.scalar(select(func.count()).select_from(AssistantPendingAction)) == 1
    turns = list(await db.scalars(select(AssistantTurn).where(AssistantTurn.kind == "mcp")))
    assert len(turns) == 4 and {t.status for t in turns} == {"COMPLETED", "FAILED"}
    audit = await db.scalar(select(AuditEvent.details).where(AuditEvent.action == "order.lines_changed"))
    assert audit["client"] == "mcp" and audit["token_id"] == 7


async def test_knowledge_documents_are_resources(world, db, agent_sessions):
    db.add(
        KnowledgeDocument(
            title="Cancellation Policy", file_name="cancel.md", content_hash="x", content="# Cancel\n..."
        )
    )
    await db.commit()
    server = build_server(agent_sessions, resolve=lambda ctx: principal(world, {"assistant:use"}))
    async with Client(server, raise_exceptions=True) as client:
        resources = (await client.list_resources()).resources
        assert [str(r.uri) for r in resources] == ["knowledge://cancel.md"]
        read = await client.read_resource("knowledge://cancel.md")
    assert read.contents[0].text.startswith("# Cancel")


# ---------------------------------------------------------------- MCP over HTTP: bearer PAT


async def test_http_requires_a_valid_token(assistant_app, world, db, agent_sessions):
    app = assistant_app._transport.app
    app.state.mcp.session = agent_sessions
    actor = to_current_user(world.orderer)
    _, raw = await access_tokens.create(db, actor, "http", ["order:view", "catalog:view"], 10)
    await db.commit()
    init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "1"},
        },
    }
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    async with app.state.mcp.manager.run():
        missing = await assistant_app.post("/mcp/", json=init, headers=headers)
        assert missing.status_code == 401 and missing.json()["error"]["code"] == "TOKEN_INVALID"
        wrong = await assistant_app.post(
            "/mcp/", json=init, headers={**headers, "Authorization": "Bearer osk_x_y"}
        )
        assert wrong.status_code == 401
        ok = await assistant_app.post(
            "/mcp/", json=init, headers={**headers, "Authorization": f"Bearer {raw}"}
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["result"]["serverInfo"]["name"] == "ordersense"
        clock.freeze(NOW + timedelta(days=11))
        expired = await assistant_app.post(
            "/mcp/", json=init, headers={**headers, "Authorization": f"Bearer {raw}"}
        )
        assert expired.status_code == 401 and expired.json()["error"]["code"] == "TOKEN_EXPIRED"
    clock.freeze(NOW)
