"""Our interface to the language model. Only this module knows the google-genai SDK's shapes.

We use `models.generate_content` with function declarations and send the full (trimmed) history on
every call, with server-side storage off (`store=False`): Postgres is the only memory. Swapping to the
Interactions API or another provider means changing this file only.
"""

import asyncio
import json
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from loguru import logger

from app.core.config import get_settings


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
    provider_state: dict | None = None  # opaque model turn to replay unchanged (e.g. thought signatures)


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
    model: str


class LLMError(Exception):
    """The model call failed after retries (maps to 502 ASSISTANT_UPSTREAM_ERROR)."""


class LLMQuotaError(LLMError):
    """The provider's quota is used up for a long time (e.g. a daily free-tier cap). Retrying won't help."""

    def __init__(self, message: str, retry_after_s: int | None = None):
        super().__init__(message)
        self.retry_after_s = retry_after_s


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


class LLMClient(Protocol):
    model: str

    async def generate(
        self, system: str, messages: Sequence[ChatMessage], tools: Sequence[ToolDeclaration]
    ) -> LLMResponse: ...


# ---------------------------------------------------------------- Gemini


class GeminiLLMClient:
    RETRIES = 2

    def __init__(self, api_key: str | None = None, model: str | None = None, timeout_s: float | None = None):
        from google import genai
        from google.genai import types

        settings = get_settings()
        self.types = types
        self.model = model or settings.gemini_model
        self.timeout_s = timeout_s or settings.gemini_timeout_s
        self.client = genai.Client(api_key=api_key or settings.gemini_api_key)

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
            else:  # tool result; consecutive results are merged into one user turn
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
        return t.GenerateContentConfig(
            system_instruction=system,
            tools=[
                t.Tool(
                    function_declarations=[
                        t.FunctionDeclaration(
                            name=d.name, description=d.description, parameters_json_schema=d.parameters
                        )
                        for d in tools
                    ]
                )
            ]
            if tools
            else None,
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
        state = json.loads(content.model_dump_json(exclude_none=True)) if content else None
        return LLMResponse(
            text="".join(texts).strip() or None,
            tool_calls=calls,
            provider_state=state,
            input_tokens=(usage.prompt_token_count or 0) if usage else 0,
            output_tokens=((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0))
            if usage
            else 0,
            model=self.model,
        )

    # -- call ------------------------------------------------------------------------------------

    async def generate(
        self, system: str, messages: Sequence[ChatMessage], tools: Sequence[ToolDeclaration]
    ) -> LLMResponse:
        from google.genai import errors

        contents, config = self.to_contents(messages), self.to_config(system, tools)
        last: Exception | None = None
        for attempt in range(self.RETRIES + 1):
            try:
                response = await asyncio.wait_for(
                    self.client.aio.models.generate_content(
                        model=self.model, contents=contents, config=config
                    ),
                    timeout=self.timeout_s,
                )
                return self.from_response(response)
            except (TimeoutError, errors.ServerError) as exc:
                last = exc
            except errors.ClientError as exc:
                if getattr(exc, "code", None) != 429:
                    raise LLMError(f"Model request rejected: {exc}") from exc
                retry_after = _retry_after_seconds(exc)
                if retry_after is not None and retry_after > 60:  # daily cap, not a burst limit: fail fast
                    raise LLMQuotaError("Model quota exhausted", retry_after) from exc
                last = exc
            if attempt < self.RETRIES:
                delay = (2**attempt) * random.uniform(0.8, 1.2)  # noqa: S311 - jitter
                logger.warning("model call failed, retrying", attempt=attempt + 1, error=str(last)[:200])
                await asyncio.sleep(delay)
        raise LLMError(f"Model unavailable after {self.RETRIES + 1} attempts: {last}")


# ---------------------------------------------------------------- scripted fake (tests)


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
