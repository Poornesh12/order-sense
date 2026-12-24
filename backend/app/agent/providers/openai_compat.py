"""OpenAI-compatible Chat Completions with tools: OpenRouter, Ollama, Groq, OpenAI, vLLM, ...

OpenRouter extras, used when present: `models` (fallback routing when a free model is busy) and
`reasoning_details` (reasoning state sent back unchanged on the next call, like Gemini's thought
signatures).
"""

import json
import time
from collections.abc import Sequence

import httpx

from app.agent.providers.config import LLMConfig
from app.agent.providers.retry import TransientError, with_retries
from app.agent.providers.types import (
    ChatMessage,
    LLMError,
    LLMQuotaError,
    LLMResponse,
    ToolCall,
    ToolDeclaration,
)


def _reset_in_seconds(res: httpx.Response) -> float | None:
    """OpenRouter sends X-RateLimit-Reset as epoch milliseconds."""
    raw = res.headers.get("x-ratelimit-reset")
    try:
        return max(0.0, float(raw) / 1000 - time.time()) if raw else None
    except ValueError:
        return None


class OpenAICompatibleLLMClient:
    retries = 2

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str = "",
        fallbacks: Sequence[str] = (),
        headers: dict[str, str] | None = None,
        timeout_s: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.model = model
        self.fallbacks = [f for f in fallbacks if f != model]
        auth = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={**auth, **(headers or {})},
            timeout=timeout_s,
            transport=transport,
        )

    # -- mapping ---------------------------------------------------------------------------------

    @staticmethod
    def to_messages(system: str, messages: Sequence[ChatMessage]) -> list[dict]:
        out: list[dict] = [{"role": "system", "content": system}]
        for m in messages:
            if m.role == "user":
                out.append({"role": "user", "content": m.text or ""})
            elif m.role == "assistant":
                msg: dict = {"role": "assistant", "content": m.text or ""}
                if m.tool_calls:
                    msg["tool_calls"] = [
                        {
                            "id": c.id,
                            "type": "function",
                            "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                        }
                        for c in m.tool_calls
                    ]
                if m.provider_state and m.provider_state.get("reasoning_details"):
                    msg["reasoning_details"] = m.provider_state["reasoning_details"]
                out.append(msg)
            else:
                out.append(
                    {
                        "role": "tool",
                        "tool_call_id": m.tool_call_id,
                        "content": json.dumps(m.tool_result or {}, separators=(",", ":")),
                    }
                )
        return out

    def body(self, system: str, messages: Sequence[ChatMessage], tools: Sequence[ToolDeclaration]) -> dict:
        body: dict = {"model": self.model, "messages": self.to_messages(system, messages), "temperature": 0.2}
        if self.fallbacks:
            body["models"] = [self.model, *self.fallbacks]
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {"name": d.name, "description": d.description, "parameters": d.parameters},
                }
                for d in tools
            ]
            body["tool_choice"] = "auto"
        return body

    @staticmethod
    def _parse_arguments(raw) -> dict:
        try:
            args = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
        except (json.JSONDecodeError, TypeError, ValueError):
            return {"_invalid_json": str(raw)[:500]}  # tool validation reports this back to the model
        return args if isinstance(args, dict) else {"_invalid": raw}

    def from_response(self, data: dict) -> LLMResponse:
        if data.get("error"):
            raise TransientError(str(data["error"])[:300])
        choices = data.get("choices") or []
        if not choices:
            raise TransientError("empty response (no choices)")
        msg = choices[0].get("message") or {}
        calls = [
            ToolCall(
                id=c.get("id") or f"call_{i}",
                name=(c.get("function") or {}).get("name") or "",
                arguments=self._parse_arguments((c.get("function") or {}).get("arguments") or "{}"),
            )
            for i, c in enumerate(msg.get("tool_calls") or [])
        ]
        text = msg.get("content")
        if isinstance(text, list):  # some providers return content parts
            text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
        usage = data.get("usage") or {}
        return LLMResponse(
            text=(text or "").strip() or None,
            tool_calls=calls,
            provider_state={"reasoning_details": msg["reasoning_details"]}
            if msg.get("reasoning_details")
            else None,
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            model=data.get("model") or self.model,
        )

    # -- call ------------------------------------------------------------------------------------

    async def generate(
        self, system: str, messages: Sequence[ChatMessage], tools: Sequence[ToolDeclaration]
    ) -> LLMResponse:
        body = self.body(system, messages, tools)

        async def attempt() -> LLMResponse:
            try:
                res = await self.http.post("/chat/completions", json=body)
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                raise TransientError(f"{type(exc).__name__}: {exc}") from exc
            if res.status_code == 429:
                wait = _reset_in_seconds(res)
                if wait is not None and wait > 60:  # daily free-model cap, not a burst limit
                    raise LLMQuotaError("Model quota exhausted", int(wait))
                raise TransientError(f"429 rate limited: {res.text[:200]}")
            if res.status_code >= 500 or res.status_code in (408, 409):
                raise TransientError(f"{res.status_code}: {res.text[:200]}")
            if res.status_code >= 400:
                raise LLMError(f"Model request rejected ({res.status_code}): {res.text[:300]}")
            return self.from_response(res.json())

        return await with_retries(attempt, retries=self.retries)


def build_llm(config: LLMConfig) -> OpenAICompatibleLLMClient:
    assert config.base_url, "resolve_llm guarantees a base URL for openai_compat providers"
    return OpenAICompatibleLLMClient(
        base_url=config.base_url,
        model=config.model,
        api_key=config.api_key,
        fallbacks=config.fallbacks,
        headers=config.headers,
        timeout_s=config.timeout_s,
    )
