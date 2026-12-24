"""Admin → Assistant Turns: turns, their step/tool timeline and user feedback (spec 04, Req 2.6, 6.3)."""

import uuid
from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from sqlalchemy import and_, case, exists, func, or_, select

from app.agent.timeline import load_turn, timeline, turn_row
from app.core.database import ReadDBSessionDep
from app.core.dependencies import RequirePermission
from app.core.responses import ok, paginated
from app.core.time import business_tz
from app.models import AssistantFeedback, AssistantMessage, AssistantTurn, User
from app.schemas.common import Page

router = APIRouter(prefix="/admin/assistant", tags=["admin"])
Admin = RequirePermission("admin:assistant")

STATUSES = Literal["RUNNING", "COMPLETED", "STEP_LIMIT", "FAILED", "CANCELLED", "BUDGET_EXCEEDED"]


def _day_start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=business_tz())


@router.get("/turns")
async def list_turns(
    _: Admin,
    db: ReadDBSessionDep,
    page: Annotated[Page, Depends()],
    user_id: int | None = None,
    status: STATUSES | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    min_tokens: int | None = None,
    has_error: bool | None = None,
    feedback: Literal["up", "down", "any", "none"] | None = None,
):
    rated = (
        select(AssistantFeedback.id)
        .join(AssistantMessage, AssistantMessage.id == AssistantFeedback.message_id)
        .where(AssistantMessage.turn_id == AssistantTurn.id)
    )
    stmt = select(AssistantTurn)
    if user_id is not None:
        stmt = stmt.where(AssistantTurn.user_id == user_id)
    if status:
        stmt = stmt.where(AssistantTurn.status == status)
    if date_from:
        stmt = stmt.where(AssistantTurn.started_at >= _day_start(date_from))
    if date_to:
        stmt = stmt.where(AssistantTurn.started_at < _day_start(date_to + timedelta(days=1)))
    if min_tokens is not None:
        stmt = stmt.where(AssistantTurn.input_tokens + AssistantTurn.output_tokens >= min_tokens)
    if has_error is not None:
        errored = or_(AssistantTurn.error_code.is_not(None), AssistantTurn.status == "FAILED")
        stmt = stmt.where(errored if has_error else ~errored)
    if feedback in ("up", "down"):
        stmt = stmt.where(exists(rated.where(AssistantFeedback.rating == feedback)))
    elif feedback == "any":
        stmt = stmt.where(exists(rated))
    elif feedback == "none":
        stmt = stmt.where(~exists(rated))

    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    turns = list(
        await db.scalars(
            stmt.order_by(AssistantTurn.started_at.desc())
            .offset((page.page - 1) * page.page_size)
            .limit(page.page_size)
        )
    )
    ids = [t.id for t in turns]
    users = {u.id: u for u in await db.scalars(select(User).where(User.id.in_({t.user_id for t in turns})))}
    questions = dict(
        (
            await db.execute(
                select(AssistantMessage.turn_id, AssistantMessage.text).where(
                    AssistantMessage.turn_id.in_(ids), AssistantMessage.role == "user"
                )
            )
        ).all()
    )
    ratings: dict = {}
    for turn_id, ups, downs in (
        await db.execute(
            select(
                AssistantMessage.turn_id,
                func.count(case((AssistantFeedback.rating == "up", 1))),
                func.count(case((AssistantFeedback.rating == "down", 1))),
            )
            .join(AssistantFeedback, AssistantFeedback.message_id == AssistantMessage.id)
            .where(AssistantMessage.turn_id.in_(ids))
            .group_by(AssistantMessage.turn_id)
        )
    ).all():
        ratings[turn_id] = {"up": ups, "down": downs, "comment": None}
    for turn_id, comment in (
        await db.execute(
            select(AssistantMessage.turn_id, AssistantFeedback.comment)
            .join(AssistantFeedback, AssistantFeedback.message_id == AssistantMessage.id)
            .where(
                and_(
                    AssistantMessage.turn_id.in_(ids),
                    AssistantFeedback.rating == "down",
                    AssistantFeedback.comment.is_not(None),
                )
            )
            .order_by(AssistantFeedback.updated_at)
        )
    ).all():
        ratings[turn_id]["comment"] = comment
    items = [turn_row(t, users.get(t.user_id), questions.get(t.id), ratings.get(t.id)) for t in turns]
    return ok(paginated(items, total, page.page, page.page_size))


@router.get("/turns/{turn_id}")
async def get_turn(turn_id: uuid.UUID, _: Admin, db: ReadDBSessionDep):
    return ok(timeline(await load_turn(db, turn_id)))
