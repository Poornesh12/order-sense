import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.agent import tasks as agent_tasks
from app.agent.deps import get_embedding_client, get_llm, get_session_factory
from app.agent.events import QueueSink
from app.agent.providers import resolve_llm
from app.agent.runner import Runner, TurnResult, messages_today, tokens_today, visible_in_chat
from app.agent.views import action_out, message_out
from app.core import metrics
from app.core.config import get_settings
from app.core.database import DBSessionDep, ReadDBSessionDep, transaction
from app.core.dependencies import RequirePermission
from app.core.errors_assistant import TurnNotRunningError
from app.core.exceptions import NotFoundError
from app.core.responses import ok, paginated
from app.core.time import now
from app.models import (
    AssistantConversation,
    AssistantFeedback,
    AssistantMessage,
    AssistantPendingAction,
    AssistantTurn,
)
from app.schemas.common import Page
from app.services import assistant_actions

router = APIRouter(prefix="/assistant", tags=["assistant"])
User = RequirePermission("assistant:use")
KEEPALIVE_S = 15.0  # SSE comment interval (Req 1.7)


def _configured(_llm=Depends(get_llm)) -> None:
    """Resolving get_llm raises 503 ASSISTANT_NOT_CONFIGURED when there is no API key."""


Configured = Depends(_configured)


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class FeedbackIn(BaseModel):
    rating: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=2000)


def conversation_out(c: AssistantConversation) -> dict:
    return {
        "id": str(c.id),
        "title": c.title,
        "kind": c.kind,
        "created_at": c.created_at,
        "updated_at": c.updated_at,
    }


async def _own_conversation(db, user, conversation_id: uuid.UUID) -> AssistantConversation:
    conv = await db.get(AssistantConversation, conversation_id)
    if conv is None or conv.user_id != user.id or conv.deleted_at is not None:
        raise NotFoundError("Conversation not found")
    return conv


@router.get("/status")
async def status(user: User, db: ReadDBSessionDep):
    s, llm = get_settings(), resolve_llm()
    return ok(
        {
            "enabled": llm.configured,
            "provider": llm.provider,
            "model": llm.model if llm.configured else None,
            "daily_limit": s.assistant_daily_message_limit,
            "used_today": await messages_today(db, user.id),
            "daily_token_limit": s.assistant_daily_token_limit,
            "tokens_today": await tokens_today(db, user.id),
            "turn_token_budget": s.assistant_turn_token_budget,
        }
    )


@router.get("/conversations", dependencies=[Configured])
async def list_conversations(user: User, db: ReadDBSessionDep, page: Annotated[Page, Depends()]):
    stmt = select(AssistantConversation).where(
        AssistantConversation.user_id == user.id, AssistantConversation.deleted_at.is_(None)
    )
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.scalars(
        stmt.order_by(AssistantConversation.updated_at.desc())
        .offset((page.page - 1) * page.page_size)
        .limit(page.page_size)
    )
    return ok(paginated([conversation_out(c) for c in rows], total, page.page, page.page_size))


@router.post("/conversations", status_code=201, dependencies=[Configured])
async def create_conversation(user: User, db: DBSessionDep):
    async with transaction(db):
        conv = AssistantConversation(id=uuid.uuid4(), user_id=user.id, title="New conversation")
        db.add(conv)
    await db.refresh(conv)
    return ok(conversation_out(conv), status_code=201, message="created")


@router.get("/conversations/{conversation_id}", dependencies=[Configured])
async def get_conversation(conversation_id: uuid.UUID, user: User, db: ReadDBSessionDep):
    conv = await _own_conversation(db, user, conversation_id)
    messages = await db.scalars(
        select(AssistantMessage)
        .where(AssistantMessage.conversation_id == conv.id, visible_in_chat())
        .order_by(AssistantMessage.id)
    )
    actions = await db.scalars(
        select(AssistantPendingAction)
        .where(AssistantPendingAction.conversation_id == conv.id)
        .order_by(AssistantPendingAction.created_at)
    )
    ratings = dict(
        (
            await db.execute(
                select(AssistantFeedback.message_id, AssistantFeedback.rating)
                .join(AssistantMessage, AssistantMessage.id == AssistantFeedback.message_id)
                .where(AssistantMessage.conversation_id == conv.id, AssistantFeedback.user_id == user.id)
            )
        ).all()
    )
    return ok(
        {
            **conversation_out(conv),
            "messages": [message_out(m, ratings.get(m.id)) for m in messages],
            "pending_actions": [action_out(a) for a in actions],
        }
    )


@router.delete("/conversations/{conversation_id}", dependencies=[Configured])
async def delete_conversation(conversation_id: uuid.UUID, user: User, db: DBSessionDep):
    async with transaction(db):
        conv = await _own_conversation(db, user, conversation_id)
        conv.deleted_at = now()
    return ok({"deleted": True})


@router.post("/conversations/{conversation_id}/messages")
async def send_message(
    conversation_id: uuid.UUID,
    body: MessageIn,
    user: User,
    llm=Depends(get_llm),
    embedder=Depends(get_embedding_client),
    session_factory=Depends(get_session_factory),
):
    result: TurnResult = await Runner(session_factory, llm, embedder).run(conversation_id, user, body.text)
    return ok(
        {
            "turn_id": str(result.turn_id),
            "status": result.status,
            "messages": [message_out(m) for m in result.messages],
            "pending_actions": [action_out(a) for a in result.pending_actions],
            "usage": {"input_tokens": result.input_tokens, "output_tokens": result.output_tokens},
            "changed_orders": result.changed_orders,
        }
    )


@router.post("/conversations/{conversation_id}/messages/stream")
async def stream_message(
    conversation_id: uuid.UUID,
    body: MessageIn,
    user: User,
    llm=Depends(get_llm),
    embedder=Depends(get_embedding_client),
    session_factory=Depends(get_session_factory),
):
    """Same turn as POST …/messages, as server-sent events (spec 04, Req 1).

    Limits, busy and not-found errors are ordinary JSON errors because they are raised before the stream
    opens. The turn then runs as a background task: if the client disconnects, the turn still finishes and
    is stored."""
    runner = Runner(session_factory, llm, embedder)
    turn, user_msg = await runner.start(conversation_id, user, body.text)
    sink = QueueSink()

    async def work() -> None:
        try:
            await runner.execute(turn, user_msg, user, sink)
        finally:
            sink.close()

    agent_tasks.spawn(work(), name=f"turn-{turn.id}")

    async def events():
        async for event in sink.events(KEEPALIVE_S):
            yield ": ping\n\n" if event is None else event.sse()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "X-Turn-ID": str(turn.id)},
    )


@router.post("/turns/{turn_id}/cancel")
async def cancel_turn(turn_id: uuid.UUID, user: User, db: DBSessionDep):
    """Ask a running turn to stop. The runner stops before its next step or write tool."""
    async with transaction(db):
        turn = await db.get(AssistantTurn, turn_id, with_for_update=True)
        if turn is None or turn.user_id != user.id:
            raise NotFoundError("Turn not found")
        if turn.status != "RUNNING":
            raise TurnNotRunningError("That turn has already finished.", {"status": turn.status})
        turn.cancel_requested_at = turn.cancel_requested_at or now()
    return ok({"turn_id": str(turn_id), "cancel_requested": True})


@router.post("/messages/{message_id}/feedback")
async def give_feedback(message_id: int, body: FeedbackIn, user: User, db: DBSessionDep):
    """Thumbs up/down on an assistant reply in the user's own conversation; the latest rating wins."""
    async with transaction(db):
        msg = await db.get(AssistantMessage, message_id)
        conv = await db.get(AssistantConversation, msg.conversation_id) if msg else None
        if msg is None or msg.role != "assistant" or conv is None or conv.user_id != user.id:
            raise NotFoundError("Message not found")
        comment = (body.comment or "").strip() or None if body.rating == "down" else None
        await db.execute(
            insert(AssistantFeedback)
            .values(message_id=message_id, user_id=user.id, rating=body.rating, comment=comment)
            .on_conflict_do_update(
                index_elements=["message_id", "user_id"],
                set_={"rating": body.rating, "comment": comment, "updated_at": func.now()},
            )
        )
    metrics.FEEDBACK.labels(body.rating).inc()
    return ok({"message_id": message_id, "rating": body.rating, "comment": comment})


@router.post("/actions/{action_id}/confirm", dependencies=[Configured])
async def confirm_action(action_id: uuid.UUID, user: User, db: DBSessionDep):
    action = await assistant_actions.confirm(db, user, action_id)
    return ok(action_out(action))


@router.post("/actions/{action_id}/reject", dependencies=[Configured])
async def reject_action(action_id: uuid.UUID, user: User, db: DBSessionDep):
    return ok(action_out(await assistant_actions.reject(db, user, action_id)))
