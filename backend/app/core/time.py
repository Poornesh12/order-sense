from contextvars import ContextVar
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from app.core.config import get_settings

_override: datetime | None = None
# Per-task clock (eval trials run concurrently, each with its own frozen "now"). Wins over `_override`.
_task_override: ContextVar[datetime | None] = ContextVar("frozen_now", default=None)


def now() -> datetime:
    """Current UTC time. Tests and evals can freeze it with `freeze()` / `freeze_task()`."""
    return _task_override.get() or _override or datetime.now(UTC)


def freeze(at: datetime | None) -> None:
    global _override
    _override = at


def freeze_task(at: datetime | None) -> None:
    """Freeze the clock for the current asyncio task (and tasks it starts) only."""
    _task_override.set(at)


def business_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().business_timezone)


def today() -> date:
    """Today's business date (in BUSINESS_TIMEZONE)."""
    return now().astimezone(business_tz()).date()
