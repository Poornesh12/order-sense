"""Prometheus metrics (spec 04, Req 7.4). Labels are bounded: tool names, statuses, error codes, model ids
and action types come from code or config. Never user ids, conversation ids or free text."""

import ipaddress

from fastapi import APIRouter, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest

REGISTRY = CollectorRegistry(auto_describe=True)

TURNS = Counter("assistant_turns_total", "Assistant turns by final status", ["status"], registry=REGISTRY)
STEPS = Histogram(
    "assistant_turn_steps", "Model steps per turn", buckets=(1, 2, 3, 4, 5, 6, 8, 10), registry=REGISTRY
)
TOOL_CALLS = Counter(
    "assistant_tool_calls_total",
    "Tool calls by tool and outcome (ok or error code)",
    ["tool", "outcome"],
    registry=REGISTRY,
)
TOOL_LATENCY = Histogram(
    "assistant_tool_duration_seconds",
    "Tool call latency",
    ["tool"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 15),
    registry=REGISTRY,
)
MODEL_LATENCY = Histogram(
    "assistant_model_duration_seconds",
    "Model call latency (one step)",
    ["model"],
    buckets=(0.25, 0.5, 1, 2, 4, 8, 15, 30, 60),
    registry=REGISTRY,
)
TOKENS = Counter(
    "assistant_tokens_total", "Model tokens by direction and model", ["direction", "model"], registry=REGISTRY
)
PENDING_ACTIONS = Counter(
    "assistant_pending_actions_total",
    "Confirmation cards by type and outcome (created, CONFIRMED, …)",
    ["type", "outcome"],
    registry=REGISTRY,
)
FEEDBACK = Counter("assistant_feedback_total", "Reply ratings", ["rating"], registry=REGISTRY)


def model_call(model: str, seconds: float, input_tokens: int, output_tokens: int) -> None:
    MODEL_LATENCY.labels(model).observe(seconds)
    TOKENS.labels("input", model).inc(input_tokens)
    TOKENS.labels("output", model).inc(output_tokens)


def tool_call(tool: str, result: dict, seconds: float) -> None:
    outcome = "ok" if result.get("ok") else (result.get("error") or {}).get("code", "FAILED")
    TOOL_CALLS.labels(tool, outcome).inc()
    TOOL_LATENCY.labels(tool).observe(seconds)


def turn_finished(status: str, steps: int) -> None:
    TURNS.labels(status).inc()
    STEPS.observe(steps)


router = APIRouter()


def _local(host: str | None) -> bool:
    try:
        ip = ipaddress.ip_address(host or "")
    except ValueError:
        return host in ("localhost", "testclient")
    return ip.is_private or ip.is_loopback


@router.get("/metrics", include_in_schema=False)
async def metrics(request: Request) -> Response:
    """Scrape endpoint. Only answers clients on a local/private network (it is not routed via the UI)."""
    if not _local(request.client.host if request.client else None):
        return Response(status_code=404)
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)
