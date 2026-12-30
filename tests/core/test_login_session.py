import asyncio
from unittest.mock import AsyncMock

import pytest

from core.auth import (
    BaseLoginHandler,
    LoginPollResult,
    LoginSessionExpired,
    LoginSessionLimitExceeded,
    LoginSessionManager,
    LoginSessionNotFound,
    LoginStartResult,
)

pytestmark = pytest.mark.asyncio


def make_handler():
    handler = AsyncMock(spec=BaseLoginHandler)
    handler.start.return_value = LoginStartResult(poll_interval=0, expires_in=800)
    handler.poll.return_value = LoginPollResult(status="pending")
    return handler


async def test_concurrent_polls_cache_terminal_result_and_release_once():
    manager = LoginSessionManager()
    handler = make_handler()
    session_id, started = await manager.start(handler)
    assert (started.poll_interval, started.expires_in) == (1, 600)
    assert (await manager.poll(session_id)).status == "pending"
    handler.close.assert_not_awaited()

    async def confirm():
        await asyncio.sleep(0)
        return LoginPollResult(status="confirmed", config_patch={"token": "value"})

    handler.poll.side_effect = confirm
    first, second = await asyncio.gather(
        manager.poll(session_id), manager.poll(session_id)
    )
    assert (
        first
        == second
        == LoginPollResult(status="confirmed", config_patch={"token": "value"})
    )
    assert handler.poll.await_count == 2
    handler.close.assert_awaited_once()
    await manager.cancel(session_id)
    await manager.close()
    handler.close.assert_awaited_once()


async def test_expiry_releases_without_polling_and_preserves_late_status():
    manager = LoginSessionManager(max_sessions=1)
    handler = make_handler()
    session_id, _ = await manager.start(handler)
    session = manager._sessions[session_id]
    session.expires_at = asyncio.get_running_loop().time()
    await asyncio.wait_for(asyncio.shield(session.expiry_task), timeout=1)
    handler.close.assert_awaited_once()
    assert session_id not in manager._sessions
    with pytest.raises(LoginSessionExpired):
        await manager.poll(session_id)
    with pytest.raises(LoginSessionNotFound):
        await manager.poll(session_id)
    await manager.close()


async def test_cancel_interrupts_active_poll_and_rejects_queued_poll():
    manager = LoginSessionManager()
    handler = make_handler()
    entered = asyncio.Event()
    events = []

    async def poll():
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            events.append("poll stopped")

    handler.close.side_effect = lambda: events.append("closed")

    handler.poll.side_effect = poll
    session_id, _ = await manager.start(handler)
    polling = asyncio.create_task(manager.poll(session_id))
    await entered.wait()
    queued = asyncio.create_task(manager.poll(session_id))
    await asyncio.sleep(0)
    await asyncio.wait_for(manager.cancel(session_id), timeout=1)
    for task in (polling, queued):
        with pytest.raises(LoginSessionNotFound):
            await task
    assert events == ["poll stopped", "closed"]
    handler.poll.assert_awaited_once()
    await manager.cancel(session_id)
    handler.close.assert_awaited_once()
    with pytest.raises(LoginSessionNotFound):
        await manager.poll(session_id)


async def test_limit_counts_pending_starts_and_cancellation_frees_capacity():
    manager = LoginSessionManager(max_sessions=1)
    handler = make_handler()
    entered = asyncio.Event()

    async def start():
        entered.set()
        await asyncio.Future()

    handler.start.side_effect = start
    task = asyncio.create_task(manager.start(handler))
    await entered.wait()
    rejected = make_handler()
    with pytest.raises(LoginSessionLimitExceeded):
        await manager.start(rejected)
    rejected.start.assert_not_awaited()
    rejected.close.assert_awaited_once()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    handler.close.assert_awaited_once()
    pending = make_handler()
    await manager.start(pending)
    await manager.close()
    pending.close.assert_awaited_once()
    with pytest.raises(RuntimeError, match="closed"):
        await manager.start(make_handler())


async def test_start_and_poll_errors_release_handlers():
    manager = LoginSessionManager(max_sessions=1)
    failed = make_handler()
    failed.start.side_effect = ValueError("start failed")
    with pytest.raises(ValueError, match="start failed"):
        await manager.start(failed)
    failed.close.assert_awaited_once()

    handler = make_handler()
    handler.poll.side_effect = ValueError("poll failed")
    session_id, _ = await manager.start(handler)
    assert await manager.poll(session_id) == LoginPollResult(
        status="error", message="poll failed"
    )
    await manager.close()
    handler.close.assert_awaited_once()


async def test_lifecycle_stops_pending_logins(monkeypatch):
    from core.lifecycle import KiraLifecycle, event_handler_reg

    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event: [])
    lifecycle = KiraLifecycle(stats=None)
    first, second = make_handler(), make_handler()
    first.close.side_effect = RuntimeError("close failed")
    await lifecycle.login_session_manager.start(first)
    await lifecycle.login_session_manager.start(second)
    await lifecycle.stop()
    first.close.assert_awaited_once()
    second.close.assert_awaited_once()
    assert not lifecycle.login_session_manager._sessions
