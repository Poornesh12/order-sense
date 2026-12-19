from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.database import ReadDBSessionDep
from app.core.exceptions import ForbiddenError, UnauthenticatedError
from app.core.logging import user_id_var
from app.core.security import decode_access_token

Source = Literal["ui", "assistant", "system"]


@dataclass(frozen=True)
class CurrentUser:
    id: int
    email: str
    full_name: str
    role: str
    permissions: frozenset[str]
    route_ids: frozenset[int] | None  # None = all routes (admin)

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    @property
    def is_admin(self) -> bool:
        return self.route_ids is None

    @property
    def first_name(self) -> str:
        return self.full_name.split(" ")[0]


_bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    request: Request,
    db: ReadDBSessionDep,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> CurrentUser:
    if creds is None or creds.scheme.lower() != "bearer":
        raise UnauthenticatedError("Missing access token")
    payload = decode_access_token(creds.credentials)

    from app.crud.users import load_current_user  # local import keeps core free of crud at import time

    user = await load_current_user(db, int(payload["sub"]))
    if user is None:
        raise UnauthenticatedError("User not found or inactive")
    user_id_var.set(user.id)
    request.state.user = user
    return user


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


def require_permission(code: str) -> Callable:
    async def _check(user: CurrentUserDep) -> CurrentUser:
        if not user.can(code):
            raise ForbiddenError(f"Missing permission {code}")
        return user

    return _check


def RequirePermission(code: str):
    return Annotated[CurrentUser, Depends(require_permission(code))]
