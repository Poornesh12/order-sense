"""One retry policy for every provider. Providers only classify their errors."""

import asyncio
import random
from collections.abc import Awaitable, Callable

from loguru import logger

from app.agent.providers.types import LLMError


class TransientError(Exception):
    """Worth retrying: timeouts, 5xx, short rate limits, empty responses."""


async def with_retries[T](
    call: Callable[[], Awaitable[T]], *, retries: int = 2, base_delay_s: float = 1.0
) -> T:
    """Run `call`; retry TransientError with exponential backoff + jitter, then raise LLMError.

    Other exceptions (LLMError, LLMQuotaError, bugs) propagate immediately.
    """
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            return await call()
        except TransientError as exc:
            last = exc
        if attempt < retries:
            delay = base_delay_s * (2**attempt) * random.uniform(0.8, 1.2)  # noqa: S311 - jitter
            logger.warning("model call failed, retrying", attempt=attempt + 1, error=str(last)[:200])
            await asyncio.sleep(delay)
    raise LLMError(f"Model unavailable after {retries + 1} attempts: {last}")
