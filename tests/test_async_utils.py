import asyncio
import contextvars
import threading
import time

import pytest

from core.utils.async_utils import run_async, run_sync


async def _wait_event(event: asyncio.Event) -> None:
    await asyncio.wait_for(event.wait(), timeout=5)


@pytest.mark.anyio
async def test_run_sync_returns_worker_result():
    assert await run_sync(lambda x: x * 2, 21) == 42


@pytest.mark.anyio
async def test_run_sync_propagates_worker_error():
    def boom():
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        await run_sync(boom)


@pytest.mark.anyio
async def test_run_sync_settles_worker_before_propagating_cancellation():
    started = asyncio.Event()
    release = threading.Event()
    finished = threading.Event()
    loop = asyncio.get_running_loop()

    def slow():
        loop.call_soon_threadsafe(started.set)
        assert release.wait(10), "Timed out waiting to release worker"
        finished.set()
        return "done"

    task = asyncio.create_task(run_sync(slow))
    try:
        await _wait_event(started)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done(), "run_sync returned before the worker settled"
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert finished.is_set()


@pytest.mark.anyio
async def test_run_sync_worker_failure_during_settle_keeps_cancellation():
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()

    def failing():
        loop.call_soon_threadsafe(started.set)
        assert release.wait(10), "Timed out waiting to release worker"
        raise OSError("disk full")

    task = asyncio.create_task(run_sync(failing))
    try:
        await _wait_event(started)
        task.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.anyio
async def test_run_sync_settle_timeout_bounds_cancellation():
    release = threading.Event()

    def stuck():
        release.wait(10)

    task = asyncio.create_task(run_sync(stuck, settle_timeout=0.05))
    await asyncio.sleep(0.05)
    started_at = time.monotonic()
    task.cancel()
    try:
        await asyncio.wait_for(task, timeout=5)
    except asyncio.CancelledError:
        elapsed = time.monotonic() - started_at
    else:  # pragma: no cover - the task must observe the cancellation
        pytest.fail("run_sync did not propagate cancellation")
    finally:
        release.set()

    assert elapsed < 2.0


@pytest.mark.anyio
async def test_run_sync_settle_timeout_reports_late_worker_failure(monkeypatch):
    from core.utils import async_utils

    messages = []
    monkeypatch.setattr(
        async_utils.logger, "warning", lambda msg, *args, **kwargs: messages.append(msg)
    )
    release = threading.Event()

    def failing():
        release.wait(10)
        raise RuntimeError("late boom")

    task = asyncio.create_task(run_sync(failing, settle_timeout=0.05))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()

    for _ in range(100):
        if any("Background worker failed" in message for message in messages):
            break
        await asyncio.sleep(0.02)
    assert any("Background worker failed" in message for message in messages)


@pytest.mark.anyio
async def test_run_async_settles_coroutine_before_propagating_cancellation():
    started = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()

    async def work():
        started.set()
        await release.wait()
        finished.set()
        return 1

    task = asyncio.create_task(run_async(work()))
    try:
        await _wait_event(started)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done(), "run_async returned before the coroutine settled"
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert finished.is_set()


@pytest.mark.anyio
async def test_run_sync_propagates_contextvars():
    probe = contextvars.ContextVar("probe", default="unset")
    token = probe.set("outer")
    try:
        assert await run_sync(probe.get) == "outer"
    finally:
        probe.reset(token)
