"""Fixtures for assistant tests: a scripted model, fake embeddings and a serialised session factory."""

import asyncio
from contextlib import asynccontextmanager

import pytest

from app.agent.deps import get_embedding_client, get_llm, get_session_factory
from app.agent.embeddings import FakeEmbeddingClient
from app.agent.llm import ScriptedLLMClient


@pytest.fixture
def llm():
    return ScriptedLLMClient()


@pytest.fixture
def embedder():
    return FakeEmbeddingClient()


@pytest.fixture
def agent_sessions(session_factory):
    """All test sessions share one connection, so parallel tool reads must take turns."""
    lock = asyncio.Lock()

    @asynccontextmanager
    async def factory():
        async with lock, session_factory() as session:
            try:
                yield session
            finally:
                if session.in_transaction():
                    await session.commit()

    return factory


@pytest.fixture
def assistant_app(client, llm, embedder, agent_sessions):
    app = client._transport.app
    app.dependency_overrides[get_llm] = lambda: llm
    app.dependency_overrides[get_embedding_client] = lambda: embedder
    app.dependency_overrides[get_session_factory] = lambda: agent_sessions
    return client
