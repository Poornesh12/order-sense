from fastapi import APIRouter, Request, Response

from app.core.config import get_settings
from app.core.database import DBSessionDep, ReadDBSessionDep
from app.core.dependencies import CurrentUser, CurrentUserDep
from app.core.exceptions import UnauthenticatedError
from app.core.responses import error_response, ok
from app.crud import routes as routes_crud
from app.routers.serializers import me_out
from app.schemas.auth import ChangePasswordRequest, LoginOut, LoginRequest, TokenOut
from app.services import auth as auth_service

router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE = "os_refresh"
COOKIE_PATH = "/api/v1/auth"


def _client(request: Request) -> tuple[str | None, str | None]:
    return request.headers.get("user-agent"), request.client.host if request.client else None


def _set_refresh_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        REFRESH_COOKIE,
        token,
        max_age=settings.refresh_token_ttl_days * 86400,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path=COOKIE_PATH,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(REFRESH_COOKIE, path=COOKIE_PATH)


async def _me(db, user: CurrentUser):
    if user.route_ids is None:
        routes = await routes_crud.all_routes(db)
    else:
        routes = [r for r in await routes_crud.all_routes(db) if r.id in user.route_ids]
    return me_out(user, routes)


@router.post("/login")
async def login(body: LoginRequest, request: Request, db: DBSessionDep):
    session = await auth_service.login(db, body.email, body.password, *_client(request))
    result = LoginOut(
        access_token=session.access_token, expires_in=session.expires_in, user=await _me(db, session.user)
    )
    response = ok(result)
    _set_refresh_cookie(response, session.refresh_token)
    return response


@router.post("/refresh")
async def refresh(request: Request, db: DBSessionDep):
    try:
        session = await auth_service.refresh(db, request.cookies.get(REFRESH_COOKIE), *_client(request))
    except UnauthenticatedError as exc:
        # Clear a dead cookie so the browser stops sending it.
        response = error_response(exc.status_code, exc.code, exc.message)
        _clear_refresh_cookie(response)
        return response
    response = ok(TokenOut(access_token=session.access_token, expires_in=session.expires_in))
    _set_refresh_cookie(response, session.refresh_token)
    return response


@router.post("/logout")
async def logout(request: Request, db: DBSessionDep):
    await auth_service.logout(db, request.cookies.get(REFRESH_COOKIE))
    response = ok({"signed_out": True})
    _clear_refresh_cookie(response)
    return response


@router.get("/me")
async def me(user: CurrentUserDep, db: ReadDBSessionDep):
    return ok(await _me(db, user))


@router.post("/change-password")
async def change_password(
    body: ChangePasswordRequest, request: Request, user: CurrentUserDep, db: DBSessionDep
):
    await auth_service.change_password(
        db, user, body.current_password, body.new_password, request.cookies.get(REFRESH_COOKIE)
    )
    return ok({"changed": True})
