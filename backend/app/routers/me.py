"""The signed-in user's own assistant settings (spec 05): Autopilot delegation."""

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import DBSessionDep, ReadDBSessionDep, transaction
from app.core.dependencies import CurrentUser, require_permission
from app.core.errors_assistant import AutopilotDisabledError
from app.core.exceptions import ForbiddenError, ValidationAppError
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
