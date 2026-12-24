import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.agent.deps import get_embedding_client, get_llm, get_session_factory
from app.agent.providers import resolve_llm
from app.agent.runner import Runner, TurnResult, messages_today
from app.core.config import get_settings
from app.core.database import DBSessionDep, ReadDBSessionDep, transaction
from app.core.dependencies import RequirePermission
from app.core.exceptions import NotFoundError
from app.core.responses import ok, paginated
from app.core.time import now
from app.models import AssistantConversation, AssistantMessage, AssistantPendingAction
from app.schemas.common import Page
from app.services import assistant_actions

router = APIRouter(prefix="/assistant", tags=["assistant"])
User = RequirePermission("assistant:use")


def _configured(_llm=Depends(get_llm)) -> None:
    """Resolving get_llm raises 503 ASSISTANT_NOT_CONFIGURED when there is no API key."""


Configured = Depends(_configured)


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


def message_out(m: AssistantMessage) -> dict:
    out = {
        "id": m.id,
        "turn_id": str(m.turn_id) if m.turn_id else None,
        "role": m.role,
        "text": m.text,
        "created_at": m.created_at,
        "refs": [{k: v for k, v in r.items()} for r in (m.refs or [])],
    }
    if m.role == "tool":
        out["tool_name"] = m.tool_name
        out["ok"] = bool(m.tool_result and m.tool_result.get("ok"))
    if m.role == "assistant":
        out["tool_calls"] = [c["name"] for c in (m.tool_calls or [])]
        out["usage"] = {"input_tokens": m.input_tokens, "output_tokens": m.output_tokens}
    return out


def action_out(a: AssistantPendingAction) -> dict:
    status = a.status
    if status == "PENDING" and now() >= a.expires_at:
        status = "EXPIRED"
    return {
        "id": str(a.id),
        "action_type": a.action_type,
        "status": status,
        "summary": a.summary,
        "expires_at": a.expires_at,
        "result": a.result,
        "created_at": a.created_at,
        "order_id": str(a.order_id),
    }


def conversation_out(c: AssistantConversation) -> dict:
    return {"id": str(c.id), "title": c.title, "created_at": c.created_at, "updated_at": c.updated_at}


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
        .where(AssistantMessage.conversation_id == conv.id)
        .order_by(AssistantMessage.id)
    )
    actions = await db.scalars(
        select(AssistantPendingAction)
        .where(AssistantPendingAction.conversation_id == conv.id)
        .order_by(AssistantPendingAction.created_at)
    )
    return ok(
        {
            **conversation_out(conv),
            "messages": [message_out(m) for m in messages],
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


@router.post("/actions/{action_id}/confirm", dependencies=[Configured])
async def confirm_action(action_id: uuid.UUID, user: User, db: DBSessionDep):
    action = await assistant_actions.confirm(db, user, action_id)
    return ok(action_out(action))


@router.post("/actions/{action_id}/reject", dependencies=[Configured])
async def reject_action(action_id: uuid.UUID, user: User, db: DBSessionDep):
    return ok(action_out(await assistant_actions.reject(db, user, action_id)))
