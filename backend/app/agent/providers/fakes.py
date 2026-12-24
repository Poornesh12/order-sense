"""Deterministic stand-ins for tests and the eval dry run. Never call a network."""

import hashlib
import math
from collections.abc import Sequence
from typing import Any

from app.agent.providers.types import EMBEDDING_DIM, ChatMessage, LLMResponse, ToolCall, ToolDeclaration


class ScriptedLLMClient:
    """Returns queued responses in order and records every request it was sent."""

    def __init__(self, script: Sequence[LLMResponse | Exception] = (), model: str = "scripted"):
        self.script = list(script)
        self.model = model
        self.requests: list[dict[str, Any]] = []

    def queue(self, *items: LLMResponse | Exception) -> None:
        self.script.extend(items)

    async def generate(
        self, system: str, messages: Sequence[ChatMessage], tools: Sequence[ToolDeclaration]
    ) -> LLMResponse:
        self.requests.append({"system": system, "messages": list(messages), "tools": [t.name for t in tools]})
        if not self.script:
            raise AssertionError("ScriptedLLMClient ran out of responses")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def reply(text: str, input_tokens: int = 10, output_tokens: int = 5) -> LLMResponse:
    return LLMResponse(text, [], None, input_tokens, output_tokens, "scripted")


def call(*calls: tuple[str, dict], text: str | None = None, state: dict | None = None) -> LLMResponse:
    return LLMResponse(
        text,
        [ToolCall(f"c{i}-{name}", name, args) for i, (name, args) in enumerate(calls)],
        state,
        10,
        5,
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
