import asyncio
import time
from types import SimpleNamespace

import httpx
import pytest

from core.telemetry.client import TelemetryClient


def _make_client(db) -> TelemetryClient:
    cfg = SimpleNamespace(
        get_config=lambda *args, **kwargs: {
            "enabled": True,
            "client_uuid": "test-uuid",
            "secret_key": "test-secret",
        }
    )
    return TelemetryClient(db, cfg)


async def _drain_once(client: TelemetryClient) -> None:
    client._shutdown_event.set()
    await client._send_worker()
    client._shutdown_event.clear()


@pytest.mark.anyio
async def test_report_stats_deduplicates_inflight_rows_and_retries_after_failure(
    session_db,
):
    now = int(time.time())
    await session_db.add_telemetry_message(now, "QQ")
    await session_db.add_telemetry_llm_usage(now, "gpt-4o", 100, 50, 0, 200, True)

    client = _make_client(session_db)
    await client._report_stats()
    await client._report_stats()
    assert client._send_queue.qsize() == 2

    # A new row arriving while the first batch is still queued is queued on its own.
    await session_db.add_telemetry_message(now, "Telegram")
    await client._report_stats()
    assert client._send_queue.qsize() == 3

    # Failed delivery clears in-flight tracking so rows can be retried next cycle.
    class FailingHTTP:
        async def post(self, url, json):
            raise httpx.ConnectError("offline")

    client._http_client = FailingHTTP()
    await _drain_once(client)
    assert not client._inflight_message_ids
    assert not client._inflight_llm_ids

    await client._report_stats()
    assert client._send_queue.qsize() == 2

    # Successful delivery marks DB rows reported and clears in-flight sets.
    sent: list[dict] = []

    class SuccessHTTP:
        async def post(self, url, json):
            sent.append(json)
            return SimpleNamespace(raise_for_status=lambda: None, text="ok")

    client._http_client = SuccessHTTP()
    await _drain_once(client)
    assert len(sent) == 2
    assert not client._inflight_message_ids
    assert not client._inflight_llm_ids
    assert await session_db.get_unreported_telemetry_message_rows(0) == []
    assert await session_db.get_unreported_telemetry_llm_usage_rows(0) == []


@pytest.mark.anyio
async def test_report_lock_cancellation_respects_lock_ownership(session_db):
    client = _make_client(session_db)

    # Cancelling _stats_loop while another coroutine holds _report_lock must not release it.
    async with client._report_lock:
        loop_task = asyncio.create_task(client._stats_loop())
        await asyncio.sleep(0)
        loop_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await loop_task
        assert client._report_lock.locked()

    assert not client._report_lock.locked()

    # Cancelling _report_stats while it holds _report_lock must still release its own lock.
    entered = asyncio.Event()
    gate = asyncio.Event()

    async def blocked_rows(_since_ts):
        entered.set()
        await gate.wait()
        return []

    client.db = SimpleNamespace(get_unreported_telemetry_message_rows=blocked_rows)
    report_task = asyncio.create_task(client._report_stats())
    await entered.wait()
    assert client._report_lock.locked()
    report_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await report_task
    assert not client._report_lock.locked()
