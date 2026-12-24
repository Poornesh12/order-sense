"""Replay a recorded turn against the current prompt/tools and a (possibly different) model (spec 04, Req 3).

The model gets the same history and user message as the original turn, with the system prompt built for
the moment the turn started. Tool calls are answered from the recorded results when the tool name and
arguments match a recorded call; an unrecorded call stops the replay ("diverged at step N"). With
`live_tools`, unrecorded *read* tools run against the current database; write and confirm tools never run.

Nothing is persisted: the original conversation is never written to."""

import difflib
import json
import time
import uuid
from dataclasses import dataclass, field

from app.agent import tools as tool_registry
from app.agent.prompts import PROMPT_VERSION, build_system_prompt
from app.agent.providers import ChatMessage, LLMClient, ToolCall
from app.agent.runner import SessionFactory, to_chat
from app.agent.timeline import TurnRecord, load_turn
from app.core.config import get_settings
from app.core.time import business_tz


class ReplayDiverged(Exception):
    def __init__(self, step: int, call: ToolCall, why: str):
        super().__init__(f"diverged at step {step}: {why} {call.name}({_canon(call.arguments)})")
        self.step, self.call, self.why = step, call, why


def _canon(args: dict | None) -> str:
    return json.dumps(args or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass
class ReplayStep:
    step: int
    text: str | None
    calls: list[tuple[str, dict, str]]  # (name, arguments, source: recorded | live)
    input_tokens: int
    output_tokens: int


@dataclass
class ReplayResult:
    turn_id: uuid.UUID
    original: TurnRecord
    model: str
    prompt_version: str
    steps: list[ReplayStep] = field(default_factory=list)
    final_reply: str | None = None
    diverged: ReplayDiverged | None = None
    seconds: float = 0.0

    @property
    def input_tokens(self) -> int:
        return sum(s.input_tokens for s in self.steps)

    @property
    def output_tokens(self) -> int:
        return sum(s.output_tokens for s in self.steps)

    def trajectory(self) -> list[str]:
        return [f"{name}({_canon(args)})" for s in self.steps for name, args, _ in s.calls]


class RecordedToolExecutor:
    """Answers tool calls from the original turn; optionally runs unrecorded read tools live."""

    def __init__(self, record: TurnRecord, ctx: tool_registry.ToolContext | None, live_reads: bool):
        self.recorded: dict[tuple[str, str], list[dict]] = {}
        for c in record.tool_calls():
            self.recorded.setdefault((c["name"], _canon(c["arguments"])), []).append(c["result"])
        self.ctx, self.live_reads = ctx, live_reads
        self.specs = {s.name: s for s in tool_registry.tools_for(ctx.actor)} if ctx else {}

    async def __call__(self, step: int, call: ToolCall) -> tuple[dict, str]:
        results = self.recorded.get((call.name, _canon(call.arguments)))
        if results:
            return (results.pop(0) if len(results) > 1 else results[0]), "recorded"
        spec = self.specs.get(call.name)
        if not self.live_reads:
            raise ReplayDiverged(step, call, "unrecorded call")
        if spec is None or spec.kind != "read":
            raise ReplayDiverged(step, call, "refusing to run a write/confirm tool live:")
        outcome = await tool_registry.execute(spec, self.ctx, call.arguments)
        return outcome.result, "live"


async def replay_turn(
    session_factory: SessionFactory,
    turn_id: uuid.UUID,
    llm: LLMClient,
    *,
    live_tools: bool = False,
    embedder=None,
) -> ReplayResult:
    from app.crud.users import to_current_user

    async with session_factory() as db:
        record = await load_turn(db, turn_id)
        actor = to_current_user(record.user)
    started_at = record.turn.started_at.astimezone(business_tz())
    system = build_system_prompt(actor, started_at)
    keep = get_settings().assistant_history_messages
    history = [*to_chat(record.history[-keep:]), ChatMessage("user", text=record.user_text)]
    declarations = [t.declaration() for t in tool_registry.tools_for(actor)]
    ctx = tool_registry.ToolContext(
        session_factory, actor, record.turn.conversation_id, uuid.uuid4(), None, embedder
    )
    execute = RecordedToolExecutor(record, ctx, live_tools)

    result = ReplayResult(turn_id, record, llm.model, PROMPT_VERSION)
    clock = time.perf_counter()
    for step in range(1, get_settings().assistant_max_steps + 1):
        response = await llm.generate(system, history, declarations)
        replay_step = ReplayStep(step, response.text, [], response.input_tokens, response.output_tokens)
        result.steps.append(replay_step)
        history.append(
            ChatMessage(
                "assistant",
                text=response.text,
                tool_calls=response.tool_calls,
                provider_state=response.provider_state,
            )
        )
        if not response.tool_calls:
            result.final_reply = response.text
            break
        try:
            for call in response.tool_calls:
                tool_result, source = await execute(step, call)
                replay_step.calls.append((call.name, call.arguments, source))
                history.append(
                    ChatMessage("tool", tool_call_id=call.id, tool_name=call.name, tool_result=tool_result)
                )
        except ReplayDiverged as exc:
            result.diverged = exc
            replay_step.calls.append((exc.call.name, exc.call.arguments, "diverged"))
            break
    result.seconds = round(time.perf_counter() - clock, 1)
    return result


def format_replay(r: ReplayResult, width: int = 60) -> str:
    """Side-by-side tool trajectory, both final replies and token usage."""
    t = r.original.turn
    original = [f"{c['name']}({_canon(c['arguments'])})" for c in r.original.tool_calls()]
    replayed = r.trajectory()
    lines = [
        f"Turn {t.id} · {r.original.user.full_name} · {t.started_at:%Y-%m-%d %H:%M}",
        f"User: {r.original.user_text}",
        "",
        f"{'ORIGINAL (' + t.model + ', prompt ' + t.prompt_version + ')':<{width}} | "
        f"REPLAY ({r.model}, prompt {r.prompt_version})",
        "-" * (width * 2 + 3),
    ]
    matcher = difflib.SequenceMatcher(a=original, b=replayed, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        left, right = original[i1:i2], replayed[j1:j2]
        mark = {"equal": " ", "replace": "~", "delete": "-", "insert": "+"}[tag]
        for k in range(max(len(left), len(right))):
            a = left[k] if k < len(left) else ""
            b = right[k] if k < len(right) else ""
            lines.append(f"{mark} {a[: width - 2]:<{width - 2}} | {b[:width]}")
    if not original and not replayed:
        lines.append(f"  {'(no tool calls)':<{width - 2}} | (no tool calls)")

    def indent(text: str | None) -> str:
        return "  " + (text or "—").replace("\n", "\n  ")

    lines += ["", "Final reply (original):", indent(r.original.final_reply), "Final reply (replay):"]
    lines.append(indent(r.final_reply))
    if r.diverged:
        lines.append(f"\n⚠ {r.diverged}")
    lines.append(
        f"\nTokens: original {t.input_tokens} in / {t.output_tokens} out ({t.steps} steps) · "
        f"replay {r.input_tokens} in / {r.output_tokens} out ({len(r.steps)} steps) · {r.seconds}s"
    )
    same = original == replayed and (r.final_reply or "").strip() == (r.original.final_reply or "").strip()
    lines.append("Result: identical trajectory and reply" if same else "Result: different")
    return "\n".join(lines)
