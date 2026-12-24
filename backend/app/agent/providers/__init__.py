"""Model providers behind two small interfaces (LLMClient, EmbeddingClient).

To add a provider: write a module with `build_llm(config)` and/or `build_embedder(config)`, add it to
`_LLM_KINDS` / `_EMBEDDING_KINDS` below, and (for a named preset) to `LLM_PRESETS` / `EMBEDDING_PRESETS`
in `config.py`. Nothing else in the app changes. Modules are imported lazily, so unused SDKs never load.
"""

import importlib

from app.agent.providers.config import (
    EMBEDDING_PRESETS,
    LLM_PRESETS,
    EmbeddingConfig,
    LLMConfig,
    ProviderConfigError,
    resolve_embeddings,
    resolve_llm,
)
from app.agent.providers.types import (
    EMBEDDING_DIM,
    ChatMessage,
    EmbeddingClient,
    LLMChunk,
    LLMClient,
    LLMError,
    LLMQuotaError,
    LLMResponse,
    StreamDone,
    TextChunk,
    ToolCall,
    ToolCallChunk,
    ToolDeclaration,
    chunks_from_response,
)

_LLM_KINDS = {"gemini": "app.agent.providers.gemini", "openai_compat": "app.agent.providers.openai_compat"}
_EMBEDDING_KINDS = {"local": "app.agent.providers.local", "gemini": "app.agent.providers.gemini"}


def create_llm(config: LLMConfig | None = None) -> LLMClient:
    """Build the chat client for the configured (or given) provider."""
    config = config or resolve_llm()
    if (missing := config.missing) is not None:
        raise ProviderConfigError(f"LLM provider {config.provider!r} needs {missing}")
    return importlib.import_module(_LLM_KINDS[config.kind]).build_llm(config)


def create_embedder(config: EmbeddingConfig | None = None) -> EmbeddingClient | None:
    """Build the embedding client, or None if it can't run (search then falls back to keywords)."""
    config = config or resolve_embeddings()
    if not config.configured:
        return None
    return importlib.import_module(_EMBEDDING_KINDS[config.kind]).build_embedder(config)


_embedder: EmbeddingClient | None = None
_embedder_loaded = False


def get_embedder() -> EmbeddingClient | None:
    """Process-wide embedding client (built once)."""
    global _embedder, _embedder_loaded
    if not _embedder_loaded:
        _embedder, _embedder_loaded = create_embedder(), True
    return _embedder


def describe() -> dict:
    """Safe summary for status endpoints and logs (never includes keys)."""
    llm, emb = resolve_llm(), resolve_embeddings()
    return {
        "llm": {
            "provider": llm.provider,
            "model": llm.model,
            "fallbacks": list(llm.fallbacks),
            "configured": llm.configured,
            "missing": llm.missing,
        },
        "embeddings": {
            "provider": emb.provider,
            "model": emb.model,
            "configured": emb.configured,
            "min_similarity": emb.min_similarity,
        },
    }


__all__ = [
    "EMBEDDING_DIM",
    "EMBEDDING_PRESETS",
    "LLM_PRESETS",
    "ChatMessage",
    "EmbeddingClient",
    "EmbeddingConfig",
    "LLMChunk",
    "LLMClient",
    "LLMConfig",
    "LLMError",
    "LLMQuotaError",
    "LLMResponse",
    "ProviderConfigError",
    "StreamDone",
    "TextChunk",
    "ToolCall",
    "ToolCallChunk",
    "ToolDeclaration",
    "chunks_from_response",
    "create_embedder",
    "create_llm",
    "describe",
    "get_embedder",
    "resolve_embeddings",
    "resolve_llm",
]
