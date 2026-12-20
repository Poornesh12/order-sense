from datetime import timedelta

from sqlalchemy import func, select

from app.core import time as clock
from app.models import AuditEvent, RefreshToken
from tests.integration.conftest import PASSWORD, auth, login

API = "/api/v1/auth"


async def test_login_returns_token_profile_and_cookie(client, make_user, make_route):
    route = await make_route()
    user = await make_user("orderer", [route])
    res = await client.post(f"{API}/login", json={"email": user.email.upper(), "password": PASSWORD})
    assert res.status_code == 200
    body = res.json()["result"]
    assert body["access_token"] and body["expires_in"] == 900
    assert body["user"]["role"] == "orderer" and body["user"]["routes"][0]["code"] == route.code
    cookie = res.headers["set-cookie"]
    assert "os_refresh=" in cookie and "HttpOnly" in cookie and "Path=/api/v1/auth" in cookie
    assert "samesite=lax" in cookie.lower()


async def test_bad_credentials_are_indistinguishable(client, make_user):
    user = await make_user()
    inactive = await make_user(is_active=False)
    for email, password in [
        (user.email, "wrong-password"),
        ("nobody@test.local", PASSWORD),
        (inactive.email, PASSWORD),
    ]:
        res = await client.post(f"{API}/login", json={"email": email, "password": password})
        assert res.status_code == 401
        assert res.json()["error"]["code"] == "INVALID_CREDENTIALS"


async def test_lockout_after_five_failures(client, make_user):
    user = await make_user()
    for _ in range(5):
        assert (
            await client.post(f"{API}/login", json={"email": user.email, "password": "nope"})
        ).status_code == 401
    res = await client.post(f"{API}/login", json={"email": user.email, "password": PASSWORD})
    assert res.status_code == 429 and res.json()["error"]["code"] == "ACCOUNT_LOCKED"
    clock.freeze(clock.now() + timedelta(minutes=16))
    try:
        assert (
            await client.post(f"{API}/login", json={"email": user.email, "password": PASSWORD})
        ).status_code == 200
    finally:
        clock.freeze(None)


async def test_refresh_rotates_and_reuse_revokes_family(client, make_user, db):
    user = await make_user()
    await login(client, user.email)
    first = client.cookies.get("os_refresh")
    res = await client.post(f"{API}/refresh")
    assert res.status_code == 200 and res.json()["result"]["access_token"]
    second = client.cookies.get("os_refresh")
    assert second and second != first

    client.cookies.set(
        "os_refresh", first, path="/api/v1/auth"
    )  # replay the old token, after the grace window
    clock.freeze(clock.now() + timedelta(seconds=11))
    try:
        res = await client.post(f"{API}/refresh")
    finally:
        clock.freeze(None)
    assert res.status_code == 401
    active = await db.scalar(
        select(func.count()).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    )
    assert active == 0  # the newer token was revoked too

    client.cookies.set("os_refresh", second, path="/api/v1/auth")
    assert (await client.post(f"{API}/refresh")).status_code == 401


async def test_logout_revokes_and_clears(client, make_user):
    user = await make_user()
    await login(client, user.email)
    token = client.cookies.get("os_refresh")
    res = await client.post(f"{API}/logout")
    assert res.status_code == 200 and 'os_refresh=""' in res.headers["set-cookie"]
    client.cookies.set("os_refresh", token, path="/api/v1/auth")
    assert (await client.post(f"{API}/refresh")).status_code == 401


async def test_me_and_unauthenticated(client, make_user):
    user = await make_user("manager")
    token = await login(client, user.email)
    me = (await client.get(f"{API}/me", headers=auth(token))).json()["result"]
    assert me["email"] == user.email and "insights:view" in me["permissions"]
    for headers in ({}, auth("garbage"), {"Authorization": "Basic abc"}):
        res = await client.get(f"{API}/me", headers=headers)
        assert res.status_code == 401 and res.json()["error"]["code"] == "UNAUTHENTICATED"


async def test_change_password_revokes_other_sessions(client, make_user, db):
    user = await make_user()
    await login(client, user.email)  # session A (other device)
    other = client.cookies.get("os_refresh")
    token = await login(client, user.email)  # session B (current)
    res = await client.post(
        f"{API}/change-password",
        headers=auth(token),
        json={"current_password": PASSWORD, "new_password": "a-brand-new-password"},
    )
    assert res.status_code == 200
    assert (await client.post(f"{API}/refresh")).status_code == 200  # current session survives
    client.cookies.set("os_refresh", other, path="/api/v1/auth")
    assert (await client.post(f"{API}/refresh")).status_code == 401
    assert await login(client, user.email, "a-brand-new-password")
    assert (
        await db.scalar(
            select(func.count()).where(
                AuditEvent.action == "user.password_changed", AuditEvent.entity_id == str(user.id)
            )
        )
        == 1
    )


async def test_change_password_validation(client, make_user):
    user = await make_user()
    token = await login(client, user.email)
    short = await client.post(
        f"{API}/change-password",
        headers=auth(token),
        json={"current_password": PASSWORD, "new_password": "short"},
    )
    assert short.status_code == 400 and short.json()["error"]["code"] == "VALIDATION_ERROR"
    wrong = await client.post(
        f"{API}/change-password",
        headers=auth(token),
        json={"current_password": "not-it", "new_password": "long-enough-pass"},
    )
    assert wrong.status_code == 401


async def test_request_id_is_echoed(client):
    res = await client.get("/api/v1/health/live", headers={"X-Request-ID": "abc-123"})
    assert res.headers["x-request-id"] == "abc-123"
    assert (await client.get("/api/v1/health/live")).headers["x-request-id"]


async def test_concurrent_refresh_within_grace_is_not_theft(client, make_user):
    user = await make_user()
    await login(client, user.email)
    cookie = client.cookies.get("os_refresh")
    first = await client.post(f"{API}/refresh")
    client.cookies.set("os_refresh", cookie, path="/api/v1/auth")  # second tab, same old cookie
    second = await client.post(f"{API}/refresh")
    assert first.status_code == 200 and second.status_code == 200
    assert (await client.post(f"{API}/refresh")).status_code == 200  # the session is still alive
