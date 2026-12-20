from datetime import date

from fastapi import APIRouter

from app.core.database import ReadDBSessionDep
from app.core.dependencies import RequirePermission
from app.core.exceptions import ValidationAppError
from app.core.responses import ok
from app.services import insights

router = APIRouter(prefix="/insights", tags=["insights"])


@router.get("/missing-orders")
async def missing_orders(
    actor: RequirePermission("order:view"), db: ReadDBSessionDep, delivery_date: date | None = None
):
    d, items = await insights.missing_orders(db, actor, delivery_date)
    return ok(
        {
            "delivery_date": d,
            "items": [
                {
                    "delivery_location": {
                        "id": m.location.id,
                        "code": m.location.code,
                        "name": m.location.name,
                    },
                    "route": {
                        "id": m.location.route.id,
                        "code": m.location.route.code,
                        "name": m.location.route.name,
                    },
                    "cutoff_at": m.cutoff_at,
                    "seconds_left": m.seconds_left,
                    "draft": {
                        "id": str(m.draft.id),
                        "order_number": m.draft.order_number,
                        "total_quantity": m.draft.total_quantity,
                    }
                    if m.draft
                    else None,
                }
                for m in items
            ],
        }
    )


@router.get("/summary")
async def summary(actor: RequirePermission("insights:view"), db: ReadDBSessionDep, start: date, end: date):
    if end < start or (end - start).days > 366:
        raise ValidationAppError("Choose a range of at most one year with start <= end")
    return ok(await insights.summary(db, actor, start, end))
