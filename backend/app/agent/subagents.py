"""Sub-agents (spec 05, Req 1): a focused child run with its own prompt, a small context, a restricted tool
policy and its own step/token budget.

A sub-agent is the normal runner with a different TurnConfig: it is recorded as a child turn
(`kind=subagent`, `parent_turn_id`) in the parent's conversation (hidden from the chat, visible in the
admin timeline and nested in the parent's trace), runs as the parent's actor, and can never start further
sub-agents (depth 1). The parent gets back only the validated output, status and usage."""

import asyncio
import json
import re
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from pydantic import BaseModel, ValidationError

from app.agent.providers import ChatMessage
from app.agent.runner import Runner, TurnConfig, to_chat
from app.agent.tools.base import ToolContext
from app.agent.tools.policy import ToolPolicy
from app.core.config import get_settings
from app.core.database import transaction
from app.core.exceptions import AppError
from app.core.time import now
from app.models import AssistantMessage, AssistantTurn


@dataclass(frozen=True)
class SubAgentSpec:
    name: str
    system: Callable[[Any], str]  # system prompt for this input
    render_input: Callable[[Any], str]  # the task, as the child's only user message
    policy: Callable[[Any], ToolPolicy]
    output_model: type[BaseModel]
    max_steps: int = 4
    token_budget: int = 20_000


@dataclass
class SubAgentResult:
    ok: bool
    status: str  # the child turn's status, or an error code when it couldn't run
    output: dict | None = None
    error: str | None = None
    turn_id: uuid.UUID | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    steps: int = 0

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens


def parse_output(text: str | None, model: type[BaseModel]) -> dict:
    """The child's final answer must be one JSON object matching `model` (fenced or bare)."""
    raw = text or ""
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.S)
    match = fenced.group(1) if fenced else (re.search(r"\{.*\}", raw, re.S) or [None])[0]
    if match is None:
        raise ValueError("no JSON object in the answer")
    return model.model_validate(json.loads(match)).model_dump(mode="json")


async def run_subagent(parent: ToolContext, spec: SubAgentSpec, data: Any) -> SubAgentResult:
    if not parent.effective_policy.allow_subagents:
        return SubAgentResult(False, "SUBAGENTS_NOT_ALLOWED", error="SUBAGENTS_NOT_ALLOWED")
    if parent.llm is None:
        return SubAgentResult(False, "NO_MODEL", error="NO_MODEL")
    policy = replace(spec.policy(data), allow_subagents=False, allow_memory_writes=False)  # depth 1
    config = TurnConfig(
        kind="subagent",
        policy=policy,
        system=spec.system(data),
        max_steps=spec.max_steps,
        token_budget=spec.token_budget,
        trigger=parent.trigger,
        parent_turn_id=parent.turn_id,
        subagent_name=spec.name,
        use_history=False,
    )
    runner = Runner(parent.session, parent.llm, parent.embedder, config)
    try:
        turn, user_msg = await runner.start(parent.conversation_id, parent.actor, spec.render_input(data))
        result = await runner.execute(turn, user_msg, parent.actor)
    except AppError as exc:
        return SubAgentResult(False, "FAILED", error=exc.code)
    usage = {"input_tokens": result.input_tokens, "output_tokens": result.output_tokens, "steps": turn.steps}
    final = next((m.text for m in reversed(result.messages) if m.role == "assistant" and m.text), None)
    try:
        return SubAgentResult(
            True, result.status, parse_output(final, spec.output_model), None, turn.id, **usage
        )
    except (ValueError, ValidationError) as first:
        repaired, extra = await _repair(runner, turn, result.messages, str(first)[:400])
        usage["input_tokens"] += extra[0]
        usage["output_tokens"] += extra[1]
        try:
            output = parse_output(repaired, spec.output_model)
            return SubAgentResult(True, result.status, output, None, turn.id, **usage)
        except (ValueError, ValidationError):
            return SubAgentResult(False, result.status, None, "INVALID_SUBAGENT_OUTPUT", turn.id, **usage)


async def _repair(
    runner: Runner, turn: AssistantTurn, messages: list, error: str
) -> tuple[str | None, tuple]:
    """One extra model call, without tools, asking for the answer in the required schema."""
    note = (
        f"Your last answer was not valid ({error}). Reply with ONLY the JSON object in the required schema."
    )
    history = [*to_chat(messages), ChatMessage("user", text=note)]
    response = await runner.llm.generate(runner.config.system or "", history, [])
    async with runner.session() as db, transaction(db):
        db.add_all(
            [
                AssistantMessage(
                    conversation_id=turn.conversation_id, turn_id=turn.id, role="user", text=note
                ),
                AssistantMessage(
                    conversation_id=turn.conversation_id,
                    turn_id=turn.id,
                    role="assistant",
                    text=response.text,
                    model=response.model,
                    input_tokens=response.input_tokens,
                    output_tokens=response.output_tokens,
                    step=(turn.steps or 0) + 1,
                    started_at=now(),
                ),
            ]
        )
        row = await db.get(AssistantTurn, turn.id)
        row.input_tokens += response.input_tokens
        row.output_tokens += response.output_tokens
        row.steps = (row.steps or 0) + 1
    return response.text, (response.input_tokens, response.output_tokens)


async def run_many(
    parent: ToolContext, spec: SubAgentSpec, inputs: Sequence[Any], concurrency: int | None = None
) -> list[SubAgentResult]:
    """Run one sub-agent per input with bounded concurrency; results keep the input order."""
    semaphore = asyncio.Semaphore(concurrency or get_settings().assistant_subagent_concurrency)

    async def one(data):
        async with semaphore:
            return await run_subagent(parent, spec, data)

    return list(await asyncio.gather(*(one(d) for d in inputs)))
