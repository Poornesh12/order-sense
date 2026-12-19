from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentUser, Source
from app.core.logging import request_id_var
from app.models import AuditEvent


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
            details=details or {},
            request_id=request_id_var.get(),
        )
    )
