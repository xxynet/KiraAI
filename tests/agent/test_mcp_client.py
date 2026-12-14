"""SDK adapter regression tests for discovery compatibility and cleanup."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import anyio
import pytest
from mcp.types import ListToolsResult, Tool

from core.agent import mcp_client
from core.agent.mcp_client import MCPClient
from core.agent.mcp_mgr import MCPServer


@pytest.mark.anyio
@pytest.mark.parametrize("next_cursor", [None, "", "again", "page-two"])
async def test_list_tools_returns_first_page_like_fastmcp(monkeypatch, next_cursor):
    first = Tool(name="first", inputSchema={})
    second = Tool(name="second", inputSchema={})
    session = AsyncMock()
    session.list_tools.side_effect = [
        ListToolsResult(tools=[first], nextCursor=next_cursor),
        ListToolsResult(tools=[second], nextCursor=next_cursor),
    ]
    client = MCPClient(MCPServer(type="stdio", id="pages", enabled=True, name="pages"))
    monkeypatch.setattr(client, "_get_session", lambda: session)

    assert await client.list_tools() == [first]
    session.list_tools.assert_awaited_once_with()
    # A later discovery still makes its own first-page request.
    assert await client.list_tools() == [second]
    assert session.list_tools.await_count == 2
    assert all(
        not call.args and not call.kwargs
        for call in session.list_tools.call_args_list
    )


@pytest.mark.anyio
async def test_cancelled_handshake_cleans_up_in_owner_task(monkeypatch):
    opened = asyncio.Event()
    closed = asyncio.Event()
    owner = None

    @asynccontextmanager
    async def transport(params):
        nonlocal owner
        owner = asyncio.current_task()
        async with anyio.create_task_group():
            try:
                yield (None, None)
            finally:
                assert asyncio.current_task() is owner
                closed.set()

    @asynccontextmanager
    async def session_context(*args, **kwargs):
        session = AsyncMock()

        async def initialize():
            opened.set()
            await asyncio.Event().wait()

        session.initialize.side_effect = initialize
        yield session

    monkeypatch.setattr(mcp_client, "stdio_client", transport)
    monkeypatch.setattr(mcp_client, "ClientSession", session_context)
    client = MCPClient(MCPServer(
        type="stdio", id="cancel", enabled=True, name="cancel", command="unused",
    ))
    connection = asyncio.create_task(client.__aenter__())
    try:
        await asyncio.wait_for(opened.wait(), timeout=5)
        connection.cancel()
        with pytest.raises(asyncio.CancelledError):
            await connection
    finally:
        await asyncio.wait_for(client.close(), timeout=5)
    assert closed.is_set()
    assert owner.done()
    assert not client.is_connected()
    await client.close()


@pytest.mark.anyio
async def test_transport_cleanup_error_is_propagated_without_client_logs(monkeypatch):
    failure = RuntimeError("transport cleanup failed")

    @asynccontextmanager
    async def transport(params):
        yield (None, None)
        raise failure

    @asynccontextmanager
    async def session_context(*args, **kwargs):
        yield AsyncMock()

    monkeypatch.setattr(mcp_client, "stdio_client", transport)
    monkeypatch.setattr(mcp_client, "ClientSession", session_context)
    client = MCPClient(MCPServer(
        type="stdio", id="cleanup", enabled=True, name="cleanup", command="unused",
    ))
    await client.__aenter__()
    with pytest.raises(RuntimeError, match="transport cleanup failed") as caught:
        await client.close()
    assert caught.value is failure
    with pytest.raises(RuntimeError) as caught:
        await client.ping()
    assert caught.value is failure
    assert not client.is_connected()
