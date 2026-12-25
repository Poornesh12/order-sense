"""A recorded turn, loaded from Postgres: the source for the admin timeline, replay and
scenario-from-turn. Works without any tracing backend (spec 04, design decision 1)."""

import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.views import action_out
from app.core.exceptions import NotFoundError
from app.models import (
    AssistantConversation,
    AssistantFeedback,
    AssistantMessage,
    AssistantPendingAction,
    AssistantTurn,
    User,
)


@dataclass
class TurnRecord:
    turn: AssistantTurn
    user: User
    conversation: AssistantConversation
    messages: list[AssistantMessage]  # this turn's rows, in order (user message first)
    history: list[AssistantMessage]  # the conversation's rows before this turn
    actions: list[AssistantPendingAction] = field(default_factory=list)
    feedback: list[tuple[AssistantFeedback, User]] = field(default_factory=list)
    children: list[AssistantTurn] = field(default_factory=list)  # sub-agent runs started by this turn

    @property
    def user_text(self) -> str:
        return next((m.text or "" for m in self.messages if m.role == "user"), "")

    @property
    def final_reply(self) -> str | None:
        replies = [m for m in self.messages if m.role == "assistant" and m.text]
        return replies[-1].text if replies else None

    def tool_calls(self) -> list[dict]:
        """Every tool call with its recorded result, in order: {step, id, name, arguments, result}."""
        results = {m.tool_call_id: m for m in self.messages if m.role == "tool"}
        out = []
        for m in self.messages:
            if m.role != "assistant":
                continue
            for c in m.tool_calls or []:
                r = results.get(c["id"])
                out.append(
                    {
                        "step": m.step,
                        "id": c["id"],
                        "name": c["name"],
                        "arguments": c.get("arguments", {}),
                        "result": r.tool_result if r else None,
                        "duration_ms": r.duration_ms if r else None,
                    }
                )
        return out


async def load_turn(db: AsyncSession, turn_id: uuid.UUID) -> TurnRecord:
    turn = await db.get(AssistantTurn, turn_id)
    if turn is None:
        raise NotFoundError("Turn not found")
    user = await db.get(User, turn.user_id)
    conversation = await db.get(AssistantConversation, turn.conversation_id)
    # A chat's history excludes sub-agent messages; a sub-agent turn sees only its own.
    message_filter = visible_in_chat() if turn.kind != "subagent" else AssistantMessage.turn_id == turn.id
    rows = list(
        await db.scalars(
            select(AssistantMessage)
            .where(AssistantMessage.conversation_id == turn.conversation_id, message_filter)
            .order_by(AssistantMessage.id)
        )
    )
    first = next((i for i, m in enumerate(rows) if m.turn_id == turn.id), len(rows))
    messages = [m for m in rows if m.turn_id == turn.id]
    children = list(
        await db.scalars(
            select(AssistantTurn)
            .where(AssistantTurn.parent_turn_id == turn.id)
            .order_by(AssistantTurn.started_at)
        )
    )
    action_ids = [
        uuid.UUID(r["key"])
        for m in messages
        if m.role == "tool"
        for r in (m.refs or [])
        if r.get("type") == "pending_action"
    ]
    actions = (
        list(
            await db.scalars(
                select(AssistantPendingAction)
                .where(AssistantPendingAction.id.in_(action_ids))
                .order_by(AssistantPendingAction.created_at)
            )
        )
        if action_ids
        else []
    )
    feedback = list(
        (
            await db.execute(
                select(AssistantFeedback, User)
                .join(User, User.id == AssistantFeedback.user_id)
                .where(AssistantFeedback.message_id.in_([m.id for m in messages]))
            )
        ).all()
    )
    record = TurnRecord(
        turn, user, conversation, messages, rows[:first], actions, [tuple(f) for f in feedback]
    )
    record.children = children
    return record


def visible_in_chat():
    from app.agent.runner import visible_in_chat as chat_filter  # runner imports this module's users

    return chat_filter()


def timeline(rec: TurnRecord) -> dict:
    """Admin view: steps with their model call and tool calls (arguments and results), tokens, durations,
    errors, pending actions created and feedback."""
    t = rec.turn
    results = {m.tool_call_id: m for m in rec.messages if m.role == "tool"}
    steps = []
    for m in rec.messages:
        if m.role != "assistant":
            continue
        calls = []
        for c in m.tool_calls or []:
            r = results.get(c["id"])
            res = r.tool_result if r else None
            calls.append(
                {
                    "id": c["id"],
                    "name": c["name"],
                    "arguments": c.get("arguments", {}),
                    "ok": bool(res and res.get("ok")),
                    "error_code": (res or {}).get("error", {}).get("code")
                    if res and not res.get("ok")
                    else None,
                    "result": res,
                    "label": r.text if r else None,
                    "duration_ms": r.duration_ms if r else None,
                }
            )
        steps.append(
            {
                "step": m.step,
                "message_id": m.id,
                "started_at": m.started_at,
                "duration_ms": m.duration_ms,
                "model": m.model,
                "input_tokens": m.input_tokens,
                "output_tokens": m.output_tokens,
                "text": m.text,
                "tool_calls": calls,
                "synthetic": m.model is None,  # step-limit / cancel / budget closing message
            }
        )
    downs = [f for f, _ in rec.feedback if f.rating == "down"]
    summary = {
        "up": sum(1 for f, _ in rec.feedback if f.rating == "up"),
        "down": len(downs),
        "comment": next((f.comment for f in reversed(downs) if f.comment), None),
    }
    return {
        **turn_row(t, rec.user, rec.user_text, summary),
        "conversation_title": rec.conversation.title if rec.conversation else None,
        "cancel_requested_at": t.cancel_requested_at,
        "user_message": rec.user_text,
        "final_reply": rec.final_reply,
        "timeline": steps,
        "pending_actions": [action_out(a) for a in rec.actions],
        "subagents": [
            {
                "id": str(c.id),
                "name": c.subagent_name,
                "status": c.status,
                "steps": c.steps,
                "input_tokens": c.input_tokens,
                "output_tokens": c.output_tokens,
                "duration_ms": c.duration_ms,
            }
            for c in rec.children
        ],
        "ratings": [
            {
                "message_id": f.message_id,
                "rating": f.rating,
                "comment": f.comment,
                "user": {"id": u.id, "full_name": u.full_name},
                "created_at": f.updated_at,
            }
            for f, u in rec.feedback
        ],
    }


def turn_row(t: AssistantTurn, user: User | None, question: str | None, feedback: dict | None = None) -> dict:
    return {
        "id": str(t.id),
        "conversation_id": str(t.conversation_id),
        "user": {"id": user.id, "full_name": user.full_name, "email": user.email} if user else None,
        "status": t.status,
        "kind": t.kind,
        "subagent_name": t.subagent_name,
        "parent_turn_id": str(t.parent_turn_id) if t.parent_turn_id else None,
        "error_code": t.error_code,
        "steps": t.steps,
        "input_tokens": t.input_tokens,
        "output_tokens": t.output_tokens,
        "total_tokens": (t.input_tokens or 0) + (t.output_tokens or 0),
        "model": t.model,
        "prompt_version": t.prompt_version,
        "toolset_version": t.toolset_version,
        "started_at": t.started_at,
        "finished_at": t.finished_at,
        "duration_ms": t.duration_ms,
        "question": (question or "")[:160],
        "feedback": feedback or {"up": 0, "down": 0, "comment": None},
    }
