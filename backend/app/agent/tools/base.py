"""Tool framework: specs, registry, permission filtering, argument validation, result shaping."""

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any, Literal

from loguru import logger
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.embeddings import EmbeddingClient
from app.agent.llm import ToolDeclaration
from app.core.config import get_settings
from app.core.dependencies import CurrentUser
from app.core.exceptions import AppError

Kind = Literal["read", "write", "confirm"]
MAX_LIST = 50
# Never sent to the model: internal ids, contact details and secrets.
_REDACT_KEYS = {
    "id",
    "user_id",
    "email",
    "password",
    "password_hash",
    "token",
    "access_token",
    "refresh_token",
}


@dataclass(frozen=True)
class ToolContext:
    session: Callable[[], AbstractAsyncContextManager[AsyncSession]]
    actor: CurrentUser
    conversation_id: uuid.UUID
    turn_id: uuid.UUID
    request_id: str | None = None
    embedder: EmbeddingClient | None = None


class ToolError(Exception):
    """A problem the model should see and explain (not an HTTP error)."""

    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details or {}


Handler = Callable[[ToolContext, Any], Awaitable[dict]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_model: type[BaseModel]
    permission: str
    kind: Kind
    handler: Handler = field(compare=False)

    def declaration(self) -> ToolDeclaration:
        schema = self.args_model.model_json_schema()
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            prop.pop("title", None)
        return ToolDeclaration(self.name, self.description, schema)


REGISTRY: dict[str, ToolSpec] = {}


def tool(name: str, description: str, args: type[BaseModel], permission: str, kind: Kind):
    def register(handler: Handler) -> Handler:
        if name in REGISTRY:
            raise RuntimeError(f"duplicate tool {name}")
        REGISTRY[name] = ToolSpec(name, description.strip(), args, permission, kind, handler)
        return handler

    return register


def tools_for(actor: CurrentUser) -> list[ToolSpec]:
    """Only the tools whose permission the user has are offered to the model."""
    return [spec for spec in REGISTRY.values() if actor.can(spec.permission)]


# ---------------------------------------------------------------- results


def shape_result(value: Any, refs: list[dict] | None = None) -> Any:
    """Recursively drop sensitive/internal keys and cap long lists (adds `truncated`)."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k in _REDACT_KEYS or k.endswith("_id"):
                continue
            if isinstance(v, list) and len(v) > MAX_LIST:
                out[k] = [shape_result(x, refs) for x in v[:MAX_LIST]]
                out["truncated"] = True
                out[f"{k}_total"] = len(v)
            else:
                out[k] = shape_result(v, refs)
        return out
    if isinstance(value, list):
        return [shape_result(x, refs) for x in value[:MAX_LIST]]
    return value


@dataclass
class ToolOutcome:
    result: dict  # what the model sees: {"ok": true, ...} | {"ok": false, "error": {...}}
    refs: list[dict]
    duration_ms: int
    changed_order: str | None = None


def _error(code: str, message: str, details: dict | None = None) -> dict:
    return {"ok": False, "error": {"code": code, "message": message, "details": shape_result(details or {})}}


async def execute(spec: ToolSpec, ctx: ToolContext, raw_args: dict) -> ToolOutcome:
    started = time.perf_counter()
    refs: list[dict] = []
    changed = None
    try:
        if not ctx.actor.can(spec.permission):  # defence in depth: never trust the offered list alone
            raise ToolError("FORBIDDEN", f"You don't have permission to use {spec.name}")
        try:
            args = spec.args_model.model_validate(raw_args or {})
        except ValidationError as exc:
            raise ToolError(
                "INVALID_ARGUMENTS",
                "The tool arguments are invalid",
                {
                    "errors": [
                        {"field": ".".join(str(p) for p in e["loc"]), "msg": e["msg"]} for e in exc.errors()
                    ]
                },
            ) from None
        data = await asyncio.wait_for(
            spec.handler(ctx, args), timeout=get_settings().assistant_tool_timeout_s
        )
        refs = data.pop("_refs", [])
        changed = data.pop("_changed_order", None)
        result = {"ok": True, **shape_result(data)}
    except ToolError as exc:
        result = _error(exc.code, exc.message, exc.details)
    except AppError as exc:
        result = _error(exc.code, exc.message, exc.details)
    except TimeoutError:
        result = _error("TOOL_TIMEOUT", f"{spec.name} took too long")
    except Exception:
        logger.exception("tool crashed", tool=spec.name)
        result = _error("TOOL_FAILED", f"{spec.name} failed unexpectedly")
    duration = int((time.perf_counter() - started) * 1000)
    logger.info(
        "tool call",
        tool=spec.name,
        kind=spec.kind,
        outcome="ok" if result["ok"] else result["error"]["code"],
        duration_ms=duration,
        args=_args_summary(raw_args),
        turn_id=str(ctx.turn_id),
    )
    return ToolOutcome(result, refs, duration, changed)


def _args_summary(args: dict | None) -> str:
    text = ", ".join(f"{k}={v!r}" for k, v in (args or {}).items())
    return text[:200]
