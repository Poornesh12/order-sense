"""OpenTelemetry tracing for assistant turns (spec 04, Req 2).

Span tree of one turn:

    assistant.turn                 conversation/turn/user/request ids, prompt_version, toolset_version, status
    ├─ gen_ai.chat  (per step)     gen_ai.* request/response model, usage tokens, finish reasons
    ├─ tool.<name>  (per call)     tool.kind, tool.outcome, error.code
    │   ├─ embedding.embed_query   cache_hit
    │   ├─ db.vector_search
    │   └─ <SQLAlchemy / httpx / botocore auto-instrumented spans>
    └─ …

Without OTEL_EXPORTER_OTLP_ENDPOINT nothing is set up and the OpenTelemetry API's no-op tracer is used
(no exporter, no processors: negligible overhead).

The GenAI semantic conventions are still evolving. Attribute names are pinned here, in one place,
against opentelemetry-semantic-conventions 0.67b2 (gen_ai.* as of that release)."""

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from loguru import logger
from opentelemetry import trace
from opentelemetry.trace import Span, Status, StatusCode, Tracer

from app.core.config import get_settings

SEMCONV_VERSION = "0.67b2"
TRACER_NAME = "ordersense.assistant"
MAX_CONTENT_CHARS = 8000

# ---- attribute names (GenAI semconv + our own assistant.* / tool.* names)
GEN_AI_OPERATION = "gen_ai.operation.name"
GEN_AI_PROVIDER = "gen_ai.provider.name"
GEN_AI_REQUEST_MODEL = "gen_ai.request.model"
GEN_AI_RESPONSE_MODEL = "gen_ai.response.model"
GEN_AI_INPUT_TOKENS = "gen_ai.usage.input_tokens"
GEN_AI_OUTPUT_TOKENS = "gen_ai.usage.output_tokens"
GEN_AI_FINISH_REASONS = "gen_ai.response.finish_reasons"
GEN_AI_CONVERSATION_ID = "gen_ai.conversation.id"
GEN_AI_REQUEST_STREAM = "gen_ai.request.stream"
GEN_AI_TOOL_NAME = "gen_ai.tool.name"
GEN_AI_TOOL_CALL_ID = "gen_ai.tool.call.id"
GEN_AI_INPUT_MESSAGES = "gen_ai.input.messages"  # content: only with ASSISTANT_TRACE_CONTENT
GEN_AI_OUTPUT_MESSAGES = "gen_ai.output.messages"
GEN_AI_SYSTEM_INSTRUCTIONS = "gen_ai.system_instructions"
GEN_AI_TOOL_ARGUMENTS = "gen_ai.tool.call.arguments"
GEN_AI_TOOL_RESULT = "gen_ai.tool.call.result"

TURN_ID = "assistant.turn_id"
USER_ID = "assistant.user_id"
REQUEST_ID = "assistant.request_id"
PROMPT_VERSION = "assistant.prompt_version"
TOOLSET_VERSION = "assistant.toolset_version"
TURN_STATUS = "assistant.turn.status"
STEP = "assistant.step"
TOOL_KIND = "tool.kind"
TOOL_OUTCOME = "tool.outcome"
ERROR_CODE = "error.code"

CONTENT_ATTRIBUTES = frozenset(
    {
        GEN_AI_INPUT_MESSAGES,
        GEN_AI_OUTPUT_MESSAGES,
        GEN_AI_SYSTEM_INSTRUCTIONS,
        GEN_AI_TOOL_ARGUMENTS,
        GEN_AI_TOOL_RESULT,
    }
)

_provider: trace.TracerProvider | None = None
_instrumented = False


def configure(provider: trace.TracerProvider | None) -> None:
    """Use this provider for assistant spans (tests pass one with an in-memory exporter; None resets)."""
    global _provider
    _provider = provider


def tracer() -> Tracer:
    return (_provider or trace.get_tracer_provider()).get_tracer(TRACER_NAME)


def trace_content() -> bool:
    """Prompt/response content goes into spans only when explicitly enabled (default: local env only)."""
    s = get_settings()
    return s.assistant_trace_content if s.assistant_trace_content is not None else s.app_env == "local"


def setup_tracing(service_name: str, app=None, engine=None) -> bool:
    """Export spans over OTLP/HTTP when OTEL_EXPORTER_OTLP_ENDPOINT is set; otherwise do nothing.

    Also auto-instruments FastAPI (`app`), SQLAlchemy (`engine`), httpx and botocore, so a turn that places
    an order shows the database work and the outbox write under its tool span."""
    endpoint = get_settings().otel_exporter_otlp_endpoint.rstrip("/")
    if not endpoint:
        return False
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces")))
    trace.set_tracer_provider(provider)
    instrument(app=app, engine=engine, provider=provider)
    logger.info("tracing enabled", endpoint=endpoint, service=service_name)
    return True


def instrument(app=None, engine=None, provider: trace.TracerProvider | None = None) -> None:
    global _instrumented
    from opentelemetry.instrumentation.botocore import BotocoreInstrumentor
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

    if app is not None:
        FastAPIInstrumentor.instrument_app(
            app, tracer_provider=provider, excluded_urls="health,metrics", exclude_spans=["receive", "send"]
        )
    if engine is not None:
        SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine, tracer_provider=provider)
    if not _instrumented:
        HTTPXClientInstrumentor().instrument(tracer_provider=provider)
        BotocoreInstrumentor().instrument(tracer_provider=provider)
        _instrumented = True


# ---------------------------------------------------------------- content


def _content(value: Any) -> str:
    """Redacted, size-capped JSON for content attributes (same redaction as tool results)."""
    from app.agent.tools.base import shape_result

    text = json.dumps(shape_result(value), default=str, separators=(",", ":"))
    return text if len(text) <= MAX_CONTENT_CHARS else text[:MAX_CONTENT_CHARS] + "…"


def messages_content(messages: Sequence) -> str:
    return _content(
        [
            {
                k: v
                for k, v in {
                    "role": m.role,
                    "text": m.text,
                    "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in m.tool_calls] or None,
                    "tool_name": m.tool_name,
                    "tool_result": m.tool_result,
                }.items()
                if v
            }
            for m in messages
        ]
    )


def set_content(span: Span, key: str, value: Any) -> None:
    if trace_content() and span.is_recording():
        span.set_attribute(key, value if isinstance(value, str) else _content(value))


# ---------------------------------------------------------------- spans


@contextmanager
def turn_span(turn, request_id: str | None) -> Iterator[Span]:
    with tracer().start_as_current_span(
        "assistant.turn",
        attributes={
            GEN_AI_OPERATION: "invoke_agent",
            GEN_AI_CONVERSATION_ID: str(turn.conversation_id),
            TURN_ID: str(turn.id),
            USER_ID: turn.user_id,
            REQUEST_ID: request_id or "",
            PROMPT_VERSION: turn.prompt_version,
            TOOLSET_VERSION: turn.toolset_version or "",
            GEN_AI_REQUEST_MODEL: turn.model,
        },
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        yield span


def finish_turn_span(
    span: Span, status: str, input_tokens: int, output_tokens: int, error: str | None
) -> None:
    span.set_attribute(TURN_STATUS, status)
    span.set_attribute(GEN_AI_INPUT_TOKENS, input_tokens)
    span.set_attribute(GEN_AI_OUTPUT_TOKENS, output_tokens)
    if error:
        span.set_attribute(ERROR_CODE, error)
        span.set_status(Status(StatusCode.ERROR, error))


@contextmanager
def model_span(model: str, step: int, streamed: bool) -> Iterator[Span]:
    with tracer().start_as_current_span(
        "gen_ai.chat",
        attributes={
            GEN_AI_OPERATION: "chat",
            GEN_AI_PROVIDER: get_settings().llm_provider,
            GEN_AI_REQUEST_MODEL: model,
            GEN_AI_REQUEST_STREAM: streamed,
            STEP: step,
        },
    ) as span:
        yield span


def finish_model_span(span: Span, response) -> None:
    span.set_attribute(GEN_AI_RESPONSE_MODEL, response.model)
    span.set_attribute(GEN_AI_INPUT_TOKENS, response.input_tokens)
    span.set_attribute(GEN_AI_OUTPUT_TOKENS, response.output_tokens)
    span.set_attribute(GEN_AI_FINISH_REASONS, ["tool_calls" if response.tool_calls else "stop"])


@contextmanager
def tool_span(name: str, kind: str, call_id: str, step: int) -> Iterator[Span]:
    with tracer().start_as_current_span(
        f"tool.{name}",
        attributes={
            GEN_AI_OPERATION: "execute_tool",
            GEN_AI_TOOL_NAME: name,
            GEN_AI_TOOL_CALL_ID: call_id,
            TOOL_KIND: kind,
            STEP: step,
        },
    ) as span:
        yield span


def finish_tool_span(span: Span, result: dict) -> None:
    if result.get("ok"):
        span.set_attribute(TOOL_OUTCOME, "ok")
        return
    code = (result.get("error") or {}).get("code", "FAILED")
    span.set_attribute(TOOL_OUTCOME, "error")
    span.set_attribute(ERROR_CODE, code)
    span.set_status(Status(StatusCode.ERROR, code))


@contextmanager
def embedding_span(model: str, cache_hit: bool) -> Iterator[Span]:
    with tracer().start_as_current_span(
        "embedding.embed_query",
        attributes={GEN_AI_OPERATION: "embeddings", GEN_AI_REQUEST_MODEL: model, "cache_hit": cache_hit},
    ) as span:
        yield span


@contextmanager
def vector_search_span(table: str, limit: int) -> Iterator[Span]:
    with tracer().start_as_current_span(
        "db.vector_search",
        attributes={"db.system": "postgresql", "db.collection.name": table, "limit": limit},
    ) as span:
        yield span


def query_cache_hit(embedder, text: str) -> bool:
    cache = getattr(embedder, "cache", None)
    return bool(cache is not None and cache.get(text.strip().lower()) is not None)
