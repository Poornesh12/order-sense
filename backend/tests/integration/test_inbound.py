"""Spec 05, task 7: inbound ProductAvailabilityChanged events."""

import json
import re
import uuid

import pytest
from sqlalchemy import func, select

from app.agent.providers.fakes import ScriptedLLMClient, call, reply
from app.crud.users import to_current_user
from app.events.inbound import consumer
from app.models import (
    Alert,
    AssistantPendingAction,
    AutopilotDelegation,
    InboundEvent,
    Notification,
    ProductUnavailability,
)
from app.services import orders as orders_service
from tests.integration.agent_fixtures import agent_sessions, assistant_app, embedder, llm  # noqa: F401
from tests.integration.conftest import NEXT_DATE, OPEN_DATE, auth, login


def envelope(
    detail: dict, event_id: str | None = None, detail_type: str = "ProductAvailabilityChanged"
) -> str:
    return json.dumps(
        {
            "id": event_id or str(uuid.uuid4()),
            "source": "ordersense.production",
            "detail-type": detail_type,
            "detail": detail,
        }
    )


WRAP_OUT = {
    "sku": "WRAP",
    "unavailable_from": OPEN_DATE.isoformat(),
    "unavailable_to": NEXT_DATE.isoformat(),
    "reason": "Oven repair",
}


class SubstituteLLM(ScriptedLLMClient):
    """Proposes SALAD instead of WRAP for every order listed in the task, then summarises."""

    async def generate(self, system, messages, tools):
        self.requests.append({"system": system, "messages": list(messages), "tools": [t.name for t in tools]})
        if messages[-1].role == "user":
            numbers = re.findall(r"- (OS-\d{4}-\d{6})", messages[-1].text)
            return call(
                *[
                    (
                        "propose_draft_update",
                        {
                            "order_number": n,
                            "changes": [{"sku": "WRAP", "quantity": 0}, {"sku": "SALAD", "quantity": 4}],
                            "rationale": "Wraps can't be made; salad is the closest item on this menu.",
                        },
                    )
                    for n in numbers
                ]
            )
        return reply("Proposed salads instead of wraps.")


async def test_store_dedupes_and_rejects(world, db, agent_sessions):
    raw = envelope(WRAP_OUT, event_id="5f0b4f3e-0000-4000-8000-000000000001")
    first = await consumer.store(agent_sessions, raw)
    second = await consumer.store(agent_sessions, raw)
    assert first[1] == "RECEIVED" and second == (first[0], "DUPLICATE")

    bad = [
        "not json",
        envelope({"sku": "WRAP"}),  # missing dates
        envelope({**WRAP_OUT, "unavailable_to": "2027-03-01"}),  # to before from
        envelope(WRAP_OUT, detail_type="SomethingElse"),
    ]
    statuses = [(await consumer.store(agent_sessions, raw))[1] for raw in bad]
    assert statuses == ["REJECTED"] * 4
    rows = list(await db.scalars(select(InboundEvent).where(InboundEvent.status == "REJECTED")))
    assert len(rows) == 4 and all(r.error for r in rows)
    assert (
        await db.scalar(select(func.count()).select_from(Alert).where(Alert.type == "INBOUND_EVENT_REJECTED"))
        == 4
    )


async def test_unavailable_product_proposals_and_notifications(world, db, agent_sessions, make_user):
    orderer = to_current_user(world.orderer)
    draft = await orders_service.create_draft(
        db, orderer, "ui", world.location.id, OPEN_DATE, [{"sku": "WRAP", "quantity": 4}]
    )
    placed = await orders_service.create_draft(
        db, orderer, "ui", world.location.id, NEXT_DATE, [{"sku": "WRAP", "quantity": 6}]
    )
    placed, _ = await orders_service.place(db, orderer, "ui", placed.id, placed.version)
    # Someone without Autopilot on another route gets a plain notification.
    outsider = to_current_user(world.outsider)
    theirs = await orders_service.create_draft(
        db, outsider, "ui", world.other_location.id, OPEN_DATE, [{"sku": "WRAP", "quantity": 2}]
    )
    db.add(
        AutopilotDelegation(
            user_id=world.orderer.id,
            route_ids=[world.route.id],
            triggers=["PRODUCT_UNAVAILABLE"],
            lead_hours=3,
        )
    )
    await db.commit()

    llm = SubstituteLLM()
    status = await consumer.handle_message(agent_sessions, envelope(WRAP_OUT), llm, None)
    assert status == "PROCESSED"
    assert await db.scalar(select(func.count()).select_from(ProductUnavailability)) == 1
    assert (
        "propose_draft_update" in llm.requests[0]["tools"]
        and "update_draft_lines" not in llm.requests[0]["tools"]
    )

    proposals = {
        p.summary["order_number"]: p
        for p in await db.scalars(
            select(AssistantPendingAction).where(AssistantPendingAction.action_type == "UPDATE_DRAFT")
        )
    }
    assert set(proposals) == {draft.order_number, placed.order_number}
    assert proposals[placed.order_number].summary["manual"] is True  # placed: a person must cancel/re-place
    assert proposals[draft.order_number].created_by_trigger == "autopilot"
    await db.refresh(draft)
    await db.refresh(placed)
    assert [line.product.sku for line in draft.lines] == [
        "WRAP"
    ] and placed.status == "PLACED"  # nothing changed

    notes = {n.user_id: n for n in await db.scalars(select(Notification))}
    assert notes[world.orderer.id].type == "autopilot.proposals_ready"
    assert (
        notes[world.outsider.id].type == "product.unavailable"
        and theirs.order_number in notes[world.outsider.id].body
    )


async def test_handler_failure_alert_and_retry(world, db, agent_sessions, assistant_app):
    status = await consumer.handle_message(agent_sessions, envelope({**WRAP_OUT, "sku": "NOPE"}), None, None)
    assert status == "FAILED"
    event = await db.scalar(select(InboundEvent).where(InboundEvent.status == "FAILED"))
    assert "unknown SKU" in event.error
    assert (
        await db.scalar(select(func.count()).select_from(Alert).where(Alert.type == "INBOUND_EVENT_FAILED"))
        == 1
    )
    tok = await login(assistant_app, world.admin.email)
    listed = (await assistant_app.get("/api/v1/admin/inbound-events?status=FAILED", headers=auth(tok))).json()
    assert listed["result"]["total"] == 1
    retried = await assistant_app.post(f"/api/v1/admin/inbound-events/{event.id}/retry", headers=auth(tok))
    assert retried.status_code == 200 and retried.json()["result"]["status"] == "FAILED"  # still unknown
    ok_event = (await consumer.store(agent_sessions, envelope(WRAP_OUT)))[0]
    again = await assistant_app.post(f"/api/v1/admin/inbound-events/{ok_event}/retry", headers=auth(tok))
    assert again.status_code == 409


@pytest.mark.e2e
async def test_end_to_end_through_localstack(world, db, agent_sessions):
    from app.cli import publish_test_event

    publish_test_event("SALAD", OPEN_DATE.isoformat(), OPEN_DATE.isoformat(), "e2e")
    for _ in range(5):
        await consumer.poll_once(agent_sessions, None, None, wait_s=2)
        stored = [e for e in await db.scalars(select(InboundEvent)) if e.payload.get("reason") == "e2e"]
        if stored:
            break
    assert stored and stored[0].status == "PROCESSED"
