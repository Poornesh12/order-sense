"""Recorded model responses so the eval suite runs in CI with no API key (spec 04, Req 5).

A cassette is one JSONL file per scenario and trial (`cassettes/<scenario_id>/<trial>.jsonl`). Each line
holds the hash of the normalised request, the normalised request itself (so a miss can show what
changed) and the response. Normalising drops what legitimately varies between runs: generated ids,
timestamps, tool-call ids and opaque provider state; JSON keys are sorted.

Nothing secret is stored: requests contain the system prompt, tool declarations and the conversation
with redacted tool results (no ids, emails or tokens; see tools.base.shape_result)."""

import difflib
import hashlib
import json
import re
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

from app.agent.providers import (
    ChatMessage,
    LLMChunk,
    LLMError,
    LLMResponse,
    ToolCall,
    ToolDeclaration,
    chunks_from_response,
)

HERE = Path(__file__).resolve().parents[1]
CASSETTES_DIR = HERE / "cassettes"

_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_TIMESTAMP = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?\b")
_SECRET_KEYS = re.compile(r"(api[_-]?key|token|password|secret|authorization)", re.I)


class CassetteMiss(LLMError):
    """No recorded response for this request. `diff` says which part of the request changed."""

    code = "CASSETTE_MISS"

    def __init__(self, message: str, diff: str):
        super().__init__(message)
        self.diff = diff


def _norm_value(value: Any) -> Any:
    if isinstance(value, str):
        return _TIMESTAMP.sub("<ts>", _UUID.sub("<uuid>", value))
    if isinstance(value, dict):
        return {k: _norm_value(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_norm_value(v) for v in value]
    return value


def normalise(
    system: str, messages: Sequence[ChatMessage], tools: Sequence[ToolDeclaration], model: str
) -> dict:
    return {
        "model": model,
        "system": _norm_value(system),
        "tools": [
            {"name": t.name, "description": t.description, "parameters": _norm_value(t.parameters)}
            for t in sorted(tools, key=lambda t: t.name)
        ],
        "messages": [
            {
                k: v
                for k, v in {
                    "role": m.role,
                    "text": _norm_value(m.text) if m.text else None,
                    "tool_calls": [
                        {"name": c.name, "arguments": _norm_value(c.arguments)} for c in m.tool_calls
                    ]
                    or None,
                    "tool_name": m.tool_name,
                    "tool_result": _norm_value(m.tool_result) if m.tool_result is not None else None,
                }.items()
                if v is not None
            }
            for m in messages
        ],
    }


def request_hash(normalised: dict) -> str:
    canonical = json.dumps(normalised, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()[:20]


def _response_json(r: LLMResponse) -> dict:
    return {
        "text": r.text,
        "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in r.tool_calls],
        "provider_state": r.provider_state,
        "input_tokens": r.input_tokens,
        "output_tokens": r.output_tokens,
        "model": r.model,
    }


def _response_from(data: dict) -> LLMResponse:
    return LLMResponse(
        data.get("text"),
        [ToolCall(c["id"], c["name"], c.get("arguments", {})) for c in data.get("tool_calls", [])],
        data.get("provider_state"),
        int(data.get("input_tokens", 0)),
        int(data.get("output_tokens", 0)),
        data.get("model", "cassette"),
    )


def _check_no_secrets(entry: dict) -> None:
    def walk(v, path=""):
        if isinstance(v, dict):
            for k, x in v.items():
                if _SECRET_KEYS.search(k) and x:
                    raise ValueError(f"refusing to record a secret-looking key {path}.{k}")
                walk(x, f"{path}.{k}")
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, f"{path}[{i}]")

    walk(entry)


def cassette_path(scenario_id: str, trial: int, root: Path = CASSETTES_DIR) -> Path:
    return root / scenario_id / f"{trial}.jsonl"


class RecordingLLMClient:
    """Calls the real model and appends every request/response pair to the cassette."""

    def __init__(self, inner, path: Path):
        self.inner, self.path, self.model = inner, path, inner.model
        self.index = 0
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")

    async def generate(self, system, messages, tools) -> LLMResponse:
        response = await self.inner.generate(system, messages, tools)
        req = normalise(system, messages, tools, self.model)
        entry = {
            "index": self.index,
            "hash": request_hash(req),
            "request": req,
            "response": _response_json(response),
        }
        _check_no_secrets(entry["request"])
        with self.path.open("a") as f:
            f.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
        self.index += 1
        return response

    async def stream(self, system, messages, tools) -> AsyncIterator[LLMChunk]:
        async for chunk in chunks_from_response(await self.generate(system, messages, tools)):
            yield chunk


class CassetteLLMClient:
    """Serves recorded responses by request hash. A request that was never recorded raises CassetteMiss
    with a diff against the request recorded at the same position."""

    def __init__(self, path: Path, model: str | None = None):
        self.path = path
        self.entries = (
            [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
            if path.exists()
            else []
        )
        self.by_hash: dict[str, list[dict]] = {}
        for e in self.entries:
            self.by_hash.setdefault(e["hash"], []).append(e)
        recorded = self.entries[0]["request"]["model"] if self.entries else "cassette"
        self.model = model or recorded
        self.calls = 0
        self.misses: list[CassetteMiss] = []

    async def generate(self, system, messages, tools) -> LLMResponse:
        req = normalise(system, messages, tools, self.model)
        h = request_hash(req)
        index, self.calls = self.calls, self.calls + 1
        queue = self.by_hash.get(h)
        if queue:
            entry = queue.pop(0) if len(queue) > 1 else queue[0]
            return _response_from(entry["response"])
        miss = CassetteMiss(f"no recorded response for request #{index} ({h})", self.explain(req, index))
        self.misses.append(miss)
        raise miss

    async def stream(self, system, messages, tools) -> AsyncIterator[LLMChunk]:
        async for chunk in chunks_from_response(await self.generate(system, messages, tools)):
            yield chunk

    def explain(self, req: dict, index: int) -> str:
        if not self.entries:
            shown = self.path.relative_to(HERE) if self.path.is_relative_to(HERE) else self.path
            return f"no cassette at {shown}"
        recorded = next((e for e in self.entries if e["index"] == index), self.entries[-1])["request"]
        return diff_requests(recorded, req)


def diff_requests(recorded: dict, current: dict) -> str:
    """Name the parts that changed (model, system prompt, tool declarations, history) and show a diff."""
    out = []
    for part in ("model", "system", "tools", "messages"):
        if recorded.get(part) == current.get(part):
            continue
        a = json.dumps(recorded.get(part), indent=1, sort_keys=True, ensure_ascii=False).splitlines()
        b = json.dumps(current.get(part), indent=1, sort_keys=True, ensure_ascii=False).splitlines()
        if part == "system":
            a, b = str(recorded.get(part)).splitlines(), str(current.get(part)).splitlines()
        lines = list(difflib.unified_diff(a, b, "recorded", "now", n=1, lineterm=""))
        shown = "\n".join(lines[:30]) + ("\n…" if len(lines) > 30 else "")
        out.append(f"changed: {part}\n{shown}")
    return "\n".join(out) or "requests are equal after normalisation (hash collision?)"
