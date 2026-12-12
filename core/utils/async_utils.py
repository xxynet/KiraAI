"""Run synchronous work without abandoning its side effects on cancellation."""

import asyncio
import contextvars
import functools
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from core.logging_manager import get_logger

logger = get_logger("async_utils", "cyan")

T = TypeVar("T")


def _uncancel_current_task() -> None:
    # 3.11+ keeps a cancellation counter; swallowing a re-delivered cancel
    # without decrementing it leaks state into outer timeouts/task groups.
    task = asyncio.current_task()
    if task is None:
        return
    uncancel = getattr(task, "uncancel", None)
    if uncancel is not None and task.cancelling():
        uncancel()


def _log_worker_failure(future: asyncio.Future) -> None:
    if not future.done() or future.cancelled():
        return
    exc = future.exception()
    if exc is not None:
        logger.warning(
            "Background worker failed during cancellation: %s", exc, exc_info=exc
        )


async def _settle(future: asyncio.Future, settle_timeout: float | None) -> bool:
    """Wait for *future* to finish, swallowing re-delivered cancellations.

    Returns True once the future completed (normally or with an error);
    False when the settle deadline expired before the worker finished (or a
    BaseException such as SystemExit escaped the wait).
    """
    loop = asyncio.get_running_loop()
    deadline = None if settle_timeout is None else loop.time() + settle_timeout
    while not future.done():
        remaining = None if deadline is None else deadline - loop.time()
        if remaining is not None and remaining <= 0:
            logger.warning(
                "Worker did not settle within %.1fs; propagating cancellation anyway",
                settle_timeout,
            )
            return False
        try:
            await asyncio.wait_for(asyncio.shield(future), remaining)
        except asyncio.CancelledError:
            _uncancel_current_task()
        except asyncio.TimeoutError:
            continue
        except BaseException:
            return future.done()
    return True


async def run_sync(
    func: Callable[..., T],
    *args: Any,
    settle_timeout: float | None = None,
    **kwargs: Any,
) -> T:
    """Run blocking work in a thread, settling it before propagating cancellation.

    The executor future is tracked directly (not through a wrapper task), so
    cancelling the caller never cancels the worker and the settle step waits
    for the actual thread to finish, not merely for the wrapper task to stop.
    """
    loop = asyncio.get_running_loop()
    context = contextvars.copy_context()
    future = loop.run_in_executor(
        None, functools.partial(context.run, func, *args, **kwargs)
    )
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        if await _settle(future, settle_timeout):
            _log_worker_failure(future)
        else:
            # The worker outlived the settle deadline; consume its eventual
            # exception so asyncio does not warn about an unretrieved result.
            future.add_done_callback(_log_worker_failure)
        raise


async def run_async(
    awaitable: Awaitable[T],
    *,
    settle_timeout: float | None = None,
) -> T:
    """Run *awaitable* to completion before propagating caller cancellation."""
    future = asyncio.ensure_future(awaitable)
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        if await _settle(future, settle_timeout):
            _log_worker_failure(future)
        else:
            future.add_done_callback(_log_worker_failure)
        raise
