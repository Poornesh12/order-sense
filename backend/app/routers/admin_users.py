from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.database import DBSessionDep, ReadDBSessionDep
from app.core.dependencies import RequirePermission
from app.core.exceptions import NotFoundError
from app.core.responses import ok, paginated
from app.crud import users as users_crud
from app.routers.serializers import user_out
from app.schemas.common import Page
from app.schemas.users import RoleCode, UserCreate, UserRoutesUpdate, UserUpdate
from app.services import users as users_service

router = APIRouter(prefix="/admin/users", tags=["admin"])
Admin = RequirePermission("admin:users")


@router.get("")
async def list_users(
    _: Admin,
    db: ReadDBSessionDep,
    page: Annotated[Page, Depends()],
    q: str | None = None,
    role: RoleCode | None = None,
    is_active: Annotated[bool | None, Query()] = None,
):
    users, total = await users_crud.list_users(
        db, q=q, role=role, is_active=is_active, page=page.page, page_size=page.page_size
    )
    return ok(paginated([user_out(u) for u in users], total, page.page, page.page_size))


@router.post("", status_code=201)
async def create_user(body: UserCreate, actor: Admin, db: DBSessionDep):
    user = await users_service.create_user(db, actor, body)
    return ok(user_out(user), status_code=201, message="created")


@router.get("/{user_id}")
async def get_user(user_id: int, _: Admin, db: ReadDBSessionDep):
    user = await users_crud.get_by_id(db, user_id)
    if user is None:
        raise NotFoundError("User not found")
    return ok(user_out(user))


@router.patch("/{user_id}")
async def update_user(user_id: int, body: UserUpdate, actor: Admin, db: DBSessionDep):
    return ok(user_out(await users_service.update_user(db, actor, user_id, body)))


@router.put("/{user_id}/routes")
async def set_routes(user_id: int, body: UserRoutesUpdate, actor: Admin, db: DBSessionDep):
    return ok(user_out(await users_service.set_routes(db, actor, user_id, body.route_ids)))
