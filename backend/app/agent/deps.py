"""FastAPI dependencies for the assistant. Tests override these to inject fakes."""

from app.agent.embeddings import EmbeddingClient, get_embedder
from app.agent.llm import GeminiLLMClient, LLMClient
from app.core.config import get_settings
from app.core.database import writer
from app.core.errors_assistant import AssistantNotConfiguredError

_llm: LLMClient | None = None


def get_llm() -> LLMClient:
    global _llm
    if not get_settings().assistant_configured:
        raise AssistantNotConfiguredError("The assistant isn't configured (no GEMINI_API_KEY).")
    if _llm is None:
        _llm = GeminiLLMClient()
    return _llm


def get_embedding_client() -> EmbeddingClient | None:
    return get_embedder()


def get_session_factory():
    return writer().session
