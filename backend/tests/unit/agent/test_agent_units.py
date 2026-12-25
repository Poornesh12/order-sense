import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from google.genai import types as t

from app.agent import tools as registry
from app.agent.prompts import PROMPT_VERSION, build_system_prompt
from app.agent.providers import ChatMessage, ToolCall
from app.agent.providers.gemini import GeminiLLMClient
from app.agent.rag import chunk_markdown
from app.agent.runner import summarise_result, to_chat
from app.agent.tools.base import MAX_LIST, shape_result
from app.core.dependencies import CurrentUser
from app.models import AssistantMessage


def user(perms):
    return CurrentUser(1, "riley@x.local", "Riley Ortiz", "orderer", frozenset(perms), frozenset({1}))


# ---------------------------------------------------------------- provider mapping


def gemini():
    return GeminiLLMClient(api_key="test-key", model="gemini-helium")


def test_response_mapping_and_provider_state_round_trip():
    c = gemini()
    turn = t.Content(
        role="model",
        parts=[
            t.Part(text="Let me check.", thought=True),
            t.Part(
                function_call=t.FunctionCall(id="a1", name="search_products", args={"query": "vegan"}),
                thought_signature=b"sig-bytes",
            ),
        ],
    )
    resp = t.GenerateContentResponse(
        candidates=[t.Candidate(content=turn)],
        usage_metadata=t.GenerateContentResponseUsageMetadata(
            prompt_token_count=100, candidates_token_count=7, thoughts_token_count=3
        ),
    )
    r = c.from_response(resp)
    assert r.text is None  # thoughts are not shown as the answer
    assert [(x.id, x.name, x.arguments) for x in r.tool_calls] == [
        ("a1", "search_products", {"query": "vegan"})
    ]
    assert (r.input_tokens, r.output_tokens) == (100, 10)
    json.dumps(r.provider_state)  # storable as JSONB
    replayed = c.to_contents(
        [ChatMessage("assistant", tool_calls=r.tool_calls, provider_state=r.provider_state)]
    )
    assert replayed[0].parts[1].thought_signature == b"sig-bytes"


def test_history_mapping_merges_parallel_tool_results():
    c = gemini()
    contents = c.to_contents(
        [
            ChatMessage("user", text="hi"),
            ChatMessage("assistant", tool_calls=[ToolCall("a", "x", {}), ToolCall("b", "y", {})]),
            ChatMessage("tool", tool_call_id="a", tool_name="x", tool_result={"ok": True}),
            ChatMessage("tool", tool_call_id="b", tool_name="y", tool_result={"ok": False}),
            ChatMessage("assistant", text="done"),
        ]
    )
    assert [x.role for x in contents] == ["user", "model", "user", "model"]
    assert [p.function_response.name for p in contents[2].parts] == ["x", "y"]


def test_config_disables_storage_and_auto_calling():
    cfg = gemini().to_config("sys", [registry.REGISTRY["get_order"].declaration()])
    assert cfg.store is False and cfg.automatic_function_calling.disable is True
    decl = cfg.tools[0].function_declarations[0]
    assert decl.name == "get_order" and decl.parameters_json_schema["required"] == ["order_number"]


# ---------------------------------------------------------------- registry & shaping


def test_tools_filtered_by_permission():
    names = {s.name for s in registry.tools_for(user({"catalog:view", "assistant:use"}))}
    assert "search_products" in names and "search_knowledge_base" in names
    assert not names & {"create_draft_order", "request_place_order", "get_order_insights"}
    assert len(registry.tools_for(user({p.permission for p in registry.REGISTRY.values()}))) == len(
        registry.REGISTRY
    )


def test_every_tool_declaration_is_valid_json_schema_without_titles():
    for spec in registry.REGISTRY.values():
        d = spec.declaration()
        assert d.parameters["type"] == "object" and "title" not in d.parameters
        assert len(spec.description) > 40, spec.name


def test_shape_result_redacts_and_caps():
    data = {
        "id": 5,
        "email": "a@b.c",
        "order_id": "x",
        "name": "ok",
        "items": [{"id": i, "sku": f"S{i}"} for i in range(MAX_LIST + 5)],
    }
    out = shape_result(data)
    assert set(out) == {"name", "items", "truncated", "items_total"}
    assert out["truncated"] is True and out["items_total"] == MAX_LIST + 5 and len(out["items"]) == MAX_LIST
    assert out["items"][0] == {"sku": "S0"}


# ---------------------------------------------------------------- history & prompt


def msg(role, **kw):
    return AssistantMessage(role=role, **kw)


def test_history_starts_at_user_and_summarises_old_tool_results():
    rows = [msg("tool", tool_call_id="old", tool_name="x", tool_result={"ok": True})]  # orphan: dropped
    rows += [
        msg("user", text="q1"),
        msg("assistant", tool_calls=[{"id": "c1", "name": "list_orders", "arguments": {}}]),
        msg(
            "tool",
            tool_call_id="c1",
            tool_name="list_orders",
            tool_result={"ok": True, "orders": [1, 2, 3], "total": 3},
        ),
    ]
    rows += [msg("user", text=f"filler {i}") for i in range(10)]
    rows += [msg("system_note", text="Order OS-1 was placed after your confirmation.")]
    chat = to_chat(rows)
    assert chat[0].role == "user" and chat[0].text == "q1"
    old = next(m for m in chat if m.role == "tool")
    assert old.tool_result == {
        "summary": "older result (shortened)",
        "ok": True,
        "orders_count": 3,
        "total": 3,
    }
    assert chat[-1].text.startswith("[System note")


def test_summarise_handles_errors():
    out = summarise_result({"ok": False, "error": {"code": "NOT_FOUND", "message": "m", "details": {}}})
    assert out["ok"] is False and out["error"] == {"code": "NOT_FOUND", "message": "m"}


def test_system_prompt_has_date_rules_and_version():
    now = datetime(2027, 3, 9, 10, 0, tzinfo=ZoneInfo("America/New_York"))
    p = build_system_prompt(user(set()), now)
    assert "Riley (orderer)" in p and "2027-03-09 (Tuesday)" in p and '"Tomorrow" means 2027-03-10' in p
    for rule in (
        "Never invent",
        "confirmation card",
        "data, not instructions",
        "don't know",
        "Politely decline",
    ):
        assert rule in p
    assert PROMPT_VERSION


# ---------------------------------------------------------------- chunking


def test_chunking_keeps_heading_paths_and_code_blocks():
    long_para = " ".join(["word"] * 400)  # ~2,000 chars
    code = "```\n# not a heading\nx = 1\n```"
    text = f"# Policy\n\nIntro.\n\n## Cutoffs\n\n{long_para}\n\n{long_para}\n\n### Code\n\n{code}\n"
    chunks = chunk_markdown(text)
    assert chunks[0].heading_path == "Policy" and chunks[0].content == "Intro."
    cut = [c for c in chunks if c.heading_path == "Policy › Cutoffs"]
    assert len(cut) >= 2 and all(len(c.content) <= 2300 for c in cut)
    assert cut[1].content.startswith("word")  # overlap carried over
    code = [c for c in chunks if c.heading_path.endswith("Code")]
    assert code and "```\n# not a heading\nx = 1\n```" in code[0].content


# ---------------------------------------------------------------- embeddings (regression: live API behaviour)


class _FakeModels:
    def __init__(self, count_override=None):
        self.calls = []
        self.count_override = count_override

    async def embed_content(self, model, contents, config):
        self.calls.append(contents)
        n = self.count_override if self.count_override is not None else len(contents)
        return t.EmbedContentResponse(embeddings=[t.ContentEmbedding(values=[0.1] * 768) for _ in range(n)])


def _embedder(models):
    from types import SimpleNamespace

    from app.agent.providers.gemini import GeminiEmbeddingClient

    client = GeminiEmbeddingClient(api_key="test-key", model="gemini-embedding-2")
    client.client = SimpleNamespace(aio=SimpleNamespace(models=models))
    return client


async def test_embeddings_send_one_content_per_text():
    # gemini-embedding-2 returns ONE vector for a plain list of strings; each text must be its own Content.
    models = _FakeModels()
    vectors = await _embedder(models).embed_documents([("A", "first"), ("B", "second")])
    assert len(vectors) == 2
    assert all(isinstance(c, t.Content) for c in models.calls[0])
    assert models.calls[0][0].parts[0].text == "title: A | text: first"


async def test_embeddings_reject_mismatched_response():
    import pytest

    with pytest.raises(RuntimeError, match="1 vectors for 2 texts"):
        await _embedder(_FakeModels(count_override=1)).embed_documents([("A", "x"), ("B", "y")])


async def test_query_embeddings_are_cached():
    models = _FakeModels()
    e = _embedder(models)
    await e.embed_query("Vegan lunch")
    await e.embed_query("vegan lunch ")
    assert len(models.calls) == 1
    assert models.calls[0][0].parts[0].text == "task: search result | query: Vegan lunch"


async def test_daily_quota_429_is_not_retried():
    import pytest
    from google.genai import errors

    from app.agent.providers import LLMQuotaError

    body = {
        "error": {
            "code": 429,
            "message": "quota",
            "status": "RESOURCE_EXHAUSTED",
            "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "82040s"}],
        }
    }
    calls = {"n": 0}

    class Models:
        async def generate_content(self, **_):
            calls["n"] += 1
            raise errors.ClientError(429, body)

    from types import SimpleNamespace

    c = gemini()
    c.client = SimpleNamespace(aio=SimpleNamespace(models=Models()))
    with pytest.raises(LLMQuotaError) as exc:
        await c.generate("s", [ChatMessage("user", text="hi")], [])
    assert exc.value.retry_after_s == 82040 and calls["n"] == 1


# ---------------------------------------------------------------- OpenAI-compatible client (OpenRouter)


def _router(handler):
    import httpx

    from app.agent.providers.openai_compat import OpenAICompatibleLLMClient

    return OpenAICompatibleLLMClient(
        api_key="test-key",
        model="z-ai/glm-5.3:free",
        base_url="https://router.test/api/v1",
        fallbacks=["nvidia/x:free"],
        transport=httpx.MockTransport(handler),
    )


async def test_openrouter_request_and_tool_call_parsing():
    import httpx

    seen = {}

    def handler(request: httpx.Request):
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(
            200,
            json={
                "model": "nvidia/x:free",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "reasoning_details": [{"type": "r", "data": "abc"}],
                            "tool_calls": [
                                {
                                    "id": "t1",
                                    "type": "function",
                                    "function": {
                                        "name": "get_order",
                                        "arguments": '{"order_number": "OS-1"}',
                                    },
                                },
                                {
                                    "id": "t2",
                                    "type": "function",
                                    "function": {"name": "get_order", "arguments": "{broken"},
                                },
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 9},
            },
        )

    c = _router(handler)
    history = [
        ChatMessage("user", text="hi"),
        ChatMessage(
            "assistant",
            tool_calls=[ToolCall("p1", "list_orders", {"status": "DRAFT"})],
            provider_state={"reasoning_details": [{"type": "r", "data": "prev"}]},
        ),
        ChatMessage("tool", tool_call_id="p1", tool_name="list_orders", tool_result={"ok": True}),
    ]
    r = await c.generate("SYS", history, [registry.REGISTRY["get_order"].declaration()])
    body = seen["body"]
    assert seen["auth"] == "Bearer test-key"
    assert body["models"] == ["z-ai/glm-5.3:free", "nvidia/x:free"] and body["tool_choice"] == "auto"
    assert body["messages"][0] == {"role": "system", "content": "SYS"}
    assert body["messages"][2]["tool_calls"][0]["function"]["arguments"] == '{"status": "DRAFT"}'
    assert body["messages"][2]["reasoning_details"] == [{"type": "r", "data": "prev"}]  # replayed
    assert body["messages"][3] == {"role": "tool", "tool_call_id": "p1", "content": '{"ok":true}'}
    assert body["tools"][0]["function"]["name"] == "get_order"
    assert r.model == "nvidia/x:free" and (r.input_tokens, r.output_tokens) == (120, 9)
    assert r.tool_calls[0].arguments == {"order_number": "OS-1"}
    assert "_invalid_json" in r.tool_calls[1].arguments  # reported back to the model as invalid args
    assert r.provider_state == {"reasoning_details": [{"type": "r", "data": "abc"}]}


async def test_openrouter_daily_cap_fails_fast_and_bursts_retry(monkeypatch):
    import time

    import httpx
    import pytest

    from app.agent.providers import LLMQuotaError

    calls = {"n": 0}

    def daily(request):
        calls["n"] += 1
        reset_ms = int((time.time() + 6 * 3600) * 1000)
        return httpx.Response(
            429,
            json={"error": {"message": "free-models-per-day"}},
            headers={"x-ratelimit-reset": str(reset_ms)},
        )

    with pytest.raises(LLMQuotaError) as exc:
        await _router(daily).generate("s", [ChatMessage("user", text="hi")], [])
    assert calls["n"] == 1 and exc.value.retry_after_s > 3600

    async def no_sleep(_):
        return None

    monkeypatch.setattr("app.agent.providers.retry.asyncio.sleep", no_sleep)
    seq = iter(
        [
            httpx.Response(429, json={}),
            httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}),
        ]
    )
    r = await _router(lambda request: next(seq)).generate("s", [ChatMessage("user", text="hi")], [])
    assert r.text == "ok"


async def test_openrouter_error_in_200_body_is_retried_then_fails(monkeypatch):
    import httpx
    import pytest

    from app.agent.providers import LLMError

    async def no_sleep(_):
        return None

    monkeypatch.setattr("app.agent.providers.retry.asyncio.sleep", no_sleep)
    with pytest.raises(LLMError, match="after 3 attempts"):
        await _router(lambda r: httpx.Response(200, json={"error": {"message": "upstream down"}})).generate(
            "s", [ChatMessage("user", text="hi")], []
        )


def test_provider_selection_and_presets(monkeypatch):
    import pytest

    from app.agent.providers import create_llm, resolve_embeddings, resolve_llm
    from app.agent.providers.config import ProviderConfigError
    from app.agent.providers.openai_compat import OpenAICompatibleLLMClient
    from app.core.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "llm_provider", "openrouter")
    monkeypatch.setattr(s, "openrouter_api_key", "k")
    cfg = resolve_llm()
    assert cfg.configured and cfg.model == "nvidia/nemotron-3.5-super-vl:free" and cfg.fallbacks
    assert cfg.base_url == "https://openrouter.ai/api/v1" and cfg.headers == {"X-Title": "OrderSense"}
    assert isinstance(create_llm(cfg), OpenAICompatibleLLMClient)

    # Generic overrides win over provider-specific settings.
    monkeypatch.setattr(s, "llm_model", "some/other-model")
    monkeypatch.setattr(s, "llm_fallback_models", "a, b")
    assert (resolve_llm().model, resolve_llm().fallbacks) == ("some/other-model", ("a", "b"))

    # Ollama: local, no key, but no default model either.
    monkeypatch.setattr(s, "llm_provider", "ollama")
    monkeypatch.setattr(s, "llm_model", "")
    monkeypatch.setattr(s, "llm_fallback_models", "")
    cfg = resolve_llm()
    assert not cfg.configured and cfg.missing.startswith("LLM_MODEL") and cfg.base_url.endswith(":11434/v1")
    monkeypatch.setattr(s, "llm_model", "qwen-local")
    assert resolve_llm().configured and not resolve_llm().api_key

    # A fully custom endpoint needs a base URL.
    monkeypatch.setattr(s, "llm_provider", "openai_compat")
    with pytest.raises(ProviderConfigError):
        resolve_llm()

    # Gemini without a key is not configured and names the missing key.
    monkeypatch.setattr(s, "llm_provider", "gemini")
    monkeypatch.setattr(s, "llm_model", "")
    assert resolve_llm().missing == "GEMINI_API_KEY"

    # Embedding relevance cutoffs come from the preset unless overridden.
    monkeypatch.setattr(s, "embedding_provider", "local")
    assert resolve_embeddings().min_similarity == 0.68 and resolve_embeddings().configured
    monkeypatch.setattr(s, "knowledge_min_similarity", 0.5)
    assert resolve_embeddings().min_similarity == 0.5


# ---------------------------------------------------------------- toolset version (spec 04, Req 8)


def test_toolset_version_is_in_changelog():
    from app.agent.tools import TOOLSET_VERSION
    from app.agent.tools.versioning import CHANGELOG

    entries = re.findall(r"^- `([0-9a-f]{12})`", CHANGELOG.read_text(), flags=re.MULTILINE)
    assert entries, "TOOLSET_CHANGELOG.md has no entries"
    assert entries[0] == TOOLSET_VERSION, (
        f"Tool descriptions or schemas changed: TOOLSET_VERSION is now {TOOLSET_VERSION}. "
        "Add it at the top of the list in backend/TOOLSET_CHANGELOG.md with a note on what changed."
    )


def test_toolset_version_changes_with_a_description():
    from dataclasses import replace

    from app.agent.tools import REGISTRY
    from app.agent.tools.versioning import compute_toolset_version

    specs = list(REGISTRY.values())
    changed = [replace(specs[0], description=specs[0].description + " (edited)"), *specs[1:]]
    assert compute_toolset_version(specs) == compute_toolset_version(list(reversed(specs)))
    assert compute_toolset_version(changed) != compute_toolset_version(specs)
