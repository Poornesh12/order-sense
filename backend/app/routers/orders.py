import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends

from app.core.database import DBSessionDep, ReadDBSessionDep
from app.core.dependencies import RequirePermission
from app.core.responses import ok, paginated
from app.crud import orders as orders_crud
from app.routers.serializers_orders import order_out, order_summary
from app.schemas.common import Page
from app.schemas.orders import CancelRequest, CopyFrom, LinesUpdate, NotesUpdate, OrderCreate, VersionOnly
from app.services import orders as svc
from app.services.timeline import timeline

router = APIRouter(prefix="/orders", tags=["orders"])
Viewer = RequirePermission("order:view")
Editor = RequirePermission("order:edit")
Placer = RequirePermission("order:place")
Canceller = RequirePermission("order:cancel")


def _lines(body) -> list[dict]:
    return [line.model_dump() for line in body.lines]


@router.get("")
async def list_orders(
    actor: Viewer,
    db: ReadDBSessionDep,
    page: Annotated[Page, Depends()],
    route_id: int | None = None,
    delivery_location_id: int | None = None,
    status: Literal["DRAFT", "PLACED", "CANCELLED"] | None = None,
    delivery_date_from: date | None = None,
    delivery_date_to: date | None = None,
    q: str | None = None,
    mine: bool = False,
    sort: Literal["newest", "delivery"] = "newest",
):
    orders, total = await orders_crud.list_orders(
        db,
        actor,
        route_id=route_id,
        location_id=delivery_location_id,
        status=status,
        date_from=delivery_date_from,
        date_to=delivery_date_to,
        q=q,
        created_by=actor.id if mine else None,
        page=page.page,
        page_size=page.page_size,
        newest_first=sort == "newest",
    )
    views = await svc.views(db, actor, orders)
    return ok(paginated([order_summary(v) for v in views], total, page.page, page.page_size))


@router.post("", status_code=201)
async def create_order(body: OrderCreate, actor: Editor, db: DBSessionDep):
    order = await svc.create_draft(
        db, actor, "ui", body.delivery_location_id, body.delivery_date, _lines(body), body.notes
    )
    return ok(order_out(await svc.view(db, actor, order)), status_code=201, message="created")


@router.get("/{order_id}")
async def get_order(order_id: uuid.UUID, actor: Viewer, db: ReadDBSessionDep):
    return ok(order_out(await svc.view(db, actor, await svc.get(db, actor, order_id))))


@router.get("/{order_id}/proposals")
async def get_proposals(order_id: uuid.UUID, actor: Viewer, db: ReadDBSessionDep):
    """Open draft-change proposals for this order addressed to the current user (spec 05, Req 6.3)."""
    from sqlalchemy import select

    from app.agent.views import action_out
    from app.core.time import now
    from app.models import AssistantPendingAction

    order = await svc.get(db, actor, order_id)  # scope check
    rows = await db.scalars(
        select(AssistantPendingAction)
        .where(
            AssistantPendingAction.order_id == order.id,
            AssistantPendingAction.action_type == "UPDATE_DRAFT",
            AssistantPendingAction.status == "PENDING",
            AssistantPendingAction.user_id == actor.id,
            AssistantPendingAction.expires_at > now(),
        )
        .order_by(AssistantPendingAction.created_at.desc())
    )
    return ok({"items": [action_out(a) for a in rows]})


@router.get("/{order_id}/timeline")
async def get_timeline(order_id: uuid.UUID, actor: Viewer, db: ReadDBSessionDep):
    return ok(await timeline(db, actor, order_id))


@router.put("/{order_id}/lines")
async def replace_lines(order_id: uuid.UUID, body: LinesUpdate, actor: Editor, db: DBSessionDep):
    order = await svc.replace_lines(db, actor, "ui", order_id, body.version, _lines(body))
    return ok(order_out(await svc.view(db, actor, order)))


@router.patch("/{order_id}")
async def update_notes(order_id: uuid.UUID, body: NotesUpdate, actor: Editor, db: DBSessionDep):
    order = await svc.update_notes(db, actor, "ui", order_id, body.version, body.notes)
    return ok(order_out(await svc.view(db, actor, order)))


@router.delete("/{order_id}")
async def delete_order(order_id: uuid.UUID, version: int, actor: Editor, db: DBSessionDep):
    await svc.delete_draft(db, actor, "ui", order_id, version)
    return ok({"deleted": True})


@router.post("/{order_id}/apply-suggestions")
async def apply_suggestions(order_id: uuid.UUID, body: VersionOnly, actor: Editor, db: DBSessionDep):
    order = await svc.apply_suggestions(db, actor, "ui", order_id, body.version)
    return ok(order_out(await svc.view(db, actor, order)))


@router.post("/{order_id}/copy-from")
async def copy_from(order_id: uuid.UUID, body: CopyFrom, actor: Editor, db: DBSessionDep):
    order, report = await svc.copy_from(db, actor, "ui", order_id, body.version, body.source_order_id)
    return ok(
        {
            "order": order_out(await svc.view(db, actor, order)),
            "skipped": report.skipped,
            "adjusted": report.adjusted,
        }
    )


@router.post("/{order_id}/place")
async def place(order_id: uuid.UUID, body: VersionOnly, actor: Placer, db: DBSessionDep):
    order, repriced = await svc.place(db, actor, "ui", order_id, body.version)
    return ok({"order": order_out(await svc.view(db, actor, order)), "repriced_lines": repriced})


@router.post("/{order_id}/cancel")
async def cancel(order_id: uuid.UUID, body: CancelRequest, actor: Canceller, db: DBSessionDep):
    order = await svc.cancel(db, actor, "ui", order_id, body.version, body.reason)
    return ok(order_out(await svc.view(db, actor, order)))
