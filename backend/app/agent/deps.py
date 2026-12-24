"""FastAPI dependencies for the assistant. Tests override these to inject fakes."""

from app.agent.embeddings import EmbeddingClient, get_embedder
from app.agent.llm import LLMClient, make_llm_client
from app.core.config import get_settings
from app.core.database import writer
from app.core.errors_assistant import AssistantNotConfiguredError

_llm: LLMClient | None = None


def get_llm() -> LLMClient:
    global _llm
    if not get_settings().assistant_configured:
        key = "OPENROUTER_API_KEY" if get_settings().llm_provider == "openrouter" else "GEMINI_API_KEY"
        raise AssistantNotConfiguredError(f"The assistant isn't configured (no {key}).")
    if _llm is None:
        _llm = make_llm_client()
    return _llm


def get_embedding_client() -> EmbeddingClient | None:
    return get_embedder()


def get_session_factory():
    return writer().session
