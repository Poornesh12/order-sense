from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.database import DBSessionDep, ReadDBSessionDep
from app.core.dependencies import RequirePermission
from app.core.responses import ok, paginated
from app.schemas.common import Page
from app.schemas.orders import ResolveAlert
from app.services import alerts

router = APIRouter(prefix="/alerts", tags=["alerts"])
Viewer = RequirePermission("order:view")


def alert_out(a) -> dict:
    return {
        "id": a.id,
        "type": a.type,
        "severity": a.severity,
        "title": a.title,
        "message": a.message,
        "entity_type": a.entity_type,
        "entity_id": a.entity_id,
        "route_id": a.route_id,
        "created_at": a.created_at,
        "resolved_at": a.resolved_at,
        "resolution_note": a.resolution_note,
    }


@router.get("")
async def list_alerts(
    actor: Viewer, db: ReadDBSessionDep, page: Annotated[Page, Depends()], include_resolved: bool = False
):
    items, total = await alerts.list_alerts(
        db, actor, include_resolved=include_resolved, page=page.page, page_size=page.page_size
    )
    return ok(paginated([alert_out(a) for a in items], total, page.page, page.page_size))


@router.post("/{alert_id}/resolve")
async def resolve(alert_id: int, actor: Viewer, db: DBSessionDep, body: ResolveAlert | None = None):
    return ok(alert_out(await alerts.resolve(db, actor, "ui", alert_id, body.note if body else None)))
