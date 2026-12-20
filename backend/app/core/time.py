from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from app.core.config import get_settings

_override: datetime | None = None


def now() -> datetime:
    """Current UTC time. Tests and evals can freeze it with `freeze()`."""
    return _override or datetime.now(UTC)


def freeze(at: datetime | None) -> None:
    global _override
    _override = at


def business_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().business_timezone)


def today() -> date:
    """Today's business date (in BUSINESS_TIMEZONE)."""
    return now().astimezone(business_tz()).date()
