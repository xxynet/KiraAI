"""Persistent MCP connections backed by the official Python SDK."""

import asyncio
from contextlib import AsyncExitStack
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, Tool

if TYPE_CHECKING:
    from .mcp_mgr import MCPServer


class MCPToolError(Exception):
    """A tool returned an MCP error result over a working connection."""


class MCPClient:
    """Keep SDK contexts in one task while allowing calls from other tasks."""

    def __init__(self, server: "MCPServer") -> None:
        self.server = server
        self._session: ClientSession | None = None
        self._task: asyncio.Task | None = None
        self._ready = asyncio.Event()
        self._stop = asyncio.Event()
        self._error: Exception | None = None

    async def __aenter__(self) -> "MCPClient":
        self._task = asyncio.create_task(
            self._run(), name=f"mcp-connection-{self.server.id}"
        )
        await self._ready.wait()
        if self._error is not None:
            raise self._error
        if not self.is_connected():
            raise ConnectionError(f"MCP connection to {self.server.name} closed")
        return self

    async def _run(self) -> None:
        # SDK task groups must be entered and exited by the same task.
        try:
            async with AsyncExitStack() as stack:
                server = self.server
                if server.type == "stdio":
                    transport = stdio_client(
                        StdioServerParameters(
                            command=server.command,
                            args=server.args or [],
                            env=server.env or {},
                        )
                    )
                elif server.type == "sse":
                    transport = sse_client(server.url, headers=server.headers)
                elif server.type == "streamable_http":
                    http_client = await stack.enter_async_context(
                        httpx.AsyncClient(
                            headers=server.headers,
                            timeout=httpx.Timeout(30.0, read=300.0),
                            follow_redirects=True,
                        )
                    )
                    transport = streamable_http_client(
                        server.url, http_client=http_client
                    )
                else:
                    raise ValueError(f"Unsupported MCP transport: {server.type}")
                streams = await stack.enter_async_context(transport)
                session = await stack.enter_async_context(
                    ClientSession(streams[0], streams[1])
                )
                await session.initialize()
                self._session = session
                self._ready.set()
                await self._stop.wait()
        except Exception as exc:
            self._error = exc
        finally:
            self._session = None
            self._ready.set()

    def is_connected(self) -> bool:
        return (
            self._session is not None
            and self._task is not None
            and not self._task.done()
        )

    def _get_session(self) -> ClientSession:
        if not self.is_connected():
            if self._error is not None:
                raise self._error
            raise ConnectionError(f"MCP connection to {self.server.name} is closed")
        return self._session

    async def close(self) -> None:
        task = self._task
        if task is None:
            return
        self._stop.set()
        if not self._ready.is_set():
            # A cancelled handshake must not keep its transport alive.
            task.cancel()
        completion = asyncio.gather(task, return_exceptions=True)
        try:
            await asyncio.shield(completion)
        except asyncio.CancelledError:
            task.cancel()
            await completion
            raise
        finally:
            self._task = None
            self._session = None
        if self._error is not None:
            raise self._error

    async def ping(self) -> bool:
        await self._get_session().send_ping()
        return True

    async def list_tools(self) -> list[Tool]:
        session = self._get_session()
        tools: list[Tool] = []
        cursor = None
        while True:
            result = await session.list_tools(cursor=cursor)
            tools.extend(result.tools)
            if not result.nextCursor:
                return tools
            cursor = result.nextCursor

    async def call_tool(
        self, name: str, arguments: dict[str, Any], timeout: float
    ) -> CallToolResult:
        result = await self._get_session().call_tool(
            name,
            arguments,
            read_timeout_seconds=timedelta(seconds=timeout),
        )
        if result.isError:
            message = "\n".join(
                block.text for block in result.content if block.type == "text"
            )
            raise MCPToolError(message or f"MCP tool {name} failed")
        return result
