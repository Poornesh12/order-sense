"""Spec 05, task 6: Autopilot delegation, runs, scheduler idempotency, advisory lock, reminders."""

import re
from datetime import timedelta

from sqlalchemy import func, select

from app.agent import autopilot
from app.agent.autopilot import scheduler
from app.agent.providers import LLMResponse
from app.agent.providers.fakes import ScriptedLLMClient, call, reply
from app.core.config import get_settings
from app.crud.users import to_current_user
from app.models import (
    AssistantConversation,
    AssistantPendingAction,
    AuditEvent,
    AutopilotDelegation,
    Notification,
    Order,
)
from app.services import orders as orders_service
from tests.integration.agent_fixtures import agent_sessions, assistant_app, embedder, llm  # noqa: F401
from tests.integration.conftest import NOW, OPEN_DATE, auth, login
from tests.integration.test_subagents_batch import OK_REVIEW, route12  # noqa: F401

ME = "/api/v1/me/autopilot"


class AutopilotLLM(ScriptedLLMClient):
    """Follows the scheduler's task: build_route_drafts → request_place_orders → summary.
    Reviewer sub-agents answer OK."""

    def __init__(self):
        super().__init__(model="scripted")

    async def generate(self, system, messages, tools):
        self.requests.append({"system": system, "messages": list(messages), "tools": [t.name for t in tools]})
        if system.startswith("You review ONE draft"):
            return LLMResponse(OK_REVIEW, [], None, 40, 8, "scripted")
        last = messages[-1]
        if last.role == "user":
            task = last.text
            route = re.search(r"route ([A-Z0-9-]+)", task).group(1)
            date = re.search(r"deliver on (\d{4}-\d{2}-\d{2})", task).group(1)
            codes = re.search(r"Locations: ([^(]+)\(", task).group(1).strip().split(", ")
            args = {"route_code": route, "delivery_date": date, "location_codes": codes}
            return call(("build_route_drafts", args))
        if last.tool_name == "build_route_drafts":
            return call(("request_place_orders", {"order_numbers": last.tool_result["ready_to_place"]}))
        return reply("Drafts are ready; please review and confirm the card before 14:00.")


async def delegate(db, user, routes, triggers=("CUTOFF_APPROACHING",), lead=6):
    db.add(
        AutopilotDelegation(
            user_id=user.id, route_ids=[r.id for r in routes], triggers=list(triggers), lead_hours=lead
        )
    )
    await db.commit()


# ---------------------------------------------------------------- settings API


async def test_delegation_api_audit_and_kill_switch(assistant_app, world, db, monkeypatch):
    tok = await login(assistant_app, world.orderer.email)
    got = (await assistant_app.get(ME, headers=auth(tok))).json()["result"]
    assert got["enabled"] is False and [r["code"] for r in got["available_routes"]] == ["W-001"]
    body = {"route_codes": ["W-001"], "triggers": ["CUTOFF_APPROACHING"], "lead_hours": 4}
    res = (await assistant_app.put(ME, headers=auth(tok), json=body)).json()["result"]
    assert res["enabled"] and res["route_codes"] == ["W-001"] and res["lead_hours"] == 4
    bad = await assistant_app.put(ME, headers=auth(tok), json={**body, "route_codes": ["W-002"]})
    assert bad.status_code == 400  # not the user's route
    await assistant_app.put(ME, headers=auth(tok), json={**body, "lead_hours": 12})
    rows = list(await db.scalars(select(AutopilotDelegation).order_by(AutopilotDelegation.id)))
    assert [r.revoked_at is None for r in rows] == [False, True]  # history kept, one active
    assert (await assistant_app.delete(ME, headers=auth(tok))).json()["result"]["enabled"] is False
    actions = list(await db.scalars(select(AuditEvent.action).where(AuditEvent.action.like("autopilot.%"))))
    assert actions == ["autopilot.enabled", "autopilot.changed", "autopilot.disabled"]
    monkeypatch.setattr(get_settings(), "autopilot_enabled", False)
    off = await assistant_app.put(ME, headers=auth(tok), json=body)
    assert off.status_code == 409 and off.json()["error"]["code"] == "AUTOPILOT_DISABLED"
    manager = await login(assistant_app, world.outsider.email)
    assert (await assistant_app.get(ME, headers=auth(manager))).status_code == 200


# ---------------------------------------------------------------- scheduled runs


async def test_scan_prepares_drafts_and_one_card_only(world, db, route12, agent_sessions, connection):
    actor = to_current_user(world.orderer)
    person = await orders_service.create_draft(
        db, actor, "ui", route12[1].id, OPEN_DATE, [{"sku": "SALAD", "quantity": 3}]
    )
    await delegate(db, world.orderer, [world.route])
    llm = AutopilotLLM()
    result = await scheduler.tick(agent_sessions, connection, llm, None)
    # Wed: 11 open locations (cutoff Tue 14:00). Thu: LOC-11 (cutoff two days before, also Tue 14:00).
    assert [r.status for r in result.runs] == ["ran", "ran"]
    run = result.runs[0]

    conv = await db.get(AssistantConversation, run.conversation_id)
    assert conv.kind == "autopilot" and conv.title.startswith("Autopilot · W-001")
    task = llm.requests[0]["messages"][0].text
    assert "LOC-11" not in task  # its cutoff already passed
    assert (
        "build_route_drafts" in llm.requests[0]["tools"]
        and "request_cancel_order" not in llm.requests[0]["tools"]
    )

    drafts = list(
        await db.scalars(select(Order).where(Order.created_by_autopilot, Order.delivery_date == OPEN_DATE))
    )
    assert len(drafts) == 10  # 11 open locations minus the person's draft
    await db.refresh(person)
    assert [(line.product.sku, line.quantity) for line in person.lines] == [("SALAD", 3)]  # untouched
    assert await db.scalar(select(func.count()).select_from(Order).where(Order.status == "PLACED")) == 0
    card = await db.scalar(
        select(AssistantPendingAction).where(AssistantPendingAction.conversation_id == conv.id)
    )
    assert card.action_type == "PLACE_ORDERS" and card.created_by_trigger == "autopilot"
    assert len(card.items) == 10 and card.expires_at == min(orders_service.cutoff_of(d) for d in drafts)
    note = await db.scalar(select(Notification).where(Notification.link == f"/?assistant={conv.id}"))
    assert note.user_id == world.orderer.id and note.link == f"/?assistant={conv.id}"
    assert note.title.startswith("11 drafts ready for W-001, cutoff 14:00")
    created = await db.scalars(
        select(AuditEvent.details).where(
            AuditEvent.action == "order.created", AuditEvent.source == "assistant"
        )
    )
    assert {d.get("trigger") for d in created} == {"autopilot"}  # every Autopilot change is marked

    again = await scheduler.tick(agent_sessions, connection, llm, None)
    assert [r.status for r in again.runs] == ["duplicate", "duplicate"]  # same user, dates and locations
    assert await db.scalar(select(func.count()).select_from(AssistantPendingAction)) == 2


async def test_runs_re_resolve_scope_and_activity(world, db, agent_sessions, connection):
    await delegate(db, world.orderer, [world.route, world.other_route])  # W-002 isn't the orderer's
    actor, _ = await autopilot.delegated_actor(db, world.orderer.id, "CUTOFF_APPROACHING")
    assert actor.route_ids == frozenset({world.route.id})

    user = await db.get(type(world.orderer), world.orderer.id)
    user.routes = []  # the route was taken away after delegating
    await db.commit()
    actor, reason = await autopilot.delegated_actor(db, world.orderer.id, "CUTOFF_APPROACHING")
    assert actor is None and reason == "no delegated route is still in scope"
    outcome = await autopilot.run(
        agent_sessions, ScriptedLLMClient(), None, world.orderer.id, "CUTOFF_APPROACHING", "x", "t", "k1"
    )
    assert outcome.status == "skipped"
    user.is_active = False
    await db.commit()
    assert (await autopilot.delegated_actor(db, world.orderer.id, "CUTOFF_APPROACHING"))[1] == "user inactive"
    skipped = await db.scalar(
        select(func.count()).select_from(AuditEvent).where(AuditEvent.action == "autopilot.skipped")
    )
    assert skipped == 1


async def test_kill_switch_and_no_delegation(world, db, agent_sessions, connection, monkeypatch):
    await delegate(db, world.orderer, [world.route], triggers=("PRODUCT_UNAVAILABLE",))
    assert (
        await scheduler.tick(agent_sessions, connection, AutopilotLLM(), None)
    ).runs == []  # other trigger
    monkeypatch.setattr(get_settings(), "autopilot_enabled", False)
    outcome = await autopilot.run(
        agent_sessions, AutopilotLLM(), None, world.orderer.id, "PRODUCT_UNAVAILABLE", "x", "t", "k"
    )
    assert outcome.status == "disabled"


async def test_advisory_lock_lets_one_scanner_in(engine):
    async with engine.connect() as a, engine.connect() as b:
        assert await scheduler.try_scan_lock(a) is True
        assert await scheduler.try_scan_lock(b) is False
        await scheduler.release_scan_lock(a)
        assert await scheduler.try_scan_lock(b) is True
        await scheduler.release_scan_lock(b)


async def test_reminder_once_before_cutoff(world, db, agent_sessions):
    conv = AssistantConversation(user_id=world.orderer.id, title="Autopilot", kind="autopilot")
    db.add(conv)
    await db.flush()
    db.add(
        AssistantPendingAction(
            conversation_id=conv.id,
            user_id=world.orderer.id,
            action_type="PLACE_ORDERS",
            items=[],
            summary={"count": 3},
            status="PENDING",
            created_by_trigger="autopilot",
            expires_at=NOW + timedelta(minutes=20),
        )
    )
    await db.commit()
    assert await scheduler.send_reminders(agent_sessions) == 1
    assert await scheduler.send_reminders(agent_sessions) == 0  # once
    note = await db.scalar(select(Notification))
    assert note.type == "autopilot.reminder" and "3 orders still waiting" in note.title
