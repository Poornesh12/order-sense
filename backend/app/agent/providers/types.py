"""Provider-neutral types. Everything outside `providers/` depends only on these."""

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from app.models.assistant import EMBEDDING_DIM

__all__ = [
    "EMBEDDING_DIM",
    "ChatMessage",
    "EmbeddingClient",
    "LLMClient",
    "LLMError",
    "LLMQuotaError",
    "LLMResponse",
    "QueryCache",
    "ToolCall",
    "ToolDeclaration",
]


# ---------------------------------------------------------------- chat


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class ChatMessage:
    role: Literal["user", "assistant", "tool"]
    text: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    tool_name: str | None = None
    tool_result: dict | None = None
    # Opaque provider data that must be sent back unchanged on the next call
    # (Gemini thought signatures, OpenRouter reasoning_details).
    provider_state: dict | None = None


@dataclass
class ToolDeclaration:
    name: str
    description: str
    parameters: dict  # JSON Schema


@dataclass
class LLMResponse:
    text: str | None
    tool_calls: list[ToolCall]
    provider_state: dict | None
    input_tokens: int
    output_tokens: int
    model: str  # the model that actually answered (may be a fallback)


class LLMClient(Protocol):
    model: str

    async def generate(
        self, system: str, messages: Sequence[ChatMessage], tools: Sequence[ToolDeclaration]
    ) -> LLMResponse: ...


class LLMError(Exception):
    """The model call failed after retries (the API returns 502 ASSISTANT_UPSTREAM_ERROR)."""


class LLMQuotaError(LLMError):
    """The provider's quota is used up for a long time (e.g. a daily free-tier cap); retrying won't help."""

    def __init__(self, message: str, retry_after_s: int | None = None):
        super().__init__(message)
        self.retry_after_s = retry_after_s


# ---------------------------------------------------------------- embeddings


class EmbeddingClient(Protocol):
    model: str

    async def embed_documents(self, texts: Sequence[tuple[str, str]]) -> list[list[float]]:
        """`texts` = (title, text) pairs; returns one EMBEDDING_DIM vector per pair."""

    async def embed_query(self, text: str) -> list[float]: ...


class QueryCache:
    """Small TTL cache for query embeddings (the same search is often repeated within a turn)."""

    def __init__(self, ttl_s: float = 600, max_items: int = 2000) -> None:
        self.ttl_s, self.max_items = ttl_s, max_items
        self._items: dict[str, tuple[float, list[float]]] = {}

    def get(self, key: str) -> list[float] | None:
        hit = self._items.get(key)
        if hit and time.monotonic() - hit[0] < self.ttl_s:
            return hit[1]
        self._items.pop(key, None)
        return None

    def put(self, key: str, value: list[float]) -> None:
        if len(self._items) >= self.max_items:
            self._items.clear()
        self._items[key] = (time.monotonic(), value)
