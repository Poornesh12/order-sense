"""Spec 05, task 5: proposals (UPDATE_DRAFT) and notifications."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.agent import tools as registry
from app.agent.tools.policy import autopilot_policy
from app.crud.users import to_current_user
from app.models import AssistantPendingAction, Notification
from app.services import notifications
from app.services import orders as orders_service
from tests.integration.agent_fixtures import agent_sessions, assistant_app, embedder, llm  # noqa: F401
from tests.integration.conftest import NOW, OPEN_DATE, auth, login
from tests.integration.test_subagents_batch import parent_context

A = "/api/v1"


@pytest.fixture
async def setup(world, db, agent_sessions, assistant_app):
    actor = to_current_user(world.orderer)
    draft = await orders_service.create_draft(
        db,
        actor,
        "ui",
        world.location.id,
        OPEN_DATE,
        [{"sku": "WRAP", "quantity": 4}, {"sku": "JUICE", "quantity": 2}],
    )
    ctx = await parent_context(agent_sessions, db, world.orderer, None)
    tok = await login(assistant_app, world.orderer.email)
    return draft, ctx, tok


async def propose(ctx, number, changes, rationale="Juice is unavailable tomorrow; salad instead."):
    return await registry.execute(
        registry.REGISTRY["propose_draft_update"],
        ctx,
        {"order_number": number, "changes": changes, "rationale": rationale},
    )


async def test_proposal_diff_apply_and_listing(setup, assistant_app, db):
    draft, ctx, tok = setup
    out = await propose(
        ctx, draft.order_number, [{"sku": "JUICE", "quantity": 0}, {"sku": "SALAD", "quantity": 3}]
    )
    assert out.result["ok"] and out.result["manual"] is False
    assert {(d["sku"], d["from"], d["to"]) for d in out.result["diff"]} == {("JUICE", 2, 0), ("SALAD", 0, 3)}
    await db.refresh(draft)
    assert {line.product.sku for line in draft.lines} == {"WRAP", "JUICE"}  # nothing changed yet

    listed = (await assistant_app.get(f"{A}/orders/{draft.id}/proposals", headers=auth(tok))).json()["result"]
    (p,) = listed["items"]
    assert p["action_type"] == "UPDATE_DRAFT" and p["summary"]["rationale"].startswith("Juice")
    assert p["expires_at"].startswith("2027-03-09T19:00")  # the order's cutoff (14:00 New York)

    res = await assistant_app.post(f"{A}/assistant/actions/{p['id']}/confirm", headers=auth(tok))
    assert res.status_code == 200 and res.json()["result"]["status"] == "CONFIRMED"
    await db.refresh(draft)
    assert {line.product.sku: line.quantity for line in draft.lines} == {"WRAP": 4, "SALAD": 3}
    assert (await assistant_app.get(f"{A}/orders/{draft.id}/proposals", headers=auth(tok))).json()["result"][
        "items"
    ] == []


async def test_stale_and_expired_proposals(setup, assistant_app, db, world):
    draft, ctx, tok = setup
    await propose(ctx, draft.order_number, [{"sku": "WRAP", "quantity": 8}])
    action = await db.scalar(
        select(AssistantPendingAction).where(AssistantPendingAction.action_type == "UPDATE_DRAFT")
    )
    await orders_service.replace_lines(
        db, to_current_user(world.orderer), "ui", draft.id, draft.version, [{"sku": "WRAP", "quantity": 5}]
    )
    res = await assistant_app.post(f"{A}/assistant/actions/{action.id}/confirm", headers=auth(tok))
    assert res.status_code == 409 and res.json()["error"]["code"] == "ACTION_STALE"

    await propose(ctx, draft.order_number, [{"sku": "WRAP", "quantity": 6}])
    second = await db.scalar(
        select(AssistantPendingAction)
        .where(AssistantPendingAction.status == "PENDING")
        .order_by(AssistantPendingAction.created_at.desc())
    )
    second.expires_at = NOW - timedelta(minutes=1)  # as if the 14:00 cutoff had passed
    await db.commit()
    res = await assistant_app.post(f"{A}/assistant/actions/{second.id}/confirm", headers=auth(tok))
    assert res.status_code == 410 and res.json()["error"]["code"] == "ACTION_EXPIRED"


async def test_invalid_proposal_and_placed_order_is_advice_only(setup, assistant_app, db, world):
    draft, ctx, tok = setup
    bad = await propose(ctx, draft.order_number, [{"sku": "GONE", "quantity": 3}])
    assert bad.result["error"]["code"] == "PRODUCT_NOT_ON_MENU"  # validated now, not at apply time
    actor = to_current_user(world.orderer)
    placed, _ = await orders_service.place(db, actor, "ui", draft.id, draft.version)
    out = await propose(ctx, placed.order_number, [{"sku": "JUICE", "quantity": 0}])
    assert out.result["ok"] and out.result["manual"] is True
    action = await db.scalar(
        select(AssistantPendingAction).where(AssistantPendingAction.action_type == "UPDATE_DRAFT")
    )
    res = await assistant_app.post(f"{A}/assistant/actions/{action.id}/confirm", headers=auth(tok))
    assert res.status_code == 409 and res.json()["error"]["code"] == "ORDER_NOT_DRAFT"
    await db.refresh(placed)
    assert placed.status == "PLACED"  # never cancelled or changed


async def test_autopilot_may_propose_but_not_edit_a_persons_draft(setup, db, agent_sessions, world):
    draft, _, _ = setup
    ctx = await parent_context(agent_sessions, db, world.orderer, None, policy=autopilot_policy())
    ctx = type(ctx)(**{**ctx.__dict__, "trigger": "autopilot"})
    edit = await registry.execute(
        registry.REGISTRY["update_draft_lines"],
        ctx,
        {"order_number": draft.order_number, "changes": [{"sku": "WRAP", "quantity": 9}]},
    )
    assert edit.result["error"]["code"] == "POLICY_DENIED"
    out = await propose(ctx, draft.order_number, [{"sku": "WRAP", "quantity": 9}])
    assert out.result["ok"]
    action = await db.scalar(
        select(AssistantPendingAction).where(AssistantPendingAction.action_type == "UPDATE_DRAFT")
    )
    assert action.created_by_trigger == "autopilot"


async def test_notifications(assistant_app, world, db):
    tok = await login(assistant_app, world.orderer.email)
    other = await login(assistant_app, world.manager.email)
    first = await notifications.create(
        db, world.orderer.id, "autopilot.drafts_ready", "3 drafts ready", link="/x"
    )
    await notifications.create(db, world.orderer.id, "reminder", "Cutoff soon", dedupe_key="r-1")
    assert (
        await notifications.create(db, world.orderer.id, "reminder", "Cutoff soon", dedupe_key="r-1") is None
    )
    await notifications.create(db, world.manager.id, "x", "Not yours")
    await db.commit()
    res = (await assistant_app.get(f"{A}/notifications", headers=auth(tok))).json()["result"]
    assert res["unread"] == 2 and res["total"] == 2
    assert (
        await assistant_app.post(f"{A}/notifications/{first}/read", headers=auth(other))
    ).status_code == 404
    await assistant_app.post(f"{A}/notifications/{first}/read", headers=auth(tok))
    res = (await assistant_app.get(f"{A}/notifications", headers=auth(tok))).json()["result"]
    assert res["unread"] == 1 and res["items"][0]["title"] == "Cutoff soon"  # unread first
    marked = (await assistant_app.post(f"{A}/notifications/read-all", headers=auth(tok))).json()["result"]
    assert marked == {"marked": 1}
    assert (
        await db.scalar(select(Notification).where(Notification.user_id == world.manager.id))
    ).read_at is None
