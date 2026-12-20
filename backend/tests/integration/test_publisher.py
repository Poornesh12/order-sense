import uuid

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.publisher import PublishResult
from app.events.worker import claim_query, process_batch
from app.models import Alert, Order, OutboxEvent
from tests.integration.conftest import NEXT_DATE, auth, login


class FakePublisher:
    """Scripted publisher: `script` is a list of per-call result lists (default: all ok)."""

    def __init__(self, script=None):
        self.script = list(script or [])
        self.calls: list[list[str]] = []

    async def publish(self, events):
        self.calls.append([e.event_type for e in events])
        if self.script:
            results = self.script.pop(0)
            return [PublishResult(r == "ok", None if r == "ok" else r) for r in results]
        return [PublishResult(True)] * len(events)


async def placed_order(client, world, d=None, lines=None):
    tok = await login(client, world.orderer.email)
    body = {
        "delivery_location_id": world.location.id,
        "delivery_date": (d or NEXT_DATE).isoformat(),
        "lines": lines or [{"sku": "WRAP", "quantity": 2}],
    }
    o = (await client.post("/api/v1/orders", headers=auth(tok), json=body)).json()["result"]
    placed = (
        await client.post(f"/api/v1/orders/{o['id']}/place", headers=auth(tok), json={"version": 1})
    ).json()
    return tok, placed["result"]["order"]


async def make_due(db: AsyncSession):
    await db.execute(update(OutboxEvent).values(next_attempt_at=text("now() - interval '1 second'")))
    await db.commit()


async def test_success_marks_published_and_sets_order_published_at(client, world, db):
    _, order = await placed_order(client, world)
    pub = FakePublisher()
    assert await process_batch(db, pub) == 1
    event = await db.scalar(select(OutboxEvent).execution_options(populate_existing=True))
    assert event.status == "PUBLISHED" and event.published_at is not None
    o = await db.scalar(
        select(Order).where(Order.id == uuid.UUID(order["id"])).execution_options(populate_existing=True)
    )
    assert o.published_at is not None
    assert await process_batch(db, pub) == 0  # nothing left


async def test_failure_backs_off_then_fails_with_alert_and_retry_resolves(client, world, db):
    _, order = await placed_order(client, world)
    pub = FakePublisher([["ThrottlingException: slow down"]] * 3)
    assert await process_batch(db, pub, max_attempts=3) == 1
    event = await db.scalar(select(OutboxEvent).execution_options(populate_existing=True))
    assert (event.status, event.attempts) == ("PENDING", 1) and "Throttling" in event.last_error
    assert await process_batch(db, pub, max_attempts=3) == 0  # backoff: not due yet
    for _ in range(2):
        await make_due(db)
        await process_batch(db, pub, max_attempts=3)
    event = await db.scalar(select(OutboxEvent).execution_options(populate_existing=True))
    assert (event.status, event.attempts) == ("FAILED", 3)
    alert = await db.scalar(select(Alert).where(Alert.entity_id == order["id"]))
    assert (
        alert.type == "EVENT_PUBLISH_FAILED" and alert.severity == "high" and alert.route_id == world.route.id
    )

    admin = await login(client, world.admin.email)
    retried = await client.post(f"/api/v1/admin/events/{event.id}/retry", headers=auth(admin))
    assert retried.json()["result"]["status"] == "PENDING"
    assert (
        await client.post(f"/api/v1/admin/events/{event.id}/retry", headers=auth(admin))
    ).status_code == 409
    await process_batch(db, FakePublisher())
    alert = await db.scalar(
        select(Alert).where(Alert.id == alert.id).execution_options(populate_existing=True)
    )
    assert alert.resolved_at is not None
    detail = (await client.get(f"/api/v1/orders/{order['id']}", headers=auth(admin))).json()["result"]
    assert detail["publish_status"] == "PUBLISHED"


async def test_partial_batch_failure(client, world, db):
    from tests.integration.conftest import OPEN_DATE

    await placed_order(client, world, d=OPEN_DATE)
    await placed_order(client, world, d=NEXT_DATE)
    await process_batch(db, FakePublisher([["ok", "InternalFailure: nope"]]))
    statuses = sorted(
        e.status for e in await db.scalars(select(OutboxEvent).execution_options(populate_existing=True))
    )
    assert statuses == ["PENDING", "PUBLISHED"]


async def test_events_for_one_order_publish_in_order(client, world, db):
    tok, order = await placed_order(client, world)
    await client.post(
        f"/api/v1/orders/{order['id']}/cancel",
        headers=auth(tok),
        json={"version": order["version"], "reason": "changed plans"},
    )
    pub = FakePublisher([["Boom: placed failed"]])
    await process_batch(db, pub)
    assert pub.calls == [["OrderPlaced"]]  # the cancel waits behind the unpublished placement
    await make_due(db)
    await process_batch(db, pub)
    await make_due(db)
    await process_batch(db, pub)
    assert pub.calls == [["OrderPlaced"], ["OrderPlaced"], ["OrderCancelled"]]


async def test_admin_events_requires_permission(client, world):
    tok = await login(client, world.orderer.email)
    assert (await client.get("/api/v1/admin/events", headers=auth(tok))).status_code == 403
    admin = await login(client, world.admin.email)
    await placed_order(client, world)
    res = (await client.get("/api/v1/admin/events", headers=auth(admin), params={"status": "PENDING"})).json()
    assert res["result"]["total"] == 1 and res["result"]["counts"]["PENDING"] == 1
    event_id = res["result"]["items"][0]["id"]
    one = (await client.get(f"/api/v1/admin/events/{event_id}", headers=auth(admin))).json()["result"]
    assert one["payload"]["event_id"] == event_id


@pytest.fixture
async def committed_events(engine):
    """Rows committed outside the per-test transaction, so two real connections can see them."""
    ids = [uuid.uuid4() for _ in range(6)]
    async with engine.begin() as conn:
        for i in ids:
            await conn.execute(
                OutboxEvent.__table__.insert().values(
                    id=i,
                    aggregate_id=uuid.uuid4(),
                    event_type="OrderPlaced",
                    payload={},
                    status="PENDING",
                    next_attempt_at=text("now() - interval '1 minute'"),
                )
            )
    yield set(ids)
    async with engine.begin() as conn:
        await conn.execute(OutboxEvent.__table__.delete().where(OutboxEvent.id.in_(ids)))


async def test_two_workers_claim_disjoint_rows(engine, committed_events):
    async with engine.connect() as a, engine.connect() as b:
        ta, tb = await a.begin(), await b.begin()
        rows_a = {r.id for r in (await a.execute(claim_query().limit(3))).all()}
        rows_b = {r.id for r in (await b.execute(claim_query())).all()}
        await ta.rollback()
        await tb.rollback()
    assert len(rows_a) == 3 and rows_a.isdisjoint(rows_b)
    assert rows_a | rows_b == committed_events


@pytest.mark.e2e
async def test_end_to_end_against_localstack(client, world, db):
    """Place via the API, publish with the real EventBridge publisher, read it from the debug queue."""
    import asyncio
    import json

    import boto3

    from app.core.config import get_settings
    from app.events.publisher import EventBridgePublisher

    settings = get_settings()
    if not settings.aws_endpoint_url:
        pytest.skip("needs LocalStack (AWS_ENDPOINT_URL)")
    sqs = boto3.client("sqs", endpoint_url=settings.aws_endpoint_url, region_name=settings.aws_region)
    queue = sqs.get_queue_url(QueueName="ordersense-events-debug")["QueueUrl"]
    sqs.purge_queue(QueueUrl=queue)
    _, order = await placed_order(client, world)
    event = await db.scalar(select(OutboxEvent))
    assert await process_batch(db, EventBridgePublisher()) == 1

    found = None
    for _ in range(10):
        msgs = sqs.receive_message(QueueUrl=queue, MaxNumberOfMessages=10, WaitTimeSeconds=1).get(
            "Messages", []
        )
        for m in msgs:
            body = json.loads(m["Body"])
            if body["detail"]["event_id"] == str(event.id):
                found = body
        if found:
            break
        await asyncio.sleep(0.5)
    assert found, "event not delivered to the debug queue"
    assert found["source"] == "ordersense.orders" and found["detail-type"] == "OrderPlaced"
    assert found["detail"]["order"]["order_number"] == order["order_number"]
    assert found["detail"]["order"]["total_amount"] == "15.00"
