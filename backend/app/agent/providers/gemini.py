"""Google Gemini (google-genai SDK): chat via generate_content, and gemini-embedding-2."""

import asyncio
import json
from collections.abc import AsyncIterator, Sequence

from app.agent.providers.config import EmbeddingConfig, LLMConfig
from app.agent.providers.retry import TransientError, stream_with_retries, with_retries
from app.agent.providers.types import (
    EMBEDDING_DIM,
    ChatMessage,
    LLMChunk,
    LLMError,
    LLMQuotaError,
    LLMResponse,
    QueryCache,
    StreamDone,
    TextChunk,
    ToolCall,
    ToolCallChunk,
    ToolDeclaration,
)

# gemini-embedding-2 has no task-type setting; the task goes into the text (documented formats).
QUERY_PREFIX = "task: search result | query: {text}"
DOCUMENT_PREFIX = "title: {title} | text: {text}"
EMBED_BATCH = 100


def _retry_after_seconds(exc) -> int | None:
    """Read google.rpc.RetryInfo.retryDelay ("82040s") from a 429 error, if present."""
    details = getattr(exc, "details", None)
    items = details.get("error", {}).get("details", []) if isinstance(details, dict) else []
    for item in items:
        delay = item.get("retryDelay") if isinstance(item, dict) else None
        if isinstance(delay, str) and delay.endswith("s"):
            try:
                return int(float(delay[:-1]))
            except ValueError:
                return None
    return None


class GeminiLLMClient:
    """Full trimmed history on every call, function calling handled by us, `store=False`."""

    retries = 2

    def __init__(self, api_key: str, model: str, timeout_s: float = 60.0):
        from google import genai
        from google.genai import types

        self.types = types
        self.model = model
        self.timeout_s = timeout_s
        self.client = genai.Client(api_key=api_key)

    # -- mapping ---------------------------------------------------------------------------------

    def to_contents(self, messages: Sequence[ChatMessage]) -> list:
        t = self.types
        contents: list = []
        for m in messages:
            if m.role == "user":
                contents.append(t.Content(role="user", parts=[t.Part(text=m.text or "")]))
            elif m.role == "assistant":
                if m.provider_state:  # replay the model's own turn unchanged (keeps thought signatures)
                    contents.append(t.Content.model_validate_json(json.dumps(m.provider_state)))
                    continue
                parts = [t.Part(text=m.text)] if m.text else []
                parts += [
                    t.Part(function_call=t.FunctionCall(id=c.id, name=c.name, args=c.arguments))
                    for c in m.tool_calls
                ]
                contents.append(t.Content(role="model", parts=parts or [t.Part(text="")]))
            else:  # tool results of one step are merged into one user turn
                part = t.Part(
                    function_response=t.FunctionResponse(
                        id=m.tool_call_id, name=m.tool_name, response=m.tool_result or {}
                    )
                )
                last = contents[-1] if contents else None
                if (
                    last is not None
                    and last.role == "user"
                    and last.parts
                    and last.parts[0].function_response
                ):
                    last.parts.append(part)
                else:
                    contents.append(t.Content(role="user", parts=[part]))
        return contents

    def to_config(self, system: str, tools: Sequence[ToolDeclaration]):
        t = self.types
        declarations = [
            t.FunctionDeclaration(name=d.name, description=d.description, parameters_json_schema=d.parameters)
            for d in tools
        ]
        return t.GenerateContentConfig(
            system_instruction=system,
            tools=[t.Tool(function_declarations=declarations)] if tools else None,
            automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True),
            store=False,
            temperature=0.2,
        )

    def from_response(self, response) -> LLMResponse:
        candidate = (response.candidates or [None])[0]
        content = candidate.content if candidate else None
        texts, calls = [], []
        for i, part in enumerate((content.parts if content else None) or []):
            if part.thought:
                continue
            if part.function_call:
                fc = part.function_call
                calls.append(
                    ToolCall(id=fc.id or f"call_{i}", name=fc.name or "", arguments=dict(fc.args or {}))
                )
            elif part.text:
                texts.append(part.text)
        usage = response.usage_metadata
        return LLMResponse(
            text="".join(texts).strip() or None,
            tool_calls=calls,
            provider_state=json.loads(content.model_dump_json(exclude_none=True)) if content else None,
            input_tokens=(usage.prompt_token_count or 0) if usage else 0,
            output_tokens=((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0))
            if usage
            else 0,
            model=self.model,
        )

    # -- call ------------------------------------------------------------------------------------

    @staticmethod
    def _classify(exc: Exception) -> Exception:
        """Map an SDK error to TransientError (retry), LLMQuotaError or LLMError."""
        from google.genai import errors

        if isinstance(exc, TimeoutError | errors.ServerError):
            return TransientError(str(exc))
        if isinstance(exc, errors.ClientError):
            if getattr(exc, "code", None) != 429:
                return LLMError(f"Model request rejected: {exc}")
            retry_after = _retry_after_seconds(exc)
            if retry_after is not None and retry_after > 60:  # daily cap, not a burst limit
                return LLMQuotaError("Model quota exhausted", retry_after)
            return TransientError(str(exc))
        return exc

    async def generate(
        self, system: str, messages: Sequence[ChatMessage], tools: Sequence[ToolDeclaration]
    ) -> LLMResponse:
        from google.genai import errors

        contents, config = self.to_contents(messages), self.to_config(system, tools)

        async def attempt() -> LLMResponse:
            try:
                response = await asyncio.wait_for(
                    self.client.aio.models.generate_content(
                        model=self.model, contents=contents, config=config
                    ),
                    timeout=self.timeout_s,
                )
            except (TimeoutError, errors.APIError) as exc:
                raise self._classify(exc) from exc
            return self.from_response(response)

        return await with_retries(attempt, retries=self.retries)

    async def stream(
        self, system: str, messages: Sequence[ChatMessage], tools: Sequence[ToolDeclaration]
    ) -> AsyncIterator[LLMChunk]:
        contents, config = self.to_contents(messages), self.to_config(system, tools)
        async for chunk in stream_with_retries(
            lambda: self._stream_once(contents, config),
            retries=self.retries,
            is_visible=lambda c: isinstance(c, TextChunk),
        ):
            yield chunk

    async def _stream_once(self, contents, config) -> AsyncIterator[LLMChunk]:
        """generate_content_stream yields partial responses. Text parts are passed on as they arrive;
        all parts (thought signatures included) are kept and assembled into one response at the end,
        so the stored provider_state replays exactly like a non-streamed turn."""
        from google.genai import errors

        t = self.types
        parts: list = []
        usage = None
        try:
            async with asyncio.timeout(self.timeout_s):
                async for piece in await self.client.aio.models.generate_content_stream(
                    model=self.model, contents=contents, config=config
                ):
                    usage = piece.usage_metadata or usage
                    candidate = (piece.candidates or [None])[0]
                    for part in (candidate.content.parts if candidate and candidate.content else None) or []:
                        plain = part.text and not part.thought and not part.thought_signature
                        if plain and parts and parts[-1].text and not parts[-1].thought:
                            if not parts[-1].thought_signature:
                                parts[-1] = t.Part(text=parts[-1].text + part.text)
                            else:
                                parts.append(part)
                        else:
                            parts.append(part)
                        if part.text and not part.thought:
                            yield TextChunk(part.text)
        except (TimeoutError, errors.APIError) as exc:
            raise self._classify(exc) from exc
        if not parts:
            raise TransientError("empty response (no parts)")
        response = self.from_response(
            t.GenerateContentResponse(
                candidates=[t.Candidate(content=t.Content(role="model", parts=parts))], usage_metadata=usage
            )
        )
        for call in response.tool_calls:
            yield ToolCallChunk(call)
        yield StreamDone(response)


class GeminiEmbeddingClient:
    def __init__(self, api_key: str, model: str):
        from google import genai
        from google.genai import types

        self.types = types
        self.model = model
        self.client = genai.Client(api_key=api_key)
        self.cache = QueryCache()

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
        items = [DOCUMENT_PREFIX.format(title=title or "none", text=text) for title, text in texts]
        out: list[list[float]] = []
        for i in range(0, len(items), EMBED_BATCH):
            out.extend(await self._embed(items[i : i + EMBED_BATCH]))
        return out

    async def embed_query(self, text: str) -> list[float]:
        key = text.strip().lower()
        if (cached := self.cache.get(key)) is not None:
            return cached
        vector = (await self._embed([QUERY_PREFIX.format(text=text)]))[0]
        self.cache.put(key, vector)
        return vector


def build_llm(config: LLMConfig) -> GeminiLLMClient:
    return GeminiLLMClient(api_key=config.api_key, model=config.model, timeout_s=config.timeout_s)


def build_embedder(config: EmbeddingConfig) -> GeminiEmbeddingClient:
    return GeminiEmbeddingClient(api_key=config.api_key, model=config.model)
