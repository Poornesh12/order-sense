"""FastAPI dependencies for the assistant. Tests override these to inject fakes."""

from app.agent.providers import EmbeddingClient, LLMClient, create_llm, get_embedder, resolve_llm
from app.core.database import writer
from app.core.errors_assistant import AssistantNotConfiguredError

_llm: LLMClient | None = None


def get_llm() -> LLMClient:
    global _llm
    config = resolve_llm()
    if not config.configured:
        raise AssistantNotConfiguredError(
            f"The assistant isn't configured: provider {config.provider!r} needs {config.missing}."
        )
    if _llm is None:
        _llm = create_llm(config)
    return _llm


def get_embedding_client() -> EmbeddingClient | None:
    return get_embedder()


def get_session_factory():
    return writer().session
