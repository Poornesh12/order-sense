"""The agent loop. One user message starts a Turn: call the model with the system prompt, recent history
and the user's tools; run the tools it asks for; send the results back; repeat until it answers in text
(at most ASSISTANT_MAX_STEPS model calls).

No database transaction is held while waiting for the model: every write is its own short transaction,
and the busy lock is a RUNNING row in assistant_turns (unique per conversation)."""

import asyncio
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import timedelta

from loguru import logger
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import tools as tool_registry
from app.agent.prompts import PROMPT_VERSION, build_system_prompt
from app.agent.providers import ChatMessage, EmbeddingClient, LLMClient, LLMError, LLMQuotaError, ToolCall
from app.core.config import get_settings
from app.core.database import transaction
from app.core.dependencies import CurrentUser
from app.core.errors_assistant import (
    AssistantDailyLimitError,
    AssistantQuotaExhaustedError,
    AssistantUpstreamError,
    ConversationBusyError,
)
from app.core.exceptions import NotFoundError
from app.core.logging import request_id_var
from app.core.time import business_tz, now
from app.models import AssistantConversation, AssistantMessage, AssistantPendingAction, AssistantTurn

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]
STALE_TURN = timedelta(minutes=5)
FULL_RESULT_WINDOW = 10  # tool results older than the last N messages are summarised


@dataclass
class TurnResult:
    turn_id: uuid.UUID
    status: str
    messages: list[AssistantMessage]
    pending_actions: list[AssistantPendingAction]
    input_tokens: int = 0
    output_tokens: int = 0
    changed_orders: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- history


def summarise_result(result: dict | None) -> dict:
    """Short stand-in for an old tool result: keep status/error and scalars, replace lists by counts."""
    if not result:
        return {"summary": "no result"}
    out: dict = {"summary": "older result (shortened)"}
    for k, v in result.items():
        if isinstance(v, list):
            out[f"{k}_count"] = len(v)
        elif isinstance(v, dict):
            out[k] = {kk: vv for kk, vv in v.items() if not isinstance(vv, list | dict)}
        else:
            out[k] = v
    return out


def to_chat(rows: list[AssistantMessage]) -> list[ChatMessage]:
    """DB rows → model history. Starts at a user message; old tool results are summarised."""
    start = next((i for i, r in enumerate(rows) if r.role in ("user", "system_note")), len(rows))
    rows = rows[start:]
    out: list[ChatMessage] = []
    for i, r in enumerate(rows):
        recent = i >= len(rows) - FULL_RESULT_WINDOW
        if r.role == "user":
            out.append(ChatMessage("user", text=r.text))
        elif r.role == "system_note":
            out.append(ChatMessage("user", text=f"[System note — not from the user] {r.text}"))
        elif r.role == "assistant":
            calls = [ToolCall(c["id"], c["name"], c.get("arguments", {})) for c in (r.tool_calls or [])]
            out.append(
                ChatMessage("assistant", text=r.text, tool_calls=calls, provider_state=r.provider_state)
            )
        elif r.role == "tool":
            out.append(
                ChatMessage(
                    "tool",
                    tool_call_id=r.tool_call_id,
                    tool_name=r.tool_name,
                    tool_result=r.tool_result if recent else summarise_result(r.tool_result),
                )
            )
    return out


def activity_label(name: str, result: dict | None) -> str:
    ok = bool(result and result.get("ok"))
    labels = {
        "list_delivery_locations": "Looked up locations",
        "get_delivery_dates": "Checked delivery dates",
        "get_location_menu": "Read the menu",
        "search_products": "Searched products",
        "get_suggestions": "Checked suggestions",
        "list_orders": "Listed orders",
        "get_order": "Opened order",
        "get_missing_orders": "Checked missing orders",
        "get_order_insights": "Looked at insights",
        "search_knowledge_base": "Searched policies",
        "create_draft_order": "Created draft",
        "update_draft_lines": "Updated draft",
        "copy_previous_order": "Copied previous order",
        "request_place_order": "Prepared place confirmation",
        "request_cancel_order": "Prepared cancel confirmation",
    }
    label = labels.get(name, name)
    if not ok and result:
        return f"{label} — {result.get('error', {}).get('code', 'failed')}"
    return label


# ---------------------------------------------------------------- runner


async def messages_today(db: AsyncSession, user_id: int) -> int:
    """User messages sent today (business timezone). One turn = one user message; turns use the app clock."""
    day_start = now().astimezone(business_tz()).replace(hour=0, minute=0, second=0, microsecond=0)
    return (
        await db.scalar(
            select(func.count())
            .select_from(AssistantTurn)
            .where(AssistantTurn.user_id == user_id, AssistantTurn.started_at >= day_start)
        )
        or 0
    )


class Runner:
    def __init__(self, session_factory: SessionFactory, llm: LLMClient, embedder: EmbeddingClient | None):
        self.session = session_factory
        self.llm = llm
        self.embedder = embedder
        self.settings = get_settings()

    async def _save(self, *rows) -> None:
        async with self.session() as db, transaction(db):
            db.add_all(rows)

    async def _start(
        self, conversation_id: uuid.UUID, actor: CurrentUser, text: str
    ) -> tuple[AssistantTurn, AssistantMessage]:
        async with self.session() as db, transaction(db):
            conv = await db.get(AssistantConversation, conversation_id, with_for_update=True)
            if conv is None or conv.user_id != actor.id or conv.deleted_at is not None:
                raise NotFoundError("Conversation not found")
            used = await messages_today(db, actor.id)
            if used >= self.settings.assistant_daily_message_limit:
                raise AssistantDailyLimitError(
                    "You've reached today's assistant message limit.",
                    {"limit": self.settings.assistant_daily_message_limit},
                )
            # Abandoned turns (crashed process) must not block the conversation forever.
            await db.execute(
                update(AssistantTurn)
                .where(
                    AssistantTurn.conversation_id == conversation_id,
                    AssistantTurn.status == "RUNNING",
                    AssistantTurn.started_at < now() - STALE_TURN,
                )
                .values(status="FAILED", error_code="ABANDONED", finished_at=now())
            )
        turn = AssistantTurn(
            id=uuid.uuid4(),
            conversation_id=conversation_id,
            user_id=actor.id,
            status="RUNNING",
            model=self.llm.model,
            prompt_version=PROMPT_VERSION,
            toolset_version=tool_registry.TOOLSET_VERSION,
            started_at=now(),
        )
        try:
            async with self.session() as db, transaction(db):
                db.add(turn)
        except IntegrityError:
            raise ConversationBusyError("The assistant is still working on your previous message.") from None
        user_msg = AssistantMessage(conversation_id=conversation_id, turn_id=turn.id, role="user", text=text)
        async with self.session() as db, transaction(db):
            db.add(user_msg)
            conv = await db.get(AssistantConversation, conversation_id)
            if conv.title == "New conversation":
                conv.title = text.strip().replace("\n", " ")[:60].strip()
            conv.updated_at = now()
        return turn, user_msg

    async def _history(self, conversation_id: uuid.UUID) -> list[ChatMessage]:
        async with self.session() as db:
            rows = list(
                await db.scalars(
                    select(AssistantMessage)
                    .where(AssistantMessage.conversation_id == conversation_id)
                    .order_by(AssistantMessage.id.desc())
                    .limit(self.settings.assistant_history_messages)
                )
            )
        return to_chat(list(reversed(rows)))

    async def run(self, conversation_id: uuid.UUID, actor: CurrentUser, text: str) -> TurnResult:
        turn, user_msg = await self._start(conversation_id, actor, text)
        result = TurnResult(turn.id, "RUNNING", [user_msg], [])
        try:
            await self._loop(turn, actor, result)
        except LLMQuotaError as exc:
            result.status = "FAILED"
            await self._finish(turn, result, error_code="ASSISTANT_QUOTA_EXHAUSTED")
            hours = round((exc.retry_after_s or 0) / 3600, 1)
            raise AssistantQuotaExhaustedError(
                "The assistant's model quota is used up for now. Your message was saved.",
                {"retry_after_seconds": exc.retry_after_s, "retry_after_hours": hours},
            ) from exc
        except LLMError as exc:
            result.status = "FAILED"
            await self._finish(turn, result, error_code="ASSISTANT_UPSTREAM_ERROR")
            raise AssistantUpstreamError(
                "The assistant service is unavailable right now. Your message was saved; try again.",
                {"turn_id": str(turn.id)},
            ) from exc
        except BaseException:
            result.status = "FAILED"
            await self._finish(turn, result, error_code="INTERNAL_ERROR")
            raise
        await self._finish(turn, result)
        return result

    async def _loop(self, turn: AssistantTurn, actor: CurrentUser, result: TurnResult) -> None:
        tools = tool_registry.tools_for(actor)
        declarations = [t.declaration() for t in tools]
        by_name = {t.name: t for t in tools}
        system = build_system_prompt(actor, now().astimezone(business_tz()))
        history = await self._history(turn.conversation_id)
        ctx = tool_registry.ToolContext(
            self.session, actor, turn.conversation_id, turn.id, request_id_var.get(), self.embedder
        )
        done: list[str] = []

        for step in range(1, self.settings.assistant_max_steps + 1):
            started = time.perf_counter()
            response = await self.llm.generate(system, history, declarations)
            turn.steps = step
            result.input_tokens += response.input_tokens
            result.output_tokens += response.output_tokens
            msg = AssistantMessage(
                conversation_id=turn.conversation_id,
                turn_id=turn.id,
                role="assistant",
                text=response.text,
                tool_calls=[
                    {"id": c.id, "name": c.name, "arguments": c.arguments} for c in response.tool_calls
                ]
                or None,
                provider_state=response.provider_state,
                model=response.model,
                prompt_version=PROMPT_VERSION,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
            await self._save(msg)
            result.messages.append(msg)
            history.append(
                ChatMessage(
                    "assistant",
                    text=response.text,
                    tool_calls=response.tool_calls,
                    provider_state=response.provider_state,
                )
            )
            if not response.tool_calls:
                result.status = "COMPLETED"
                return

            outcomes = await self._run_tools(response.tool_calls, by_name, ctx)
            tool_msgs, refs = [], []
            for call, outcome in zip(response.tool_calls, outcomes, strict=True):
                tool_msgs.append(
                    AssistantMessage(
                        conversation_id=turn.conversation_id,
                        turn_id=turn.id,
                        role="tool",
                        tool_call_id=call.id,
                        tool_name=call.name,
                        tool_result=outcome.result,
                        refs=outcome.refs or None,
                        text=activity_label(call.name, outcome.result),
                        duration_ms=outcome.duration_ms,
                    )
                )
                history.append(
                    ChatMessage("tool", tool_call_id=call.id, tool_name=call.name, tool_result=outcome.result)
                )
                if outcome.changed_order and outcome.changed_order not in result.changed_orders:
                    result.changed_orders.append(outcome.changed_order)
                refs.extend(outcome.refs)
                done.append(activity_label(call.name, outcome.result))
            await self._save(*tool_msgs)
            result.messages.extend(tool_msgs)
            msg.refs = None
            await self._collect_actions(refs, result)

        # Step limit reached without a final answer.
        result.status = "STEP_LIMIT"
        summary = "; ".join(dict.fromkeys(done)) or "nothing yet"
        fallback = AssistantMessage(
            conversation_id=turn.conversation_id,
            turn_id=turn.id,
            role="assistant",
            text=f"I couldn't finish that in one go. Here's what I did: {summary}. "
            "Tell me how you'd like to continue.",
            prompt_version=PROMPT_VERSION,
        )
        await self._save(fallback)
        result.messages.append(fallback)

    async def _run_tools(self, calls: list[ToolCall], by_name: dict, ctx) -> list:
        """Read tools run in parallel; write/confirm tools run one at a time, in the order requested."""
        outcomes: list = [None] * len(calls)

        async def run_one(i: int, call: ToolCall):
            spec = by_name.get(call.name)
            if spec is None:  # unknown or not permitted for this user
                outcomes[i] = tool_registry.ToolOutcome(
                    {
                        "ok": False,
                        "error": {
                            "code": "UNKNOWN_TOOL",
                            "message": f"No tool named {call.name}",
                            "details": {},
                        },
                    },
                    [],
                    0,
                )
                return
            outcomes[i] = await tool_registry.execute(spec, ctx, call.arguments)

        reads = [i for i, c in enumerate(calls) if by_name.get(c.name) and by_name[c.name].kind == "read"]
        await asyncio.gather(*(run_one(i, calls[i]) for i in reads))
        for i, call in enumerate(calls):
            if i not in reads:
                await run_one(i, call)
        return outcomes

    async def _collect_actions(self, refs: list[dict], result: TurnResult) -> None:
        ids = [uuid.UUID(r["key"]) for r in refs if r.get("type") == "pending_action"]
        if not ids:
            return
        async with self.session() as db:
            result.pending_actions.extend(
                await db.scalars(select(AssistantPendingAction).where(AssistantPendingAction.id.in_(ids)))
            )

    async def _finish(self, turn: AssistantTurn, result: TurnResult, error_code: str | None = None) -> None:
        try:
            async with self.session() as db, transaction(db):
                await db.execute(
                    update(AssistantTurn)
                    .where(AssistantTurn.id == turn.id)
                    .values(
                        status=result.status if result.status != "RUNNING" else "FAILED",
                        error_code=error_code,
                        steps=turn.steps or 0,
                        input_tokens=result.input_tokens,
                        output_tokens=result.output_tokens,
                        finished_at=now(),
                    )
                )
        except Exception:
            logger.exception("could not finish turn", turn_id=str(turn.id))
