from sqlalchemy import select

from app.models import AuditEvent
from tests.integration.conftest import PASSWORD, auth, login

ADMIN = "/api/v1/admin/users"


async def test_routes_are_scoped(client, make_user, make_route):
    r1, r2 = await make_route(), await make_route()
    orderer = await make_user("orderer", [r1])
    admin = await make_user("admin")
    tok = await login(client, orderer.email)
    codes = [
        r["code"] for r in (await client.get("/api/v1/routes", headers=auth(tok))).json()["result"]["items"]
    ]
    assert codes == [r1.code]
    assert (await client.get(f"/api/v1/routes/{r1.id}", headers=auth(tok))).status_code == 200
    res = await client.get(f"/api/v1/routes/{r2.id}", headers=auth(tok))
    assert res.status_code == 404 and res.json()["error"]["code"] == "NOT_FOUND"
    admin_tok = await login(client, admin.email)
    all_codes = [
        r["code"]
        for r in (await client.get("/api/v1/routes?page_size=500", headers=auth(admin_tok))).json()["result"][
            "items"
        ]
    ]
    assert {r1.code, r2.code} <= set(all_codes)


async def test_page_size_capped(client, make_user):
    admin = await make_user("admin")
    tok = await login(client, admin.email)
    assert (await client.get(f"{ADMIN}?page_size=1000", headers=auth(tok))).json()["result"][
        "page_size"
    ] == 100


async def test_permission_required(client, make_user):
    orderer = await make_user("orderer")
    tok = await login(client, orderer.email)
    res = await client.get(ADMIN, headers=auth(tok))
    assert res.status_code == 403 and res.json()["error"]["code"] == "FORBIDDEN"


async def test_role_change_applies_next_request(client, make_user):
    admin, target = await make_user("admin"), await make_user("orderer")
    admin_tok, target_tok = await login(client, admin.email), await login(client, target.email)
    assert (await client.get(ADMIN, headers=auth(target_tok))).status_code == 403
    await client.patch(f"{ADMIN}/{target.id}", headers=auth(admin_tok), json={"role": "admin"})
    assert (await client.get(ADMIN, headers=auth(target_tok))).status_code == 200


async def test_create_user_and_duplicate_email(client, make_user, make_route, db):
    admin = await make_user("admin")
    route = await make_route()
    tok = await login(client, admin.email)
    body = {
        "email": "New.Person@test.local",
        "full_name": "New Person",
        "role": "orderer",
        "password": "initial-pass-1",
        "route_ids": [route.id],
    }
    res = await client.post(ADMIN, headers=auth(tok), json=body)
    assert res.status_code == 201
    created = res.json()["result"]
    assert created["routes"][0]["id"] == route.id and created["role"] == "orderer"
    dup = await client.post(ADMIN, headers=auth(tok), json={**body, "email": "new.person@TEST.local"})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "EMAIL_EXISTS"
    bad_route = await client.post(
        ADMIN, headers=auth(tok), json={**body, "email": "x@test.local", "route_ids": [999999]}
    )
    assert bad_route.status_code == 400
    audit = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "user.created", AuditEvent.entity_id == str(created["id"])
        )
    )
    assert audit is not None and audit.actor_user_id == admin.id


async def test_list_filters(client, make_user):
    admin = await make_user("admin")
    await make_user("manager", email="findme@test.local")
    tok = await login(client, admin.email)
    res = (await client.get(f"{ADMIN}?q=findme&role=manager", headers=auth(tok))).json()["result"]
    assert res["total"] == 1 and res["items"][0]["email"] == "findme@test.local"


async def test_deactivate_revokes_sessions(client, make_user):
    admin, target = await make_user("admin"), await make_user("orderer")
    admin_tok = await login(client, admin.email)
    await login(client, target.email)
    target_cookie = client.cookies.get("os_refresh")
    res = await client.patch(f"{ADMIN}/{target.id}", headers=auth(admin_tok), json={"is_active": False})
    assert res.status_code == 200 and res.json()["result"]["is_active"] is False
    client.cookies.set("os_refresh", target_cookie, path="/api/v1/auth")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401
    assert (
        await client.post("/api/v1/auth/login", json={"email": target.email, "password": PASSWORD})
    ).status_code == 401


async def test_cannot_modify_self(client, make_user):
    admin = await make_user("admin")
    tok = await login(client, admin.email)
    for change in ({"is_active": False}, {"role": "manager"}):
        res = await client.patch(f"{ADMIN}/{admin.id}", headers=auth(tok), json=change)
        assert res.status_code == 400 and res.json()["error"]["code"] == "CANNOT_MODIFY_SELF"
    assert (
        await client.patch(f"{ADMIN}/{admin.id}", headers=auth(tok), json={"full_name": "Renamed"})
    ).status_code == 200


async def test_set_routes_and_audit(client, make_user, make_route, db):
    admin, target = await make_user("admin"), await make_user("orderer")
    r1, r2 = await make_route(), await make_route()
    tok = await login(client, admin.email)
    res = await client.put(
        f"{ADMIN}/{target.id}/routes", headers=auth(tok), json={"route_ids": [r2.id, r1.id]}
    )
    assert sorted(r["id"] for r in res.json()["result"]["routes"]) == sorted([r1.id, r2.id])
    audit = await db.scalar(select(AuditEvent).where(AuditEvent.action == "user.routes_changed"))
    assert audit.details["after"] == sorted([r1.id, r2.id])
    assert (await client.get(f"{ADMIN}/999999", headers=auth(tok))).status_code == 404


async def test_health_ready(client):
    res = await client.get("/api/v1/health/ready")
    assert res.status_code == 200
    checks = res.json()["result"]["checks"]
    assert (
        checks["database"] == "ok"
        and checks["migrations"] == "ok"
        and checks["assistant"] == "not_configured"
    )
