import uuid

import pytest
from sqlalchemy import func, select

from app.events import outbox
from app.models import AuditEvent, Order, OutboxEvent
from tests.integration.conftest import NEXT_DATE, OPEN_DATE, PASSED_DATE, auth, login

ORDERS = "/api/v1/orders"


async def create(client, token, world, d=OPEN_DATE, lines=None):
    res = await client.post(
        ORDERS,
        headers=auth(token),
        json={
            "delivery_location_id": world.location.id,
            "delivery_date": d.isoformat(),
            "lines": lines or [],
        },
    )
    return res


@pytest.fixture
async def tok(client, world):
    return await login(client, world.orderer.email)


async def test_create_draft_with_lines_and_totals(client, world, tok):
    res = await create(
        client, tok, world, lines=[{"sku": "wrap", "quantity": 3}, {"sku": "JUICE", "quantity": 0}]
    )
    assert res.status_code == 201
    o = res.json()["result"]
    assert o["status"] == "DRAFT" and o["version"] == 1 and o["order_number"].startswith("OS-2027-")
    assert [(line["sku"], line["quantity"]) for line in o["lines"]] == [("WRAP", 3)]
    assert o["total_amount"] == "22.50" and o["cutoff_passed"] is False
    assert o["allowed_actions"] == {
        "can_edit": True,
        "can_place": True,
        "can_cancel": False,
        "can_delete": True,
    }
    assert o["publish_status"] == "NOT_APPLICABLE"


async def test_one_active_order_per_location_and_date(client, world, tok):
    first = (await create(client, tok, world)).json()["result"]
    dup = await create(client, tok, world)
    assert dup.status_code == 409 and dup.json()["error"]["details"]["order_id"] == first["id"]


async def test_concurrent_create_race_returns_order_exists(client, world, tok, monkeypatch):
    first = (await create(client, tok, world)).json()["result"]
    from app.crud import orders as orders_crud

    real = orders_crud.active_for
    calls = {"n": 0}

    async def stale_check(db, location_id, d):  # first check misses the row, as in a real race
        calls["n"] += 1
        return None if calls["n"] == 1 else await real(db, location_id, d)

    monkeypatch.setattr(orders_crud, "active_for", stale_check)
    res = await create(client, tok, world)
    assert res.status_code == 409 and res.json()["error"]["code"] == "ORDER_EXISTS"
    assert res.json()["error"]["details"]["order_id"] == first["id"]


@pytest.mark.parametrize(
    ("d", "code", "reason"),
    [
        (PASSED_DATE, "ORDER_CUTOFF_PASSED", None),
        ("2027-03-12", "INVALID_DELIVERY_DATE", "SERVICE_EXCEPTION"),
        ("2027-03-13", "INVALID_DELIVERY_DATE", "NOT_A_DELIVERY_DAY"),
        ("2027-04-30", "INVALID_DELIVERY_DATE", "OUTSIDE_HORIZON"),
        ("2027-03-01", "INVALID_DELIVERY_DATE", "IN_THE_PAST"),
    ],
)
async def test_create_rejects_bad_dates(client, world, tok, d, code, reason):
    res = await client.post(
        ORDERS, headers=auth(tok), json={"delivery_location_id": world.location.id, "delivery_date": str(d)}
    )
    err = res.json()["error"]
    assert err["code"] == code
    if reason:
        assert err["details"]["reason"] == reason


async def test_scope_out_of_route_is_404(client, world, tok):
    res = await client.post(
        ORDERS,
        headers=auth(tok),
        json={"delivery_location_id": world.other_location.id, "delivery_date": OPEN_DATE.isoformat()},
    )
    assert res.status_code == 404
    order = (await create(client, tok, world)).json()["result"]
    outsider = await login(client, world.outsider.email)
    assert (await client.get(f"{ORDERS}/{order['id']}", headers=auth(outsider))).status_code == 404
    put = await client.put(
        f"{ORDERS}/{order['id']}/lines", headers=auth(outsider), json={"version": 1, "lines": []}
    )
    assert put.status_code == 404
    assert (await client.get(f"{ORDERS}/{uuid.uuid4()}", headers=auth(tok))).status_code == 404


async def test_replace_lines_validation_and_version(client, world, tok, db):
    o = (await create(client, tok, world)).json()["result"]
    url = f"{ORDERS}/{o['id']}/lines"
    bad_menu = await client.put(
        url, headers=auth(tok), json={"version": 1, "lines": [{"sku": "GONE", "quantity": 1}]}
    )
    assert bad_menu.json()["error"] == {"code": "PRODUCT_NOT_ON_MENU", "details": {"skus": ["GONE"]}}
    bad_qty = await client.put(
        url, headers=auth(tok), json={"version": 1, "lines": [{"sku": "WRAP", "quantity": 1}]}
    )
    assert bad_qty.json()["error"]["code"] == "INVALID_QUANTITY"
    frac = await client.put(
        url, headers=auth(tok), json={"version": 1, "lines": [{"sku": "JUICE", "quantity": 1.5}]}
    )
    assert frac.json()["error"]["code"] == "INVALID_QUANTITY"
    ok = await client.put(
        url,
        headers=auth(tok),
        json={
            "version": 1,
            "lines": [
                {"sku": "WRAP", "quantity": 4},
                {"product_id": world.products["SALAD"].id, "quantity": 2},
            ],
        },
    )
    body = ok.json()["result"]
    assert body["version"] == 2 and body["total_quantity"] == 6 and body["total_amount"] == "46.50"
    stale = await client.put(url, headers=auth(tok), json={"version": 1, "lines": []})
    assert stale.status_code == 409 and stale.json()["error"]["details"]["current_version"] == 2
    audit = await db.scalar(select(AuditEvent).where(AuditEvent.action == "order.lines_changed"))
    assert {c["sku"]: (c["before"], c["after"]) for c in audit.details["changes"]} == {
        "WRAP": (0, 4),
        "SALAD": (0, 2),
    }


async def test_notes_and_delete(client, world, tok):
    o = (await create(client, tok, world)).json()["result"]
    patched = await client.patch(
        f"{ORDERS}/{o['id']}", headers=auth(tok), json={"version": 1, "notes": "Leave at dock"}
    )
    assert patched.json()["result"]["notes"] == "Leave at dock"
    too_long = await client.patch(
        f"{ORDERS}/{o['id']}", headers=auth(tok), json={"version": 2, "notes": "x" * 501}
    )
    assert too_long.status_code == 400
    assert (await client.delete(f"{ORDERS}/{o['id']}?version=1", headers=auth(tok))).status_code == 409
    assert (await client.delete(f"{ORDERS}/{o['id']}?version=2", headers=auth(tok))).status_code == 200
    assert (await client.get(f"{ORDERS}/{o['id']}", headers=auth(tok))).status_code == 404


async def place(client, tok, oid, version):
    return await client.post(f"{ORDERS}/{oid}/place", headers=auth(tok), json={"version": version})


async def test_place_writes_order_audit_and_outbox_together(client, world, tok, db):
    o = (await create(client, tok, world, lines=[{"sku": "WRAP", "quantity": 3}])).json()["result"]
    res = await place(client, tok, o["id"], 1)
    assert res.status_code == 200
    body = res.json()["result"]
    assert body["order"]["status"] == "PLACED" and body["order"]["publish_status"] == "PENDING"
    assert body["order"]["allowed_actions"]["can_cancel"] is True and body["repriced_lines"] == []
    event = await db.scalar(select(OutboxEvent).where(OutboxEvent.aggregate_id == uuid.UUID(o["id"])))
    assert event.event_type == "OrderPlaced" and event.status == "PENDING"
    assert event.payload["order"]["total_amount"] == "22.50" and event.payload["event_id"] == str(event.id)
    assert event.payload["order"]["placed_by"]["name"] == world.orderer.full_name
    assert await db.scalar(select(func.count()).where(AuditEvent.action == "order.placed")) == 1
    again = await place(client, tok, o["id"], body["order"]["version"])
    assert again.json()["error"]["code"] == "ORDER_NOT_DRAFT"


async def test_failed_placement_writes_nothing(client, world, tok, db, monkeypatch):
    o = (await create(client, tok, world, lines=[{"sku": "WRAP", "quantity": 3}])).json()["result"]

    async def boom(*args, **kwargs):
        raise RuntimeError("outbox down")

    monkeypatch.setattr(outbox, "enqueue", boom)
    res = await place(client, tok, o["id"], 1)
    assert res.status_code == 500
    order = await db.scalar(
        select(Order).where(Order.id == uuid.UUID(o["id"])).execution_options(populate_existing=True)
    )
    assert order.status == "DRAFT" and order.version == 1
    assert await db.scalar(select(func.count()).select_from(OutboxEvent)) == 0
    assert await db.scalar(select(func.count()).where(AuditEvent.action == "order.placed")) == 0


async def test_place_empty_and_event_too_large(client, world, tok, monkeypatch):
    o = (await create(client, tok, world)).json()["result"]
    assert (await place(client, tok, o["id"], 1)).json()["error"]["code"] == "ORDER_EMPTY"
    o2 = (await create(client, tok, world, d=NEXT_DATE, lines=[{"sku": "WRAP", "quantity": 3}])).json()[
        "result"
    ]
    monkeypatch.setattr(outbox, "MAX_DETAIL_BYTES", 100)
    res = await place(client, tok, o2["id"], 1)
    assert res.status_code == 422 and res.json()["error"]["code"] == "EVENT_TOO_LARGE"


async def test_place_reprices(client, world, tok, db):
    o = (await create(client, tok, world, lines=[{"sku": "JUICE", "quantity": 2}])).json()["result"]
    from app.models import MenuItem

    item = await db.scalar(select(MenuItem).where(MenuItem.product_id == world.products["JUICE"].id))
    item.unit_price = 5
    await db.commit()
    body = (await place(client, tok, o["id"], 1)).json()["result"]
    assert body["repriced_lines"] == [
        {"sku": "JUICE", "name": "Juice item", "old_price": "4.00", "new_price": "5.00"}
    ]
    assert body["order"]["total_amount"] == "10.00"


async def test_out_of_scope_user_cannot_place(client, world, tok):
    o = (await create(client, tok, world, lines=[{"sku": "WRAP", "quantity": 2}])).json()["result"]
    outsider = await login(client, world.outsider.email)
    assert (await place(client, outsider, o["id"], 1)).status_code == 404


async def test_cancel_flow_and_reorder(client, world, tok, db):
    o = (await create(client, tok, world, lines=[{"sku": "WRAP", "quantity": 2}])).json()["result"]
    draft_cancel = await client.post(
        f"{ORDERS}/{o['id']}/cancel", headers=auth(tok), json={"version": 1, "reason": "oops"}
    )
    assert draft_cancel.json()["error"]["code"] == "ORDER_NOT_PLACED"
    placed = (await place(client, tok, o["id"], 1)).json()["result"]["order"]
    short = await client.post(
        f"{ORDERS}/{o['id']}/cancel", headers=auth(tok), json={"version": placed["version"], "reason": "x"}
    )
    assert short.status_code == 400
    res = await client.post(
        f"{ORDERS}/{o['id']}/cancel",
        headers=auth(tok),
        json={"version": placed["version"], "reason": "Site closed"},
    )
    body = res.json()["result"]
    assert body["status"] == "CANCELLED" and body["cancel_reason"] == "Site closed"
    events = list(
        await db.scalars(
            select(OutboxEvent)
            .where(OutboxEvent.aggregate_id == uuid.UUID(o["id"]))
            .order_by(OutboxEvent.created_at)
        )
    )
    assert [e.event_type for e in events] == ["OrderPlaced", "OrderCancelled"]
    assert events[1].payload["cancellation"]["reason"] == "Site closed"
    assert (await create(client, tok, world)).status_code == 201  # new order allowed after cancel


async def test_cutoff_blocks_changes(client, world, tok):
    from app.core import time as clock
    from tests.integration.conftest import NOW

    o = (await create(client, tok, world, lines=[{"sku": "WRAP", "quantity": 2}])).json()["result"]
    clock.freeze(NOW.replace(hour=14, minute=1))
    tok = await login(client, world.orderer.email)  # the 10:00 token expired after 15 minutes
    res = await client.put(f"{ORDERS}/{o['id']}/lines", headers=auth(tok), json={"version": 1, "lines": []})
    assert res.json()["error"]["code"] == "ORDER_CUTOFF_PASSED"
    detail = (await client.get(f"{ORDERS}/{o['id']}", headers=auth(tok))).json()["result"]
    assert detail["cutoff_passed"] is True and not any(detail["allowed_actions"].values())
    assert (await place(client, tok, o["id"], 1)).json()["error"]["code"] == "ORDER_CUTOFF_PASSED"


async def test_suggestions_and_apply(client, world, tok, db):
    from datetime import timedelta
    from decimal import Decimal

    from app.models import OrderLine

    # Two past Wednesdays with history: WRAP 4 and 5 -> 4.5 -> 5 ; SALAD 3 and missing -> 1.5 -> 2
    for weeks, lines in [(1, {"WRAP": 4, "SALAD": 3}), (2, {"WRAP": 5})]:
        order = Order(
            id=uuid.uuid4(),
            order_number=f"OS-H-{weeks}",
            delivery_location_id=world.location.id,
            delivery_date=OPEN_DATE - timedelta(weeks=weeks),
            status="PLACED",
            created_by=world.admin.id,
            created_source="system",
            updated_by=world.admin.id,
            version=1,
        )
        db.add(order)
        await db.flush()
        for sku, q in lines.items():
            db.add(
                OrderLine(
                    order_id=order.id,
                    product_id=world.products[sku].id,
                    quantity=q,
                    unit_price=Decimal("1"),
                    line_amount=Decimal(q),
                )
            )
    await db.commit()
    res = await client.get(
        f"/api/v1/delivery-locations/{world.location.id}/suggestions",
        params={"delivery_date": OPEN_DATE.isoformat()},
        headers=auth(tok),
    )
    items = {i["sku"]: i for i in res.json()["result"]["items"]}
    assert (items["WRAP"]["quantity"], items["WRAP"]["basis"]) == (5, "history")
    assert items["SALAD"]["quantity"] == 2 and items["SALAD"]["history"] == [3, 0]
    assert "GONE" not in items
    o = (await create(client, tok, world)).json()["result"]
    applied = (
        await client.post(f"{ORDERS}/{o['id']}/apply-suggestions", headers=auth(tok), json={"version": 1})
    ).json()
    lines = {line["sku"]: (line["quantity"], line["suggested_qty"]) for line in applied["result"]["lines"]}
    assert lines == {"WRAP": (5, 5), "SALAD": (2, 2)}


async def test_copy_from_skips_and_clamps(client, world, tok, db):
    from app.models import MenuItem

    src = (
        await create(
            client, tok, world, lines=[{"sku": "WRAP", "quantity": 15}, {"sku": "JUICE", "quantity": 4}]
        )
    ).json()["result"]
    dst = (await create(client, tok, world, d=NEXT_DATE)).json()["result"]
    juice = await db.scalar(select(MenuItem).where(MenuItem.product_id == world.products["JUICE"].id))
    wrap = await db.scalar(select(MenuItem).where(MenuItem.product_id == world.products["WRAP"].id))
    juice.is_available, wrap.max_qty = False, 10
    await db.commit()
    res = await client.post(
        f"{ORDERS}/{dst['id']}/copy-from",
        headers=auth(tok),
        json={"version": 1, "source_order_id": src["id"]},
    )
    body = res.json()["result"]
    assert [(line["sku"], line["quantity"]) for line in body["order"]["lines"]] == [("WRAP", 10)]
    assert body["skipped"][0]["sku"] == "JUICE" and body["adjusted"][0] == {
        "sku": "WRAP",
        "name": "Wrap item",
        "from": 15,
        "to": 10,
    }
    other = await client.post(
        f"{ORDERS}/{dst['id']}/copy-from",
        headers=auth(tok),
        json={"version": 2, "source_order_id": str(uuid.uuid4())},
    )
    assert other.status_code == 404


async def test_list_filters_and_timeline(client, world, tok):
    a = (await create(client, tok, world, lines=[{"sku": "WRAP", "quantity": 2}])).json()["result"]
    await create(client, tok, world, d=NEXT_DATE)
    await place(client, tok, a["id"], 1)
    lst = (await client.get(ORDERS, headers=auth(tok), params={"status": "PLACED"})).json()["result"]
    assert lst["total"] == 1 and lst["items"][0]["id"] == a["id"]
    by_q = (await client.get(ORDERS, headers=auth(tok), params={"q": "Location A"})).json()["result"]
    assert by_q["total"] == 2
    outsider = await login(client, world.outsider.email)
    assert (await client.get(ORDERS, headers=auth(outsider))).json()["result"]["total"] == 0
    tl = (await client.get(f"{ORDERS}/{a['id']}/timeline", headers=auth(tok))).json()["result"]
    assert [t["kind"] for t in tl] == ["order.created", "order.placed"]
    assert tl[0]["user"] == world.orderer.full_name and tl[0]["source"] == "ui"


async def test_delivery_dates_endpoint(client, world, tok):
    o = (await create(client, tok, world)).json()["result"]
    res = (
        await client.get(f"/api/v1/delivery-locations/{world.location.id}/delivery-dates", headers=auth(tok))
    ).json()
    dates = {d["delivery_date"]: d for d in res["result"]}
    assert "2027-03-12" not in dates and "2027-03-13" not in dates  # exception, Saturday
    assert dates["2027-03-09"]["cutoff_passed"] is True
    assert dates["2027-03-10"]["cutoff_at"] == "2027-03-09T14:00:00-05:00"
    assert dates["2027-03-10"]["order"]["id"] == o["id"]


async def test_menu_search(client, world, tok):
    url = f"/api/v1/delivery-locations/{world.location.id}/menu"
    full = (await client.get(url, headers=auth(tok))).json()["result"]
    assert full["categories"] == ["Drinks", "Salads", "Wraps"] and len(full["items"]) == 4
    typo = (await client.get(url, headers=auth(tok), params={"q": "salda"})).json()["result"]
    assert [i["sku"] for i in typo["items"]][:1] == ["SALAD"]
    by_cat = (await client.get(url, headers=auth(tok), params={"category": "Drinks"})).json()["result"]
    assert {i["sku"] for i in by_cat["items"]} == {"JUICE", "GONE"}


async def test_product_unavailable_on_date_is_rejected_on_that_date_only(client, world, tok, db):
    """Spec 05: production marks WRAP unavailable on OPEN_DATE; other dates are unaffected."""
    from app.models import ProductUnavailability

    db.add(
        ProductUnavailability(
            product_id=world.products["WRAP"].id, from_date=OPEN_DATE, to_date=OPEN_DATE, reason="oven repair"
        )
    )
    await db.commit()
    res = await create(client, tok, world, lines=[{"sku": "WRAP", "quantity": 3}])
    assert res.status_code == 422
    err = res.json()["error"]
    assert err["code"] == "PRODUCT_UNAVAILABLE_ON_DATE" and err["details"]["products"][0]["sku"] == "WRAP"
    assert (
        await create(client, tok, world, d=NEXT_DATE, lines=[{"sku": "WRAP", "quantity": 3}])
    ).status_code == 201
    # Suggestions for the unavailable date skip it instead of failing.
    draft = (await create(client, tok, world)).json()["result"]
    res = await client.post(
        f"{ORDERS}/{draft['id']}/apply-suggestions", headers=auth(tok), json={"version": draft["version"]}
    )
    assert res.status_code == 200 and "WRAP" not in [line["sku"] for line in res.json()["result"]["lines"]]
