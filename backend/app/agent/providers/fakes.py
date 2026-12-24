"""Deterministic stand-ins for tests and the eval dry run. Never call a network."""

import asyncio
import hashlib
import math
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.agent.providers.types import (
    EMBEDDING_DIM,
    ChatMessage,
    LLMChunk,
    LLMResponse,
    StreamDone,
    TextChunk,
    ToolCall,
    ToolCallChunk,
    ToolDeclaration,
)


@dataclass
class Pause:
    """Script item: the model call that reaches this item waits for `event` before taking the next one.
    Lets tests act (cancel, disconnect) while a step is 'in flight'."""

    event: asyncio.Event
    reached: asyncio.Event = field(default_factory=asyncio.Event)


class ScriptedLLMClient:
    """Returns queued responses in order and records every request it was sent.

    `stream()` splits each scripted text into `chunk_size`-character deltas (or the response's own
    `chunks`, see `reply(..., chunks=[...])`), then emits the tool calls and the full response."""

    def __init__(
        self, script: Sequence[LLMResponse | Exception | Pause] = (), model: str = "scripted", chunk_size=8
    ):
        self.script = list(script)
        self.model = model
        self.chunk_size = chunk_size
        self.requests: list[dict[str, Any]] = []

    def queue(self, *items: LLMResponse | Exception | Pause) -> None:
        self.script.extend(items)

    async def _next(self, system, messages, tools, streamed: bool) -> LLMResponse:
        self.requests.append(
            {
                "system": system,
                "messages": list(messages),
                "tools": [t.name for t in tools],
                "declarations": list(tools),
                "streamed": streamed,
            }
        )
        while self.script and isinstance(self.script[0], Pause):
            pause = self.script.pop(0)
            pause.reached.set()
            await pause.event.wait()
        if not self.script:
            raise AssertionError("ScriptedLLMClient ran out of responses")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def generate(
        self, system: str, messages: Sequence[ChatMessage], tools: Sequence[ToolDeclaration]
    ) -> LLMResponse:
        return await self._next(system, messages, tools, streamed=False)

    async def stream(
        self, system: str, messages: Sequence[ChatMessage], tools: Sequence[ToolDeclaration]
    ) -> AsyncIterator[LLMChunk]:
        response = await self._next(system, messages, tools, streamed=True)
        pieces = getattr(response, "chunks", None)
        if pieces is None and response.text:
            n = self.chunk_size
            pieces = [response.text[i : i + n] for i in range(0, len(response.text), n)]
        for piece in pieces or []:
            yield TextChunk(piece)
            await asyncio.sleep(0)
        for c in response.tool_calls:
            yield ToolCallChunk(c)
        yield StreamDone(response)


@dataclass
class ScriptedResponse(LLMResponse):
    """An LLMResponse with explicit stream chunks (their join must equal `text`)."""

    chunks: list[str] | None = None


def reply(
    text: str, input_tokens: int = 10, output_tokens: int = 5, chunks: list[str] | None = None
) -> LLMResponse:
    if chunks is not None:
        assert "".join(chunks) == text, "chunks must join to the text"
        return ScriptedResponse(text, [], None, input_tokens, output_tokens, "scripted", chunks)
    return LLMResponse(text, [], None, input_tokens, output_tokens, "scripted")


def call(
    *calls: tuple[str, dict],
    text: str | None = None,
    state: dict | None = None,
    input_tokens: int = 10,
    output_tokens: int = 5,
) -> LLMResponse:
    return LLMResponse(
        text,
        [ToolCall(f"c{i}-{name}", name, args) for i, (name, args) in enumerate(calls)],
        state,
        input_tokens,
        output_tokens,
        "scripted",
    )


class FakeEmbeddingClient:
    """Bag-of-words vectors: texts sharing words get similar vectors. `fixed` forces a known vector."""

    model = "fake-embedding"

    def __init__(self, fixed: dict[str, list[float]] | None = None):
        self.fixed = fixed or {}
        self.query_calls = 0

    @staticmethod
    def vector(text: str) -> list[float]:
        v = [0.0] * EMBEDDING_DIM
        for word in text.lower().replace(".", " ").replace(",", " ").split():
            v[int(hashlib.sha256(word.encode()).hexdigest(), 16) % EMBEDDING_DIM] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    async def embed_documents(self, texts: Sequence[tuple[str, str]]) -> list[list[float]]:
        return [self.fixed.get(text) or self.vector(f"{title} {text}") for title, text in texts]

    async def embed_query(self, text: str) -> list[float]:
        self.query_calls += 1
        return self.fixed.get(text) or self.vector(text)
