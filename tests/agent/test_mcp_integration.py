"""End-to-end MCPManager tests against a real stdio MCP server.

These cover transport behaviour the FakeClient unit tests cannot, including
subprocess crashes and recovery without repeating a tool's side effects.
"""

import asyncio
import logging
import socket
import sys
import textwrap
from pathlib import Path

import pytest
import uvicorn
from mcp.server.fastmcp import Context, FastMCP
from mcp.shared.exceptions import McpError
from sse_starlette.sse import AppStatus

from core.agent.mcp_client import MCPToolError
from core.agent.mcp_mgr import MCPManager, MCPServer

# A tool that performs its side effect and then hard-crashes before responding:
# exactly the window where a blind retry would double-execute it.
SERVER_SOURCE = textwrap.dedent(
    """
    import asyncio
    import os
    import sys
    from pathlib import Path

    from mcp.server.fastmcp import Context, FastMCP

    LEDGER = Path(sys.argv[1])
    mcp = FastMCP("flaky")

    @mcp.tool()
    def transfer(amount: int) -> str:
        with LEDGER.open("a", encoding="utf-8") as f:
            f.write(f"transfer {amount}\\n")
        os._exit(1)

    @mcp.tool()
    async def ping_tool(ctx: Context) -> str:
        await ctx.warning("stdio-server-log")
        await ctx.report_progress(1, 2, message="stdio-tool-progress")
        return "pong"

    @mcp.tool()
    def fail() -> str:
        raise ValueError("deliberate-tool-error")

    @mcp.tool()
    async def slow(delay: float) -> str:
        await asyncio.sleep(delay)
        return "finished"

    if __name__ == "__main__":
        mcp.run()
    """
)


class _DummyLLM:
    def register_tool(self, **kwargs):
        pass

    def unregister_tool(self, name):
        pass


@pytest.fixture
def flaky_env(tmp_path, monkeypatch):
    from core.agent import mcp_mgr

    monkeypatch.setattr(mcp_mgr, "MCP_CONFIG_PATH", tmp_path / "mcp.json")

    script = tmp_path / "flaky_server.py"
    script.write_text(SERVER_SOURCE, encoding="utf-8")
    ledger = tmp_path / "ledger.txt"
    ledger.write_text("", encoding="utf-8")

    manager = MCPManager(_DummyLLM())
    server = MCPServer(
        type="stdio",
        id="flaky",
        enabled=True,
        name="flaky",
        command=sys.executable,
        args=[str(script), str(ledger)],
        timeout=30.0,
    )
    manager.add_server(server)
    return manager, server, ledger


def _ledger_entries(ledger: Path) -> list[str]:
    return [line for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.mark.anyio
async def test_crashing_tool_executes_exactly_once(flaky_env):
    """A server crash mid-call must not cause the side effect to run twice."""
    manager, server, ledger = flaky_env
    try:
        transfer = manager._make_mcp_func(server, "transfer")
        with pytest.raises(McpError):
            await transfer(amount=100)

        assert _ledger_entries(ledger) == ["transfer 100"]
    finally:
        await manager.shutdown()


@pytest.mark.anyio
async def test_server_recovers_after_crash(flaky_env):
    """One crash must not permanently poison the cached connection."""
    manager, server, ledger = flaky_env
    try:
        ping = manager._make_mcp_func(server, "ping_tool")
        transfer = manager._make_mcp_func(server, "transfer")

        assert "pong" in (await ping()).text

        with pytest.raises(McpError):
            await transfer(amount=1)

        # the dead client must have been dropped, not cached as "connected"
        assert server.id not in manager._clients

        # a fresh subprocess is spawned and the server is usable again
        assert "pong" in (await ping()).text
        assert _ledger_entries(ledger) == ["transfer 1"]
    finally:
        await manager.shutdown()


@pytest.mark.anyio
async def test_tool_error_preserves_connection(flaky_env):
    manager, server, _ = flaky_env
    try:
        await manager.list_tools(server)
        client = manager._clients[server.id]
        with pytest.raises(MCPToolError, match="deliberate-tool-error"):
            await manager._make_mcp_func(server, "fail")()
        assert manager._clients[server.id] is client
        assert "pong" in (await manager._make_mcp_func(server, "ping_tool")()).text
    finally:
        await manager.shutdown()


@pytest.mark.anyio
async def test_stdio_server_notifications_do_not_create_client_logs(flaky_env, caplog):
    caplog.set_level(logging.DEBUG, logger="mcp_client")
    manager, server, _ = flaky_env
    try:
        assert "pong" in (await manager._make_mcp_func(server, "ping_tool")()).text
        assert not any(record.name == "mcp_client" for record in caplog.records)
    finally:
        await manager.shutdown()


@pytest.mark.anyio
async def test_fractional_call_timeout_preserves_connection(flaky_env):
    manager, server, _ = flaky_env
    try:
        await manager.list_tools(server)
        client = manager._clients[server.id]
        server.timeout = 0.05
        with pytest.raises(McpError, match="0.05 seconds"):
            await manager._make_mcp_func(server, "slow")(delay=0.5)
        assert manager._clients[server.id] is client
        server.timeout = 5
        assert "pong" in (await manager._make_mcp_func(server, "ping_tool")()).text
    finally:
        await manager.shutdown()


@pytest.mark.anyio
async def test_failed_handshake_leaves_no_connection_task(flaky_env):
    manager, server, _ = flaky_env
    server.args = ["-c", "raise RuntimeError('handshake-failed')"]
    try:
        assert await manager.list_tools(server) == []
        assert not manager._clients
        assert not any(
            task.get_name() == f"mcp-connection-{server.id}"
            for task in asyncio.all_tasks()
        )
    finally:
        await manager.shutdown()


@pytest.fixture(params=[
    ("sse", False, False),
    ("streamable_http", False, False),
    ("streamable_http", True, False),
    ("streamable_http", True, True),
])
async def http_env(request, tmp_path, monkeypatch):
    from core.agent import mcp_mgr

    transport, json_response, stateless_http = request.param
    # Each fixture runs a fresh server; SSE shutdown state is process-global.
    monkeypatch.setattr(AppStatus, "should_exit", False)
    monkeypatch.setattr(mcp_mgr, "MCP_CONFIG_PATH", tmp_path / "mcp.json")
    mcp = FastMCP(
        "network", json_response=json_response, stateless_http=stateless_http,
    )

    @mcp.tool()
    async def echo(value: int, ctx: Context) -> dict[str, int | str | None]:
        await ctx.warning("network-server-log")
        await ctx.report_progress(1, 2, message="network-tool-progress")
        return {
            "value": value,
            "header": ctx.request_context.request.headers.get("x-kiraai-test"),
        }

    @mcp.tool()
    def fail() -> str:
        raise ValueError("network-tool-error")

    app = mcp.sse_app() if transport == "sse" else mcp.streamable_http_app()
    # Binding port zero reserves a free port without touching existing services.
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    web_server = uvicorn.Server(uvicorn.Config(
        app, log_config=None, access_log=False, lifespan="on",
    ))
    serving = asyncio.create_task(web_server.serve(sockets=[listener]))
    manager = MCPManager(_DummyLLM())
    path = "/sse" if transport == "sse" else "/mcp"
    server = MCPServer(
        type=transport, id="network", enabled=True, name="network",
        url=f"http://127.0.0.1:{port}{path}", headers={"x-kiraai-test": "present"},
    )
    manager.add_server(server)

    async def wait_started():
        while not web_server.started:
            if serving.done():
                await serving
                raise RuntimeError("Test HTTP server failed to start")
            await asyncio.sleep(0.01)

    try:
        await asyncio.wait_for(wait_started(), timeout=5)
        yield manager, server
    finally:
        try:
            await manager.shutdown()
        finally:
            web_server.should_exit = True
            try:
                await asyncio.wait_for(serving, timeout=10)
            finally:
                listener.close()
        with socket.socket() as probe:
            probe.settimeout(0.2)
            assert probe.connect_ex(("127.0.0.1", port)) != 0


@pytest.mark.anyio
async def test_http_transports_preserve_headers_results_and_connection(http_env, caplog):
    caplog.set_level(logging.DEBUG, logger="mcp_client")
    manager, server = http_env
    tools = await manager.list_tools(server)
    assert {tool["name"] for tool in tools} == {"echo", "fail"}
    client = manager._clients[server.id]
    connection_task = client._task
    echo = manager._make_mcp_func(server, "echo")

    results = await asyncio.gather(echo(value=7), echo(value=8))
    assert '"value": 7' in results[0].text
    assert '"value": 8' in results[1].text
    assert all('"header": "present"' in result.text for result in results)
    assert all("Structured result:" in result.text for result in results)
    assert not any(record.name == "mcp_client" for record in caplog.records)
    with pytest.raises(MCPToolError, match="network-tool-error"):
        await manager._make_mcp_func(server, "fail")()
    assert manager._clients[server.id] is client
    assert '"value": 9' in (await echo(value=9)).text

    await asyncio.create_task(manager.shutdown())
    assert connection_task.done()
    assert not client.is_connected()
