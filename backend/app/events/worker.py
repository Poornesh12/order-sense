"""Background worker. Spec 02 adds the outbox publisher; for now it only proves the process runs."""

import asyncio
import signal

from loguru import logger

from app.core.config import get_settings
from app.core.logging import setup_logging


async def run() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    logger.info("worker started (no jobs yet)")
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=60)
        except TimeoutError:
            logger.debug("worker idle")
    logger.info("worker stopped")


if __name__ == "__main__":
    setup_logging(get_settings().log_level)
    asyncio.run(run())
