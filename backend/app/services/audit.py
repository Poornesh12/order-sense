from contextvars import ContextVar
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentUser, Source
from app.core.logging import request_id_var
from app.models import AuditEvent

# Extra details added to every audit row written in this context, e.g. {"trigger": "autopilot"} for
# Autopilot runs or {"client": "mcp", "token_id": 3} for MCP calls (spec 05). Set per tool call.
audit_context: ContextVar[dict | None] = ContextVar("audit_context", default=None)


async def record(
    session: AsyncSession,
    actor: CurrentUser | None,
    action: str,
    entity_type: str,
    entity_id: Any,
    details: dict | None = None,
    source: Source = "ui",
) -> None:
    """Add an audit row inside the caller's transaction."""
    session.add(
        AuditEvent(
            actor_user_id=actor.id if actor else None,
            source=source,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            details={**(details or {}), **(audit_context.get() or {})},
            request_id=request_id_var.get(),
        )
    )
