"""Run synchronous work without abandoning its side effects on cancellation."""

import asyncio
from collections.abc import Callable
from typing import Any, TypeVar

from core.logging_manager import get_logger

logger = get_logger("async_utils", "cyan")

T = TypeVar("T")


async def run_sync(func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Wait for a thread worker to finish before propagating cancellation."""
    worker = asyncio.create_task(asyncio.to_thread(func, *args, **kwargs))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        try:
            worker.result()
        except Exception:
            logger.exception("Background worker failed during cancellation")
        raise
