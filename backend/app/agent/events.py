"""Turn events: what the runner reports while a turn runs (spec 04, Req 1.2).

Events are a *view* of the turn, not a second code path: the runner persists rows the same way whatever
sink it is given. The non-streaming endpoint uses NullSink; the SSE endpoint uses QueueSink and writes
each event as `event: <type>` / `data: <json>`."""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from typing import Any, ClassVar, Protocol


@dataclass
class TurnEvent:
    type: ClassVar[str] = "event"

    def data(self) -> dict[str, Any]:
        return asdict(self)

    def sse(self) -> str:
        return f"event: {self.type}\ndata: {json.dumps(self.data(), default=str, separators=(',', ':'))}\n\n"


@dataclass
class TurnStarted(TurnEvent):
    type: ClassVar[str] = "turn_started"
    turn_id: str
    conversation_id: str
    user_message: dict


@dataclass
class StepStarted(TurnEvent):
    type: ClassVar[str] = "step_started"
    step: int


@dataclass
class TextDelta(TurnEvent):
    type: ClassVar[str] = "text_delta"
    step: int
    text: str


@dataclass
class ToolCallStarted(TurnEvent):
    type: ClassVar[str] = "tool_call_started"
    step: int
    call_id: str
    name: str
    args_summary: str


@dataclass
class ToolCallFinished(TurnEvent):
    type: ClassVar[str] = "tool_call_finished"
    step: int
    call_id: str
    name: str
    ok: bool
    summary: str
    duration_ms: int
    error_code: str | None = None


@dataclass
class PendingActionCreated(TurnEvent):
    type: ClassVar[str] = "pending_action"
    action: dict


@dataclass
class TurnFinished(TurnEvent):
    """The last event of a successful turn. Carries the persisted messages so the client can replace its
    streamed preview with the stored rows (ids are needed for feedback)."""

    type: ClassVar[str] = "turn_finished"
    turn_id: str
    status: str
    usage: dict
    changed_orders: list[str] = field(default_factory=list)
    messages: list[dict] = field(default_factory=list)
    pending_actions: list[dict] = field(default_factory=list)


@dataclass
class TurnError(TurnEvent):
    type: ClassVar[str] = "error"
    code: str
    message: str
    details: dict = field(default_factory=dict)


class EventSink(Protocol):
    wants_text: bool  # True if the sink wants text deltas (the runner then streams model output)

    async def emit(self, event: TurnEvent) -> None: ...


class NullSink:
    wants_text = False

    async def emit(self, event: TurnEvent) -> None:
        return None


NULL_SINK = NullSink()


class ListSink:
    """Keeps every event (tests, replay)."""

    def __init__(self, wants_text: bool = True):
        self.wants_text = wants_text
        self.events: list[TurnEvent] = []

    async def emit(self, event: TurnEvent) -> None:
        self.events.append(event)


_CLOSED = object()


class QueueSink:
    """Unbounded queue between the turn task and the HTTP response. If the client goes away nobody reads
    the queue any more; the turn keeps running and its events are simply dropped with the sink."""

    wants_text = True

    def __init__(self) -> None:
        self.queue: asyncio.Queue = asyncio.Queue()

    async def emit(self, event: TurnEvent) -> None:
        self.queue.put_nowait(event)

    def close(self) -> None:
        self.queue.put_nowait(_CLOSED)

    async def events(self, keepalive_s: float) -> AsyncIterator[TurnEvent | None]:
        """Yield events until closed; yield None when nothing arrived for `keepalive_s` seconds."""
        while True:
            try:
                item = await asyncio.wait_for(self.queue.get(), timeout=keepalive_s)
            except TimeoutError:
                yield None
                continue
            if item is _CLOSED:
                return
            yield item
