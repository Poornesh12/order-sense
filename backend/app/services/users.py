from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import transaction
from app.core.dependencies import CurrentUser
from app.core.exceptions import CannotModifySelfError, EmailExistsError, NotFoundError, ValidationAppError
from app.core.security import hash_password
from app.crud import users as users_crud
from app.models import User
from app.schemas.users import UserCreate, UserUpdate
from app.services import audit
from app.services.auth import revoke_all_tokens


async def _resolve_routes(db: AsyncSession, route_ids: list[int]):
    routes = await users_crud.get_routes(db, sorted(set(route_ids)))
    missing = set(route_ids) - {r.id for r in routes}
    if missing:
        raise ValidationAppError("Unknown route ids", {"route_ids": sorted(missing)})
    return routes


async def create_user(db: AsyncSession, actor: CurrentUser, data: UserCreate) -> User:
    async with transaction(db):
        if await users_crud.get_by_email(db, data.email):
            raise EmailExistsError("A user with this email already exists")
        role = await users_crud.get_role(db, data.role)
        assert role is not None
        user = User(
            email=data.email,
            full_name=data.full_name,
            password_hash=hash_password(data.password),
            role=role,
            role_id=role.id,
            is_active=True,
            routes=await _resolve_routes(db, data.route_ids),
        )
        db.add(user)
        await db.flush()
        await audit.record(
            db,
            actor,
            "user.created",
            "user",
            user.id,
            {"email": user.email, "role": data.role, "route_ids": sorted(data.route_ids)},
        )
    await db.refresh(user)
    return user


async def update_user(db: AsyncSession, actor: CurrentUser, user_id: int, data: UserUpdate) -> User:
    async with transaction(db):
        user = await users_crud.get_by_id(db, user_id)
        if user is None:
            raise NotFoundError("User not found")
        changes: dict = {}
        if user.id == actor.id:
            if data.is_active is False:
                raise CannotModifySelfError("You cannot deactivate yourself")
            if data.role is not None and data.role != "admin" and user.role.code == "admin":
                raise CannotModifySelfError("You cannot remove your own admin role")
        if data.full_name is not None and data.full_name != user.full_name:
            changes["full_name"] = [user.full_name, data.full_name]
            user.full_name = data.full_name
        if data.role is not None and data.role != user.role.code:
            role = await users_crud.get_role(db, data.role)
            assert role is not None
            changes["role"] = [user.role.code, data.role]
            user.role = role
        if data.is_active is not None and data.is_active != user.is_active:
            changes["is_active"] = [user.is_active, data.is_active]
            user.is_active = data.is_active
            if not data.is_active:
                await revoke_all_tokens(db, user.id)
        if data.password is not None:
            changes["password"] = "reset"  # noqa: S105 - audit marker, not a secret
            user.password_hash = hash_password(data.password)
            await revoke_all_tokens(db, user.id)
        if changes:
            await audit.record(db, actor, "user.updated", "user", user.id, {"changes": changes})
    await db.refresh(user)
    return user


async def set_routes(db: AsyncSession, actor: CurrentUser, user_id: int, route_ids: list[int]) -> User:
    async with transaction(db):
        user = await users_crud.get_by_id(db, user_id)
        if user is None:
            raise NotFoundError("User not found")
        before = sorted(r.id for r in user.routes)
        user.routes = await _resolve_routes(db, route_ids)
        after = sorted(set(route_ids))
        if before != after:
            await audit.record(
                db, actor, "user.routes_changed", "user", user.id, {"before": before, "after": after}
            )
    await db.refresh(user)
    return user
