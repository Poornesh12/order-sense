"""The signed-in user's own assistant settings (spec 05): Autopilot delegation."""

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agent.deps import get_embedding_client
from app.core.config import get_settings
from app.core.database import DBSessionDep, ReadDBSessionDep, transaction
from app.core.dependencies import CurrentUser, require_permission
from app.core.errors_assistant import AutopilotDisabledError
from app.core.exceptions import ForbiddenError, NotFoundError, ValidationAppError
from app.core.responses import ok
from app.core.time import now
from app.models import AutopilotDelegation, Route
from app.models.autonomy import TRIGGERS
from app.services import audit

router = APIRouter(prefix="/me", tags=["me"])


async def autopilot_user(user: CurrentUser = Depends(require_permission("order:edit"))) -> CurrentUser:
    if not user.can("assistant:use"):
        raise ForbiddenError("Missing permission assistant:use")
    return user


class AutopilotIn(BaseModel):
    route_codes: list[str] = Field(min_length=1, max_length=50)
    triggers: list[Literal["CUTOFF_APPROACHING", "PRODUCT_UNAVAILABLE"]] = Field(min_length=1)
    lead_hours: int = Field(default=3, ge=1, le=12)


async def _active(db, user_id: int) -> AutopilotDelegation | None:
    return await db.scalar(
        select(AutopilotDelegation).where(
            AutopilotDelegation.user_id == user_id, AutopilotDelegation.revoked_at.is_(None)
        )
    )


async def _out(db, user: CurrentUser, d: AutopilotDelegation | None) -> dict:
    scope = select(Route).where(Route.is_active)
    if user.route_ids is not None:
        scope = scope.where(Route.id.in_(user.route_ids))
    routes = list(await db.scalars(scope.order_by(Route.code)))
    return {
        "globally_enabled": get_settings().autopilot_enabled,
        "enabled": d is not None,
        "route_codes": sorted(r.code for r in routes if d and r.id in d.route_ids),
        "triggers": list(d.triggers) if d else [],
        "lead_hours": d.lead_hours if d else 3,
        "since": d.created_at if d else None,
        "available_routes": [{"code": r.code, "name": r.name} for r in routes],
        "available_triggers": list(TRIGGERS),
    }


@router.get("/autopilot")
async def get_autopilot(user: CurrentUser = Depends(autopilot_user), *, db: ReadDBSessionDep):
    return ok(await _out(db, user, await _active(db, user.id)))


@router.put("/autopilot")
async def put_autopilot(body: AutopilotIn, user: CurrentUser = Depends(autopilot_user), *, db: DBSessionDep):
    """Enable or change Autopilot. Each change replaces the active delegation (history is kept) and is
    audited."""
    if not get_settings().autopilot_enabled:
        raise AutopilotDisabledError("Autopilot is switched off on this server.")
    codes = sorted({c.strip().upper() for c in body.route_codes})
    allowed = [
        r
        for r in await db.scalars(select(Route).where(Route.code.in_(codes), Route.is_active))
        if user.route_ids is None or r.id in user.route_ids
    ]
    if len(allowed) != len(codes):
        bad = sorted(set(codes) - {r.code for r in allowed})
        raise ValidationAppError("You can only delegate your own routes", {"route_codes": bad})
    async with transaction(db):
        old = await _active(db, user.id)
        if old is not None:
            old.revoked_at = now()
            await db.flush()
        new = AutopilotDelegation(
            user_id=user.id,
            route_ids=sorted(r.id for r in allowed),
            triggers=sorted(set(body.triggers)),
            lead_hours=body.lead_hours,
            created_at=now(),
        )
        db.add(new)
        await db.flush()
        await audit.record(
            db,
            user,
            "autopilot.enabled" if old is None else "autopilot.changed",
            "user",
            user.id,
            {"routes": codes, "triggers": new.triggers, "lead_hours": new.lead_hours},
            "ui",
        )
        result = await _out(db, user, new)  # inside the unit of work: no new transaction after commit
    return ok(result)


@router.delete("/autopilot")
async def delete_autopilot(user: CurrentUser = Depends(autopilot_user), *, db: DBSessionDep):
    async with transaction(db):
        old = await _active(db, user.id)
        if old is not None:
            old.revoked_at = now()
            await audit.record(db, user, "autopilot.disabled", "user", user.id, {}, "ui")
        result = await _out(db, user, None)
    return ok(result)


# ---------------------------------------------------------------- memories (spec 05, Req 8.6, 8.7)


class MemoryPatch(BaseModel):
    text: str = Field(min_length=3, max_length=300)


async def memory_user(user: CurrentUser = Depends(require_permission("assistant:use"))) -> CurrentUser:
    return user


@router.get("/memories")
async def list_memories(user: CurrentUser = Depends(memory_user), *, db: ReadDBSessionDep):
    """The user's own memories and location memories for locations in their scope."""
    from app.agent import memory
    from app.models import AssistantMemory, DeliveryLocation

    rows = await db.execute(
        memory.visible(user)
        .add_columns(DeliveryLocation.code)
        .outerjoin(DeliveryLocation, DeliveryLocation.id == AssistantMemory.location_id)
        .order_by(AssistantMemory.scope, AssistantMemory.created_at.desc())
    )
    items = [memory.memory_out(m, code, mine=m.user_id == user.id) for m, code in rows.all()]
    own = sum(1 for i in items if i["editable"])
    return ok({"items": items, "count": own, "limit": memory.MAX_MEMORIES})


async def _own_memory(db, user: CurrentUser, memory_id: int):
    from app.models import AssistantMemory

    m = await db.get(AssistantMemory, memory_id)
    if m is None or m.deleted_at is not None or m.user_id != user.id:
        raise NotFoundError("Memory not found")
    return m


@router.patch("/memories/{memory_id}")
async def edit_memory(
    memory_id: int,
    body: MemoryPatch,
    user: CurrentUser = Depends(memory_user),
    *,
    db: DBSessionDep,
    embedder=Depends(get_embedding_client),
):
    from app.agent import memory

    try:
        text = memory.check_text(body.text, None, require_grounding=False)  # the person typed it here
    except memory.MemoryRefused as exc:
        raise ValidationAppError(exc.message, {"code": exc.code, **exc.details}) from None
    vector = await embedder.embed_query(text) if embedder is not None else None
    async with transaction(db):
        m = await _own_memory(db, user, memory_id)
        m.text, m.embedding = text, vector
        out = memory.memory_out(m)
    return ok(out)


@router.delete("/memories/{memory_id}")
async def delete_memory(memory_id: int, user: CurrentUser = Depends(memory_user), *, db: DBSessionDep):
    async with transaction(db):
        m = await _own_memory(db, user, memory_id)
        m.deleted_at = now()
    return ok({"deleted": True, "id": memory_id})


# ---------------------------------------------------------------- personal access tokens (spec 05, Req 9.3)


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    permissions: list[str] = Field(min_length=1, max_length=30)
    days: int = Field(default=30, ge=1, le=90)


@router.get("/access-tokens")
async def list_tokens(user: CurrentUser = Depends(memory_user), *, db: ReadDBSessionDep):
    from app.models import PersonalAccessToken
    from app.services import access_tokens

    rows = await db.scalars(
        select(PersonalAccessToken)
        .where(PersonalAccessToken.user_id == user.id)
        .order_by(PersonalAccessToken.created_at.desc())
    )
    return ok({"items": [access_tokens.token_out(t) for t in rows], "permissions": sorted(user.permissions)})


@router.post("/access-tokens", status_code=201)
async def create_token(body: TokenIn, user: CurrentUser = Depends(memory_user), *, db: DBSessionDep):
    """The token is returned once; only its hash is stored."""
    from app.services import access_tokens

    async with transaction(db):
        token, raw = await access_tokens.create(db, user, body.name, body.permissions, body.days)
        await audit.record(
            db,
            user,
            "access_token.created",
            "user",
            user.id,
            {"token_id": token.id, "name": token.name},
            "ui",
        )
        out = {**access_tokens.token_out(token), "token": raw}
    return ok(out, status_code=201)


@router.delete("/access-tokens/{token_id}")
async def revoke_token(token_id: int, user: CurrentUser = Depends(memory_user), *, db: DBSessionDep):
    from app.models import PersonalAccessToken
    from app.services import access_tokens

    async with transaction(db):
        token = await db.get(PersonalAccessToken, token_id)
        if token is None or token.user_id != user.id:
            raise NotFoundError("Token not found")
        token.revoked_at = token.revoked_at or now()
        await audit.record(db, user, "access_token.revoked", "user", user.id, {"token_id": token.id}, "ui")
        out = access_tokens.token_out(token)
    return ok(out)
