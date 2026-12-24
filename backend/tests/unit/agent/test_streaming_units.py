"""Spec 04: provider streaming, stream retries, events and the scripted fake."""

import asyncio
import json

import httpx
import pytest

from app.agent.events import QueueSink, StepStarted, TextDelta, TurnFinished
from app.agent.providers import LLMError, StreamDone, TextChunk, ToolCallChunk
from app.agent.providers.fakes import ScriptedLLMClient, call, reply
from app.agent.providers.openai_compat import OpenAICompatibleLLMClient
from app.agent.providers.retry import TransientError, stream_with_retries


def sse(*chunks: dict | str) -> bytes:
    lines = [": OPENROUTER PROCESSING"]
    for c in chunks:
        lines.append(f"data: {c if isinstance(c, str) else json.dumps(c)}")
    return ("\n\n".join(lines) + "\n\n").encode()


def client(handler) -> OpenAICompatibleLLMClient:
    c = OpenAICompatibleLLMClient(
        api_key="k",
        model="m:free",
        base_url="https://router.test/api/v1",
        transport=httpx.MockTransport(handler),
    )
    c.retries = 1
    return c


async def collect(stream):
    return [c async for c in stream]


async def test_openai_stream_text_tool_fragments_and_usage():
    seen = {}

    def handler(request: httpx.Request):
        seen["body"] = json.loads(request.content)
        body = sse(
            {"model": "m:free", "choices": [{"delta": {"content": "Let me "}}]},
            {"choices": [{"delta": {"content": "check."}}]},
            {
                "choices": [
                    {"delta": {"tool_calls": [{"index": 0, "id": "t1", "function": {"name": "get_order"}}]}}
                ]
            },
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '{"order_'}}]}}]},
            {
                "choices": [
                    {"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'number":"OS-1"}'}}]}}
                ]
            },
            {"choices": [{"delta": {"reasoning_details": [{"type": "reasoning.text", "text": "hm"}]}}]},
            {"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 9}},
            "[DONE]",
        )
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    chunks = await collect(client(handler).stream("sys", [], []))
    assert seen["body"]["stream"] is True and seen["body"]["stream_options"] == {"include_usage": True}
    assert [c.text for c in chunks if isinstance(c, TextChunk)] == ["Let me ", "check."]
    calls = [c.call for c in chunks if isinstance(c, ToolCallChunk)]
    assert [(c.id, c.name, c.arguments) for c in calls] == [("t1", "get_order", {"order_number": "OS-1"})]
    done = chunks[-1]
    assert isinstance(done, StreamDone)
    r = done.response
    assert (r.text, r.input_tokens, r.output_tokens, r.model) == ("Let me check.", 120, 9, "m:free")
    assert r.provider_state == {"reasoning_details": [{"type": "reasoning.text", "text": "hm"}]}


async def test_openai_stream_retries_before_output_but_not_after():
    attempts = {"n": 0}

    def flaky(request):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, content=sse({"choices": [{"delta": {"content": "ok"}}]}, "[DONE]"))

    chunks = await collect(client(flaky).stream("sys", [], []))
    assert attempts["n"] == 2 and chunks[-1].response.text == "ok"

    def broken_midway(request):
        attempts["n"] += 1
        return httpx.Response(
            200, content=sse({"choices": [{"delta": {"content": "par"}}]}, {"error": "boom"})
        )

    attempts["n"] = 0
    got: list = []
    with pytest.raises(LLMError):
        async for c in client(broken_midway).stream("sys", [], []):
            got.append(c)
    assert attempts["n"] == 1 and [c.text for c in got] == ["par"]  # no retry once text was shown


async def test_openai_stream_quota_is_not_retried():
    from app.agent.providers import LLMQuotaError

    def handler(request):
        import time

        reset = str(int((time.time() + 7200) * 1000))
        return httpx.Response(429, text="daily cap", headers={"x-ratelimit-reset": reset})

    with pytest.raises(LLMQuotaError):
        await collect(client(handler).stream("sys", [], []))


async def test_stream_with_retries_gives_up():
    async def always_fails():
        raise TransientError("nope")
        yield  # pragma: no cover

    with pytest.raises(LLMError, match="nope"):
        await collect(stream_with_retries(always_fails, retries=1, base_delay_s=0))


async def test_scripted_stream_chunks():
    llm = ScriptedLLMClient([reply("Hello there", chunks=["Hel", "lo there"]), call(("list_orders", {}))])
    first = await collect(llm.stream("s", [], []))
    assert [c.text for c in first if isinstance(c, TextChunk)] == ["Hel", "lo there"]
    second = await collect(llm.stream("s", [], []))
    assert isinstance(second[0], ToolCallChunk) and isinstance(second[-1], StreamDone)
    with pytest.raises(AssertionError):
        reply("abc", chunks=["a", "b"])


async def test_queue_sink_keepalive_and_sse_format():
    sink = QueueSink()
    got = []

    async def reader():
        async for ev in sink.events(keepalive_s=0.01):
            got.append(ev)
            if len(got) == 3:
                sink.close()

    task = asyncio.create_task(reader())
    await asyncio.sleep(0.03)
    await sink.emit(StepStarted(1))
    await asyncio.wait_for(task, 1)
    assert got[0] is None and isinstance(got[-1], StepStarted)
    assert TextDelta(1, "hi").sse() == 'event: text_delta\ndata: {"step":1,"text":"hi"}\n\n'
    finished = TurnFinished("t", "COMPLETED", {"input_tokens": 1, "output_tokens": 2})
    assert json.loads(finished.sse().split("data: ")[1])["status"] == "COMPLETED"


async def test_gemini_stream_assembles_parts_like_generate():
    from types import SimpleNamespace

    from google.genai import types as t

    from app.agent.providers.gemini import GeminiLLMClient

    llm = GeminiLLMClient(api_key="test-key", model="gemini-test")
    pieces = [
        t.GenerateContentResponse(
            candidates=[
                t.Candidate(content=t.Content(role="model", parts=[t.Part(text="thinking", thought=True)]))
            ]
        ),
        t.GenerateContentResponse(
            candidates=[t.Candidate(content=t.Content(role="model", parts=[t.Part(text="Checking ")]))]
        ),
        t.GenerateContentResponse(
            candidates=[t.Candidate(content=t.Content(role="model", parts=[t.Part(text="now.")]))]
        ),
        t.GenerateContentResponse(
            candidates=[
                t.Candidate(
                    content=t.Content(
                        role="model",
                        parts=[
                            t.Part(
                                function_call=t.FunctionCall(
                                    id="f1", name="list_orders", args={"status": "DRAFT"}
                                ),
                                thought_signature=b"sig",
                            )
                        ],
                    )
                )
            ],
            usage_metadata=t.GenerateContentResponseUsageMetadata(
                prompt_token_count=50, candidates_token_count=6, thoughts_token_count=4
            ),
        ),
    ]

    async def fake_stream(**kwargs):
        async def gen():
            for p in pieces:
                yield p

        return gen()

    llm.client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content_stream=fake_stream))
    )
    chunks = await collect(llm.stream("sys", [], []))
    assert [c.text for c in chunks if isinstance(c, TextChunk)] == ["Checking ", "now."]
    r = chunks[-1].response
    assert r.text == "Checking now." and [(c.name, c.arguments) for c in r.tool_calls] == [
        ("list_orders", {"status": "DRAFT"})
    ]
    assert (r.input_tokens, r.output_tokens) == (50, 10)
    parts = r.provider_state["parts"]
    assert [p.get("text") for p in parts] == ["thinking", "Checking now.", None]  # text merged, thought kept
    assert parts[-1]["thought_signature"]  # replayed unchanged on the next call
