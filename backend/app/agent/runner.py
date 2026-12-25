"""The agent loop. One user message starts a Turn: call the model with the system prompt, recent history
and the user's tools; run the tools it asks for; send the results back; repeat until it answers in text
(at most ASSISTANT_MAX_STEPS model calls).

While it runs, the loop reports TurnEvents to a sink (spec 04). Persistence never depends on the sink, so
streamed and non-streamed turns store identical rows. Cancellation is cooperative: checked before every
step and before every write/confirm tool, never in the middle of one.

No database transaction is held while waiting for the model: every write is its own short transaction,
and the busy lock is a RUNNING row in assistant_turns (unique per conversation)."""

import asyncio
import re
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import timedelta

from loguru import logger
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import telemetry
from app.agent import tools as tool_registry
from app.agent.events import (
    NULL_SINK,
    EventSink,
    PendingActionCreated,
    StepStarted,
    TextDelta,
    ToolCallFinished,
    ToolCallStarted,
    TurnError,
    TurnFinished,
    TurnStarted,
)
from app.agent.prompts import PROMPT_VERSION, build_system_prompt
from app.agent.providers import (
    ChatMessage,
    EmbeddingClient,
    LLMClient,
    LLMError,
    LLMQuotaError,
    LLMResponse,
    StreamDone,
    TextChunk,
    ToolCall,
    chunks_from_response,
)
from app.agent.tools.policy import CHAT_POLICY, ToolPolicy
from app.agent.views import action_out, message_out
from app.core import metrics
from app.core.config import get_settings
from app.core.database import transaction
from app.core.dependencies import CurrentUser
from app.core.errors_assistant import (
    AssistantDailyLimitError,
    AssistantQuotaExhaustedError,
    AssistantUpstreamError,
    ConversationBusyError,
)
from app.core.exceptions import AppError, NotFoundError
from app.core.logging import request_id_var
from app.core.time import business_tz, now
from app.models import AssistantConversation, AssistantMessage, AssistantPendingAction, AssistantTurn

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]
STALE_TURN = timedelta(minutes=5)
FULL_RESULT_WINDOW = 10  # tool results older than the last N messages are summarised


@dataclass(frozen=True)
class TurnConfig:
    """How a run differs from a plain chat turn (spec 05): kind, tool policy, prompt, limits, trigger."""

    kind: str = "chat"  # chat | subagent | autopilot | mcp
    policy: ToolPolicy | None = None  # None = CHAT_POLICY
    system: str | None = None  # replaces the chat system prompt (sub-agents, Autopilot)
    max_steps: int | None = None  # default ASSISTANT_MAX_STEPS
    token_budget: int | None = None  # default ASSISTANT_TURN_TOKEN_BUDGET
    trigger: str | None = None  # "autopilot": audited on every write
    parent_turn_id: uuid.UUID | None = None
    subagent_name: str | None = None
    idempotency_key: str | None = None
    use_history: bool = True  # False: the model sees only this run's own messages

    @property
    def effective_policy(self) -> ToolPolicy:
        return self.policy or CHAT_POLICY


class AlreadyRunError(Exception):
    """A run with the same idempotency key exists (Autopilot)."""


@dataclass
class TurnResult:
    turn_id: uuid.UUID
    status: str
    messages: list[AssistantMessage]
    pending_actions: list[AssistantPendingAction]
    input_tokens: int = 0
    output_tokens: int = 0
    changed_orders: list[str] = field(default_factory=list)
    error_code: str | None = None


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
        "build_route_drafts": "Built route drafts",
        "request_place_orders": "Prepared batch confirmation",
        "propose_draft_update": "Proposed draft changes",
        "save_memory": "Saved a preference",
        "forget_memory": "Forgot a preference",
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


async def tokens_today(db: AsyncSession, user_id: int) -> int:
    """Model tokens (input + output) used by the user's turns today (business timezone)."""
    day_start = now().astimezone(business_tz()).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(
        await db.scalar(
            select(
                func.coalesce(func.sum(AssistantTurn.input_tokens + AssistantTurn.output_tokens), 0)
            ).where(AssistantTurn.user_id == user_id, AssistantTurn.started_at >= day_start)
        )
        or 0
    )


def visible_in_chat():
    """Messages of sub-agent turns are stored in the parent conversation but are not part of the chat."""
    child_turns = select(AssistantTurn.id).where(AssistantTurn.parent_turn_id.is_not(None))
    return or_(AssistantMessage.turn_id.is_(None), AssistantMessage.turn_id.not_in(child_turns))


class Runner:
    def __init__(
        self,
        session_factory: SessionFactory,
        llm: LLMClient,
        embedder: EmbeddingClient | None,
        config: TurnConfig | None = None,
    ):
        self.session = session_factory
        self.llm = llm
        self.embedder = embedder
        self.config = config or TurnConfig()
        self.settings = get_settings()

    async def _save(self, *rows) -> None:
        async with self.session() as db, transaction(db):
            db.add_all(rows)

    async def start(
        self, conversation_id: uuid.UUID, actor: CurrentUser, text: str
    ) -> tuple[AssistantTurn, AssistantMessage]:
        """Checks limits, takes the conversation's busy lock (a RUNNING turn row) and stores the user
        message. Raises the API errors (404, 409 busy, 429 limit) before anything is streamed."""
        cfg = self.config
        async with self.session() as db, transaction(db):
            conv = await db.get(
                AssistantConversation, conversation_id, with_for_update=cfg.parent_turn_id is None
            )
            if conv is None or conv.user_id != actor.id or conv.deleted_at is not None:
                raise NotFoundError("Conversation not found")
            if cfg.idempotency_key and await db.scalar(
                select(AssistantTurn.id).where(AssistantTurn.idempotency_key == cfg.idempotency_key)
            ):
                raise AlreadyRunError(cfg.idempotency_key)
            used = await messages_today(db, actor.id)
            if cfg.kind == "chat" and used >= self.settings.assistant_daily_message_limit:
                raise AssistantDailyLimitError(
                    "You've reached today's assistant message limit.",
                    {"limit": self.settings.assistant_daily_message_limit, "limit_type": "messages"},
                )
            if await tokens_today(db, actor.id) >= self.settings.assistant_daily_token_limit:
                raise AssistantDailyLimitError(
                    "You've reached today's assistant usage limit.",
                    {"limit": self.settings.assistant_daily_token_limit, "limit_type": "tokens"},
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
            kind=cfg.kind,
            subagent_name=cfg.subagent_name,
            parent_turn_id=cfg.parent_turn_id,
            idempotency_key=cfg.idempotency_key,
            model=self.llm.model,
            prompt_version=PROMPT_VERSION,
            toolset_version=tool_registry.TOOLSET_VERSION,
            started_at=now(),
        )
        try:
            async with self.session() as db, transaction(db):
                db.add(turn)
        except IntegrityError:
            if cfg.idempotency_key:
                raise AlreadyRunError(cfg.idempotency_key) from None
            raise ConversationBusyError("The assistant is still working on your previous message.") from None
        user_msg = AssistantMessage(conversation_id=conversation_id, turn_id=turn.id, role="user", text=text)
        async with self.session() as db, transaction(db):
            db.add(user_msg)
            conv = await db.get(AssistantConversation, conversation_id)
            if conv.title == "New conversation" and cfg.kind == "chat":
                conv.title = text.strip().replace("\n", " ")[:60].strip()
            conv.updated_at = now()
        return turn, user_msg

    async def _history(self, conversation_id: uuid.UUID) -> list[ChatMessage]:
        async with self.session() as db:
            rows = list(
                await db.scalars(
                    select(AssistantMessage)
                    .where(AssistantMessage.conversation_id == conversation_id, visible_in_chat())
                    .order_by(AssistantMessage.id.desc())
                    .limit(self.settings.assistant_history_messages)
                )
            )
        return to_chat(list(reversed(rows)))

    async def run(
        self, conversation_id: uuid.UUID, actor: CurrentUser, text: str, sink: EventSink = NULL_SINK
    ) -> TurnResult:
        turn, user_msg = await self.start(conversation_id, actor, text)
        return await self.execute(turn, user_msg, actor, sink)

    async def execute(
        self, turn: AssistantTurn, user_msg: AssistantMessage, actor: CurrentUser, sink: EventSink = NULL_SINK
    ) -> TurnResult:
        """Run a started turn to the end. Errors are reported to the sink, stored on the turn and raised."""
        result = TurnResult(turn.id, "RUNNING", [user_msg], [])
        with telemetry.turn_span(turn, request_id_var.get()) as span:
            try:
                return await self._execute(turn, user_msg, actor, sink, result)
            finally:
                telemetry.finish_turn_span(
                    span, result.status, result.input_tokens, result.output_tokens, result.error_code
                )
                metrics.turn_finished(result.status, turn.steps or 0)

    async def _execute(
        self, turn: AssistantTurn, user_msg: AssistantMessage, actor: CurrentUser, sink: EventSink, result
    ) -> TurnResult:
        clock_start = time.perf_counter()
        await sink.emit(TurnStarted(str(turn.id), str(turn.conversation_id), message_out(user_msg)))
        try:
            await self._loop(turn, actor, result, sink)
        except LLMQuotaError as exc:
            hours = round((exc.retry_after_s or 0) / 3600, 1)
            error: AppError = AssistantQuotaExhaustedError(
                "The assistant's model quota is used up for now. Your message was saved.",
                {"retry_after_seconds": exc.retry_after_s, "retry_after_hours": hours},
            )
            await self._fail(turn, result, clock_start, sink, error)
            raise error from exc
        except LLMError as exc:
            error = AssistantUpstreamError(
                "The assistant service is unavailable right now. Your message was saved; try again.",
                {"turn_id": str(turn.id)},
            )
            await self._fail(turn, result, clock_start, sink, error)
            raise error from exc
        except asyncio.CancelledError:  # process shutting down (drain timed out)
            result.status, result.error_code = "FAILED", "INTERRUPTED"
            await self._finish(turn, result, clock_start, error_code="INTERRUPTED")
            raise
        except BaseException:
            internal = AppError("Something went wrong while answering. Your message was saved.")
            internal.code = "INTERNAL_ERROR"
            await self._fail(turn, result, clock_start, sink, internal)
            raise
        await self._finish(turn, result, clock_start)
        await sink.emit(
            TurnFinished(
                turn_id=str(turn.id),
                status=result.status,
                usage={"input_tokens": result.input_tokens, "output_tokens": result.output_tokens},
                changed_orders=result.changed_orders,
                messages=[message_out(m) for m in result.messages],
                pending_actions=[action_out(a) for a in result.pending_actions],
            )
        )
        return result

    async def _fail(self, turn, result, clock_start, sink: EventSink, error: AppError) -> None:
        result.status, result.error_code = "FAILED", error.code
        await self._finish(turn, result, clock_start, error_code=error.code)
        await sink.emit(TurnError(error.code, error.message, error.details))

    async def cancel_requested(self, turn_id: uuid.UUID) -> bool:
        async with self.session() as db:
            requested = await db.scalar(
                select(AssistantTurn.cancel_requested_at).where(AssistantTurn.id == turn_id)
            )
        return requested is not None

    async def _memories(self, turn: AssistantTurn, actor: CurrentUser, text: str) -> str:
        """Remembered preferences for this turn (spec 05, Req 8.4), rendered as delimited data."""
        from app.agent import memory
        from app.models import DeliveryLocation

        try:
            vector = await self.embedder.embed_query(text) if self.embedder is not None and text else None
        except Exception:  # embeddings unavailable: location memories still apply
            vector = None
        async with self.session() as db, transaction(db):
            refs = await db.scalars(
                select(AssistantMessage.refs).where(
                    AssistantMessage.conversation_id == turn.conversation_id,
                    AssistantMessage.refs.is_not(None),
                )
            )
            ids = {int(r["key"]) for rs in refs for r in rs or [] if r.get("type") == "location"}
            codes = set(re.findall(r"\b[A-Z]{2,5}-[A-Z0-9]{2,10}\b", text.upper()))
            if codes:
                ids |= set(
                    await db.scalars(select(DeliveryLocation.id).where(DeliveryLocation.code.in_(codes)))
                )
            names = [w for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in memory._STOP]
            if names:
                for loc_id, name in (
                    await db.execute(select(DeliveryLocation.id, DeliveryLocation.name))
                ).all():
                    if any(n in name.lower() for n in names):
                        ids.add(loc_id)
            found = await memory.retrieve(db, actor, vector, sorted(ids))
        return memory.render(found)

    async def _call_model(self, system, history, declarations, sink: EventSink, step: int) -> LLMResponse:
        with telemetry.model_span(self.llm.model, step, sink.wants_text) as span:
            telemetry.set_content(span, telemetry.GEN_AI_SYSTEM_INSTRUCTIONS, system)
            telemetry.set_content(span, telemetry.GEN_AI_INPUT_MESSAGES, telemetry.messages_content(history))
            started = time.perf_counter()
            response = await self._model_response(system, history, declarations, sink, step)
            metrics.model_call(
                response.model, time.perf_counter() - started, response.input_tokens, response.output_tokens
            )
            telemetry.finish_model_span(span, response)
            telemetry.set_content(
                span,
                telemetry.GEN_AI_OUTPUT_MESSAGES,
                {
                    "text": response.text,
                    "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in response.tool_calls],
                },
            )
            return response

    async def _model_response(self, system, history, declarations, sink: EventSink, step: int) -> LLMResponse:
        """Stream when the sink shows text as it arrives; otherwise one plain call."""
        if not sink.wants_text:
            return await self.llm.generate(system, history, declarations)
        stream = getattr(self.llm, "stream", None)
        chunks = (
            stream(system, history, declarations)
            if stream is not None
            else chunks_from_response(await self.llm.generate(system, history, declarations))
        )
        final: LLMResponse | None = None
        async for chunk in chunks:
            if isinstance(chunk, TextChunk):
                await sink.emit(TextDelta(step, chunk.text))
            elif isinstance(chunk, StreamDone):
                final = chunk.response
        if final is None:
            raise LLMError("The model stream ended without a response")
        return final

    async def _loop(
        self,
        turn: AssistantTurn,
        actor: CurrentUser,
        result: TurnResult,
        sink: EventSink,
        history: list[ChatMessage] | None = None,
        start_step: int = 1,
    ) -> None:
        """The agent loop. `history` (when given) is used and extended in place, so a caller can continue
        a run (sub-agent output repair)."""
        cfg = self.config
        policy = cfg.effective_policy
        tools = tool_registry.tools_for(actor, policy)
        declarations = [t.declaration() for t in tools]
        by_name = {t.name: t for t in tools}
        system = cfg.system or build_system_prompt(actor, now().astimezone(business_tz()))
        user_msg = result.messages[0]
        if cfg.kind in ("chat", "autopilot"):
            system += await self._memories(turn, actor, user_msg.text or "")
        if history is None:
            history = (
                await self._history(turn.conversation_id)
                if cfg.use_history
                else [ChatMessage("user", text=user_msg.text)]
            )
        ctx = tool_registry.ToolContext(
            self.session,
            actor,
            turn.conversation_id,
            turn.id,
            request_id_var.get(),
            self.embedder,
            policy=policy,
            trigger=cfg.trigger,
            turn_kind=cfg.kind,
            llm=self.llm,
            user_message_id=user_msg.id,
            user_text=user_msg.text,
        )
        done: list[str] = []
        budget = cfg.token_budget or self.settings.assistant_turn_token_budget
        last_input = 0
        max_steps = cfg.max_steps or self.settings.assistant_max_steps

        for step in range(start_step, max_steps + 1):
            if await self.cancel_requested(turn.id):
                result.status = "CANCELLED"
                break
            # The next call re-sends at least the last call's input, so stop if it would cross the budget.
            if step > 1 and result.input_tokens + result.output_tokens + last_input > budget:
                result.status = "BUDGET_EXCEEDED"
                break
            await sink.emit(StepStarted(step))
            started_at, started = now(), time.perf_counter()
            response = await self._call_model(system, history, declarations, sink, step)
            turn.steps = step
            last_input = response.input_tokens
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
                step=step,
                started_at=started_at,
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

            tools_started_at = now()
            outcomes, cancelled = await self._run_tools(turn, response.tool_calls, by_name, ctx, sink, step)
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
                        step=step,
                        started_at=tools_started_at,
                        duration_ms=outcome.duration_ms,
                    )
                )
                history.append(
                    ChatMessage("tool", tool_call_id=call.id, tool_name=call.name, tool_result=outcome.result)
                )
                for number in [outcome.changed_order, *outcome.changed_orders]:
                    if number and number not in result.changed_orders:
                        result.changed_orders.append(number)
                refs.extend(outcome.refs)
                if outcome.result.get("error", {}).get("code") != "CANCELLED":
                    done.append(activity_label(call.name, outcome.result))
            await self._save(*tool_msgs)
            result.messages.extend(tool_msgs)
            for action in await self._collect_actions(refs, result):
                metrics.PENDING_ACTIONS.labels(action.action_type, "created").inc()
                await sink.emit(PendingActionCreated(action_out(action)))
            if cancelled:
                result.status = "CANCELLED"
                break
        else:
            result.status = "STEP_LIMIT"

        summary = "; ".join(dict.fromkeys(done)) or "nothing yet"
        if result.status == "CANCELLED":
            text = f"Stopped as you asked. Before stopping I did: {summary}."
        elif result.status == "BUDGET_EXCEEDED":
            text = (
                f"I stopped because this request reached its size limit. Here's what I did: {summary}. "
                "Ask me to continue, or split the request into smaller steps."
            )
        else:
            text = (
                f"I couldn't finish that in one go. Here's what I did: {summary}. "
                "Tell me how you'd like to continue."
            )
        fallback = AssistantMessage(
            conversation_id=turn.conversation_id,
            turn_id=turn.id,
            role="assistant",
            text=text,
            prompt_version=PROMPT_VERSION,
            step=turn.steps or 0,
            started_at=now(),
        )
        await self._save(fallback)
        result.messages.append(fallback)

    async def _run_tools(
        self, turn: AssistantTurn, calls: list[ToolCall], by_name: dict, ctx, sink: EventSink, step: int
    ) -> tuple[list, bool]:
        """Read tools run in parallel; write/confirm tools run one at a time, in the order requested.

        Before each write/confirm tool the cancel flag is checked; once cancelled, that tool and the ones
        after it are answered with a CANCELLED result without running (a started write always finishes).
        Returns the outcomes (one per call) and whether the turn was cancelled."""
        outcomes: list = [None] * len(calls)

        async def run_one(i: int, call: ToolCall):
            spec = by_name.get(call.name)
            await sink.emit(
                ToolCallStarted(step, call.id, call.name, tool_registry.args_summary(call.arguments))
            )
            if spec is None:  # unknown or not permitted for this user
                outcome = tool_registry.ToolOutcome(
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
            else:
                with telemetry.tool_span(call.name, spec.kind, call.id, step) as span:
                    telemetry.set_content(span, telemetry.GEN_AI_TOOL_ARGUMENTS, call.arguments)
                    outcome = await tool_registry.execute(spec, ctx, call.arguments)
                    telemetry.finish_tool_span(span, outcome.result)
                    metrics.tool_call(call.name, outcome.result, outcome.duration_ms / 1000)
                    telemetry.set_content(span, telemetry.GEN_AI_TOOL_RESULT, outcome.result)
            outcomes[i] = outcome
            ok = bool(outcome.result.get("ok"))
            await sink.emit(
                ToolCallFinished(
                    step,
                    call.id,
                    call.name,
                    ok,
                    activity_label(call.name, outcome.result),
                    outcome.duration_ms,
                    None if ok else outcome.result.get("error", {}).get("code"),
                )
            )

        reads = [i for i, c in enumerate(calls) if by_name.get(c.name) and by_name[c.name].kind == "read"]
        await asyncio.gather(*(run_one(i, calls[i]) for i in reads))
        cancelled = False
        for i, call in enumerate(calls):
            if i in reads:
                continue
            spec = by_name.get(call.name)
            if not cancelled and spec is not None and spec.kind != "read":
                cancelled = await self.cancel_requested(turn.id)
            if cancelled:
                outcomes[i] = tool_registry.ToolOutcome(
                    {
                        "ok": False,
                        "error": {"code": "CANCELLED", "message": "Stopped by the user", "details": {}},
                    },
                    [],
                    0,
                )
                continue
            await run_one(i, call)
        return outcomes, cancelled

    async def _collect_actions(self, refs: list[dict], result: TurnResult) -> list[AssistantPendingAction]:
        ids = [uuid.UUID(r["key"]) for r in refs if r.get("type") == "pending_action"]
        if not ids:
            return []
        async with self.session() as db:
            found = list(
                await db.scalars(select(AssistantPendingAction).where(AssistantPendingAction.id.in_(ids)))
            )
        result.pending_actions.extend(found)
        return found

    async def _finish(
        self, turn: AssistantTurn, result: TurnResult, clock_start: float, error_code: str | None = None
    ) -> None:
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
                        duration_ms=int((time.perf_counter() - clock_start) * 1000),
                    )
                )
        except Exception:
            logger.exception("could not finish turn", turn_id=str(turn.id))
