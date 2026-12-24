"""Embeddings computed in-process with fastembed (ONNX on CPU): free, private, no quota.

The default BAAI/bge-base-en-v1.5 gives 768-dim vectors (the size of the vector columns). fastembed
applies the model's own query/passage conventions. The model (~200 MB) downloads once into the cache dir.
"""

import asyncio
from collections.abc import Sequence
from typing import ClassVar

from app.agent.providers.config import EmbeddingConfig
from app.agent.providers.types import EMBEDDING_DIM, QueryCache


class LocalEmbeddingClient:
    _engines: ClassVar[dict[str, object]] = {}  # loading a model takes seconds; share it per process

    def __init__(self, model: str, cache_dir: str):
        self.model = model
        self.cache_dir = cache_dir
        self.cache = QueryCache()

    def _engine(self):
        from fastembed import TextEmbedding

        if self.model not in self._engines:
            self._engines[self.model] = TextEmbedding(self.model, cache_dir=self.cache_dir)
        return self._engines[self.model]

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
        if (cached := self.cache.get(key)) is None:
            cached = await asyncio.to_thread(self._query_sync, text)
            self.cache.put(key, cached)
        return cached


def build_embedder(config: EmbeddingConfig) -> LocalEmbeddingClient:
    return LocalEmbeddingClient(model=config.model, cache_dir=config.cache_dir)
