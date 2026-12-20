from app.services import alerts
from tests.integration.conftest import NEXT_DATE, OPEN_DATE, auth, login


async def test_missing_orders_default_date_and_drafts(client, world):
    tok = await login(client, world.orderer.email)
    res = (await client.get("/api/v1/insights/missing-orders", headers=auth(tok))).json()["result"]
    # Today's (9 Mar) cutoff passed, so the default is the next open delivery date.
    assert res["delivery_date"] == OPEN_DATE.isoformat()
    assert [i["delivery_location"]["code"] for i in res["items"]] == ["LOC-A"]  # LOC-B is out of scope
    assert res["items"][0]["draft"] is None and res["items"][0]["seconds_left"] == 4 * 3600

    o = (
        await client.post(
            "/api/v1/orders",
            headers=auth(tok),
            json={
                "delivery_location_id": world.location.id,
                "delivery_date": OPEN_DATE.isoformat(),
                "lines": [{"sku": "WRAP", "quantity": 2}],
            },
        )
    ).json()["result"]
    res = (await client.get("/api/v1/insights/missing-orders", headers=auth(tok))).json()["result"]
    assert res["items"][0]["draft"]["order_number"] == o["order_number"]
    await client.post(f"/api/v1/orders/{o['id']}/place", headers=auth(tok), json={"version": 1})
    res = (
        await client.get(
            "/api/v1/insights/missing-orders",
            headers=auth(tok),
            params={"delivery_date": OPEN_DATE.isoformat()},
        )
    ).json()["result"]
    assert res["items"] == []
    # 12 March has a service exception for LOC-A
    res = (
        await client.get(
            "/api/v1/insights/missing-orders", headers=auth(tok), params={"delivery_date": "2027-03-12"}
        )
    ).json()["result"]
    assert res["items"] == []


async def test_summary_requires_insights_and_is_scoped(client, world):
    orderer = await login(client, world.orderer.email)
    params = {"start": "2027-03-01", "end": "2027-03-31"}
    assert (
        await client.get("/api/v1/insights/summary", headers=auth(orderer), params=params)
    ).status_code == 403
    for d, qty in [(OPEN_DATE, 3), (NEXT_DATE, 2)]:
        o = (
            await client.post(
                "/api/v1/orders",
                headers=auth(orderer),
                json={
                    "delivery_location_id": world.location.id,
                    "delivery_date": d.isoformat(),
                    "lines": [{"sku": "WRAP", "quantity": qty}],
                },
            )
        ).json()["result"]
        await client.post(f"/api/v1/orders/{o['id']}/place", headers=auth(orderer), json={"version": 1})
    manager = await login(client, world.manager.email)
    res = (await client.get("/api/v1/insights/summary", headers=auth(manager), params=params)).json()[
        "result"
    ]
    assert res["by_status"] == [{"status": "PLACED", "orders": 2, "amount": "37.50"}]
    assert res["by_route"][0]["code"] == world.route.code and len(res["by_day"]) == 2
    assert res["top_products"][0] == {"sku": "WRAP", "name": "Wrap item", "quantity": 5, "amount": "37.50"}
    bad = await client.get(
        "/api/v1/insights/summary", headers=auth(manager), params={"start": "2027-03-10", "end": "2027-03-01"}
    )
    assert bad.status_code == 400


async def test_alerts_scoped_resolve_and_deduplicated(client, world, db):
    for route_id, entity in [(world.route.id, "o-1"), (world.route.id, "o-1"), (world.other_route.id, "o-2")]:
        await alerts.raise_alert(
            db,
            type="EVENT_PUBLISH_FAILED",
            severity="high",
            title="t",
            message="m",
            entity_type="order",
            entity_id=entity,
            route_id=route_id,
        )
    await db.commit()
    tok = await login(client, world.orderer.email)
    items = (await client.get("/api/v1/alerts", headers=auth(tok))).json()["result"]["items"]
    assert [a["entity_id"] for a in items] == ["o-1"]  # deduplicated, other route hidden
    admin = await login(client, world.admin.email)
    assert (await client.get("/api/v1/alerts", headers=auth(admin))).json()["result"]["total"] == 2
    other_id = next(
        a["id"]
        for a in (await client.get("/api/v1/alerts", headers=auth(admin))).json()["result"]["items"]
        if a["entity_id"] == "o-2"
    )
    assert (await client.post(f"/api/v1/alerts/{other_id}/resolve", headers=auth(tok))).status_code == 404
    res = await client.post(
        f"/api/v1/alerts/{items[0]['id']}/resolve", headers=auth(tok), json={"note": "Fixed"}
    )
    assert res.json()["result"]["resolved_at"] and res.json()["result"]["resolution_note"] == "Fixed"
    assert (await client.get("/api/v1/alerts", headers=auth(tok))).json()["result"]["total"] == 0
    assert (await client.get("/api/v1/alerts", headers=auth(tok), params={"include_resolved": True})).json()[
        "result"
    ]["total"] == 1


async def test_locations_list_filters(client, world):
    tok = await login(client, world.orderer.email)
    res = (await client.get("/api/v1/delivery-locations", headers=auth(tok))).json()["result"]
    assert [i["code"] for i in res["items"]] == ["LOC-A"]
    sat = (
        await client.get(
            "/api/v1/delivery-locations", headers=auth(tok), params={"delivers_on": "2027-03-13"}
        )
    ).json()
    assert sat["result"]["items"] == []
    exc = (
        await client.get(
            "/api/v1/delivery-locations", headers=auth(tok), params={"delivers_on": "2027-03-12"}
        )
    ).json()
    assert exc["result"]["items"] == []
    assert (
        await client.get(f"/api/v1/delivery-locations/{world.other_location.id}", headers=auth(tok))
    ).status_code == 404
