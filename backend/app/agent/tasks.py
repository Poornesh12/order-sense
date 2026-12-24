"""Process-local registry of turns running in the background (streaming endpoint).

A streamed turn runs as its own asyncio task, so a client disconnect stops the reading of events but not
the turn. On shutdown the app waits for running turns (graceful drain) before closing the database."""

import asyncio
from collections.abc import Coroutine
from typing import Any

from loguru import logger

_running: set[asyncio.Task] = set()


def spawn(coro: Coroutine[Any, Any, Any], name: str | None = None) -> asyncio.Task:
    task = asyncio.create_task(coro, name=name)
    _running.add(task)

    def done(t: asyncio.Task) -> None:
        _running.discard(t)
        if not t.cancelled() and (exc := t.exception()) is not None:
            # Domain errors were already reported to the client as an `error` event and stored on the turn.
            logger.bind(task=t.get_name()).info("background turn ended with an error: {}", type(exc).__name__)

    task.add_done_callback(done)
    return task


def running() -> int:
    return len(_running)


async def drain(timeout_s: float = 30.0) -> None:
    """Wait for running turns; cancel what is still running after `timeout_s` (the runner marks it FAILED)."""
    if not _running:
        return
    tasks = list(_running)
    logger.info("waiting for {} running assistant turn(s)", len(tasks))
    _, pending = await asyncio.wait(tasks, timeout=timeout_s)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.wait(pending, timeout=5)
