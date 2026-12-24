"""Embedding clients. Only this module knows the embedding API.

`gemini-embedding-2` has no task-type setting; the task goes into the text. The prefixes below are the
documented formats for retrieval (checked against Google's embeddings docs, Dec 2026).
"""

import asyncio
import hashlib
import math
import time
from collections.abc import Sequence
from typing import Protocol

from app.core.config import get_settings
from app.models.assistant import EMBEDDING_DIM

QUERY_PREFIX = "task: search result | query: {text}"
DOCUMENT_PREFIX = "title: {title} | text: {text}"
BATCH_SIZE = 100
QUERY_CACHE_TTL_S = 600


class EmbeddingClient(Protocol):
    model: str

    async def embed_documents(self, texts: Sequence[tuple[str, str]]) -> list[list[float]]:
        """`texts` = (title, text) pairs."""

    async def embed_query(self, text: str) -> list[float]: ...


class _QueryCache:
    def __init__(self) -> None:
        self._items: dict[str, tuple[float, list[float]]] = {}

    def get(self, key: str) -> list[float] | None:
        hit = self._items.get(key)
        if hit and time.monotonic() - hit[0] < QUERY_CACHE_TTL_S:
            return hit[1]
        self._items.pop(key, None)
        return None

    def put(self, key: str, value: list[float]) -> None:
        if len(self._items) > 2000:
            self._items.clear()
        self._items[key] = (time.monotonic(), value)


class GeminiEmbeddingClient:
    def __init__(self, api_key: str | None = None, model: str | None = None):
        from google import genai
        from google.genai import types

        settings = get_settings()
        self.types = types
        self.model = model or settings.gemini_embedding_model
        self.client = genai.Client(api_key=api_key or settings.gemini_api_key)
        self.cache = _QueryCache()

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        # gemini-embedding-2 is multimodal: a plain list of strings is read as ONE multi-part input and
        # returns a single vector. One Content per text gives one vector per text (verified live).
        t = self.types
        response = await asyncio.wait_for(
            self.client.aio.models.embed_content(
                model=self.model,
                contents=[t.Content(parts=[t.Part(text=x)]) for x in texts],
                config=t.EmbedContentConfig(output_dimensionality=EMBEDDING_DIM),
            ),
            timeout=60,
        )
        vectors = [list(e.values or []) for e in response.embeddings or []]
        if len(vectors) != len(texts) or any(len(v) != EMBEDDING_DIM for v in vectors):
            raise RuntimeError(f"embedding API returned {len(vectors)} vectors for {len(texts)} texts")
        return vectors

    async def embed_documents(self, texts: Sequence[tuple[str, str]]) -> list[list[float]]:
        out: list[list[float]] = []
        items = [DOCUMENT_PREFIX.format(title=title or "none", text=text) for title, text in texts]
        for i in range(0, len(items), BATCH_SIZE):
            out.extend(await self._embed(items[i : i + BATCH_SIZE]))
        return out

    async def embed_query(self, text: str) -> list[float]:
        key = text.strip().lower()
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        vector = (await self._embed([QUERY_PREFIX.format(text=text)]))[0]
        self.cache.put(key, vector)
        return vector


class LocalEmbeddingClient:
    """Embeddings computed in-process with fastembed (ONNX, CPU). Free, no API, no quota.

    BAAI/bge-base-en-v1.5 gives 768-dim vectors (matches the vector(768) columns). fastembed applies the
    model's own query/passage conventions via query_embed / passage_embed. The model (~200 MB) is
    downloaded once into EMBEDDING_CACHE_DIR (a Docker volume).
    """

    _models: dict[str, object] = {}

    def __init__(self, model: str | None = None, cache_dir: str | None = None):
        settings = get_settings()
        self.model = model or settings.local_embedding_model
        self.cache_dir = cache_dir or settings.embedding_cache_dir
        self.cache = _QueryCache()

    def _engine(self):
        from fastembed import TextEmbedding

        if self.model not in self._models:
            self._models[self.model] = TextEmbedding(self.model, cache_dir=self.cache_dir)
        return self._models[self.model]

    def _documents_sync(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._engine().passage_embed(texts, batch_size=32)]

    def _query_sync(self, text: str) -> list[float]:
        return next(iter(self._engine().query_embed([text]))).tolist()

    async def embed_documents(self, texts: Sequence[tuple[str, str]]) -> list[list[float]]:
        items = [f"{title}. {text}" if title else text for title, text in texts]
        vectors = await asyncio.to_thread(self._documents_sync, items)
        if len(vectors) != len(items) or any(len(v) != EMBEDDING_DIM for v in vectors):
            raise RuntimeError(f"{self.model} must produce {EMBEDDING_DIM}-dim vectors")
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        key = text.strip().lower()
        cached = self.cache.get(key)
        if cached is None:
            cached = await asyncio.to_thread(self._query_sync, text)
            self.cache.put(key, cached)
        return cached


class FakeEmbeddingClient:
    """Deterministic bag-of-words vectors: texts sharing words get similar vectors. For tests only.

    `fixed` maps an exact text to a vector, to force a known ranking.
    """

    model = "fake-embedding"

    def __init__(self, fixed: dict[str, list[float]] | None = None):
        self.fixed = fixed or {}
        self.query_calls = 0

    @staticmethod
    def vector(text: str) -> list[float]:
        v = [0.0] * EMBEDDING_DIM
        for word in text.lower().replace(".", " ").replace(",", " ").split():
            h = int(hashlib.sha256(word.encode()).hexdigest(), 16)
            v[h % EMBEDDING_DIM] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    async def embed_documents(self, texts: Sequence[tuple[str, str]]) -> list[list[float]]:
        return [self.fixed.get(text) or self.vector(f"{title} {text}") for title, text in texts]

    async def embed_query(self, text: str) -> list[float]:
        self.query_calls += 1
        return self.fixed.get(text) or self.vector(text)


_embedder: EmbeddingClient | None = None


def get_embedder() -> EmbeddingClient | None:
    """The process-wide embedding client (EMBEDDING_PROVIDER).

    None when it can't run; product search then falls back to keywords."""
    global _embedder
    settings = get_settings()
    if _embedder is None:
        if settings.embedding_provider == "local":
            _embedder = LocalEmbeddingClient()
        elif settings.gemini_api_key:
            _embedder = GeminiEmbeddingClient()
    return _embedder


def set_embedder(client: EmbeddingClient | None) -> None:
    global _embedder
    _embedder = client
