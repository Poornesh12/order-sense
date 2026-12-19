"""Model → response-dict helpers shared by routers."""

from app.core.dependencies import CurrentUser
from app.models import Route, User
from app.schemas.auth import MeOut, RouteRef, UserOut


def route_ref(route: Route) -> RouteRef:
    return RouteRef(id=route.id, code=route.code, name=route.name)


def user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role.code,
        is_active=user.is_active,
        routes=[route_ref(r) for r in sorted(user.routes, key=lambda r: r.code)],
        last_login_at=user.last_login_at,
        created_at=user.created_at,
    )


def me_out(user: CurrentUser, routes: list[Route]) -> MeOut:
    return MeOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        permissions=sorted(user.permissions),
        routes=[route_ref(r) for r in routes],
    )
