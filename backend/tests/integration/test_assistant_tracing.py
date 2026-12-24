"""Spec 04, Req 2: span tree, attributes and content redaction (in-memory exporter)."""

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.agent import telemetry as tm
from app.agent.providers import LLMError
from app.agent.providers.fakes import call, reply
from app.core.config import get_settings
from tests.integration.agent_fixtures import agent_sessions, assistant_app, embedder, llm  # noqa: F401
from tests.integration.conftest import auth, login

A = "/api/v1/assistant"


@pytest.fixture
def spans():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tm.configure(provider)
    yield exporter
    tm.configure(None)


@pytest.fixture
async def chat(assistant_app, world):
    tok = await login(assistant_app, world.orderer.email)
    conv = (await assistant_app.post(f"{A}/conversations", headers=auth(tok))).json()["result"]["id"]

    async def send(text: str):
        return await assistant_app.post(
            f"{A}/conversations/{conv}/messages", headers=auth(tok), json={"text": text}
        )

    send.conversation, send.token, send.client = conv, tok, assistant_app
    return send


def by_name(exporter):
    out: dict[str, list] = {}
    for s in exporter.get_finished_spans():
        out.setdefault(s.name, []).append(s)
    return out


async def test_span_tree_and_attributes(chat, llm, spans, world):
    llm.queue(
        call(("list_delivery_locations", {"text": "Location A"})),
        call(("create_draft_order", {"location_code": "LOC-A", "delivery_date": "2027-03-09"})),
        reply("Done."),
    )
    body = (await chat("Make an order")).json()["result"]
    named = by_name(spans)
    (turn,) = named["assistant.turn"]
    chats = named["gen_ai.chat"]
    assert len(chats) == 3 and all(c.parent.span_id == turn.context.span_id for c in chats)
    (read,) = named["tool.list_delivery_locations"]
    (write,) = named["tool.create_draft_order"]
    assert read.parent.span_id == turn.context.span_id
    a = turn.attributes
    assert a[tm.TURN_ID] == body["turn_id"] and a[tm.GEN_AI_CONVERSATION_ID] == chat.conversation
    assert a[tm.USER_ID] == world.orderer.id and a[tm.PROMPT_VERSION] and a[tm.TOOLSET_VERSION]
    assert a[tm.TURN_STATUS] == "COMPLETED" and a[tm.GEN_AI_INPUT_TOKENS] == 30
    assert tm.REQUEST_ID in a
    c = chats[0].attributes
    assert c[tm.GEN_AI_OPERATION] == "chat" and c[tm.GEN_AI_REQUEST_MODEL] == "scripted"
    assert c[tm.GEN_AI_FINISH_REASONS] == ("tool_calls",) and chats[-1].attributes[
        tm.GEN_AI_FINISH_REASONS
    ] == ("stop",)
    assert (c[tm.GEN_AI_INPUT_TOKENS], c[tm.GEN_AI_OUTPUT_TOKENS], c[tm.STEP]) == (10, 5, 1)
    assert read.attributes[tm.TOOL_KIND] == "read" and read.attributes[tm.TOOL_OUTCOME] == "ok"
    assert write.attributes[tm.TOOL_KIND] == "write" and write.attributes[tm.TOOL_OUTCOME] == "error"
    assert write.attributes[tm.ERROR_CODE] == "ORDER_CUTOFF_PASSED"
    # Content is off by default outside APP_ENV=local.
    for s in spans.get_finished_spans():
        assert not (set(s.attributes) & tm.CONTENT_ATTRIBUTES), s.name


async def test_content_only_when_enabled_and_redacted(chat, llm, spans, monkeypatch, world):
    monkeypatch.setattr(get_settings(), "assistant_trace_content", True)
    llm.queue(call(("list_delivery_locations", {})), reply("Here."))
    await chat("Where can I order? my email is someone@example.com")
    named = by_name(spans)
    first = named["gen_ai.chat"][0].attributes
    assert "Where can I order" in first[tm.GEN_AI_INPUT_MESSAGES]
    assert first[tm.GEN_AI_SYSTEM_INSTRUCTIONS]
    tool = named["tool.list_delivery_locations"][0].attributes
    assert "LOC-A" in tool[tm.GEN_AI_TOOL_RESULT]
    assert '"id"' not in tool[tm.GEN_AI_TOOL_RESULT] and world.orderer.email not in str(
        [dict(s.attributes) for s in spans.get_finished_spans()]
    )


async def test_failed_turn_span(chat, llm, spans):
    llm.queue(LLMError("down"))
    await chat("hello")
    (turn,) = by_name(spans)["assistant.turn"]
    assert turn.attributes[tm.TURN_STATUS] == "FAILED"
    assert turn.attributes[tm.ERROR_CODE] == "ASSISTANT_UPSTREAM_ERROR"
    assert turn.status.status_code.name == "ERROR"


def test_tracing_is_a_noop_without_an_endpoint(monkeypatch):
    monkeypatch.setattr(get_settings(), "otel_exporter_otlp_endpoint", "")
    assert tm.setup_tracing("test") is False
    with tm.tracer().start_as_current_span("x") as span:
        assert not span.is_recording()


async def test_streamed_turn_is_traced_too(chat, llm, spans):
    from app.agent import tasks as agent_tasks

    llm.queue(reply("Hi there"))
    res = await chat.client.post(
        f"{A}/conversations/{chat.conversation}/messages/stream",
        headers=auth(chat.token),
        json={"text": "hi"},
    )
    await agent_tasks.drain(5)
    assert res.status_code == 200
    named = by_name(spans)
    (chat_span,) = named["gen_ai.chat"]
    assert chat_span.attributes[tm.GEN_AI_REQUEST_STREAM] is True
    assert named["assistant.turn"][0].attributes[tm.TURN_STATUS] == "COMPLETED"
