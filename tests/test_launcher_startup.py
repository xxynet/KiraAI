import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.launcher import KiraLauncher


@pytest.mark.anyio
@pytest.mark.parametrize("generated", [False, True])
@pytest.mark.parametrize(
    "host, disable_auth, ip_error",
    [
        ("127.0.0.1", False, False),
        ("localhost", False, False),
        ("0.0.0.0", False, False),
        ("0.0.0.0", False, True),
        ("0.0.0.0", True, False),
    ],
)
async def test_webui_info_is_logged_after_initialization(monkeypatch, capsys, host, disable_auth, ip_error, generated):
    launcher = KiraLauncher(disable_webui_auth=disable_auth)
    launcher.logger = Mock()
    webui = SimpleNamespace(run=AsyncMock(), access_token="test-token", access_token_generated=generated and not disable_auth)
    addresses = Mock(return_value=[("Ethernet", "192.0.2.1"), ("Local", "127.0.0.1")])
    if ip_error:
        addresses.side_effect = OSError("interfaces unavailable")

    async def initialize(on_initialized):
        await asyncio.sleep(0)
        launcher.logger.info.assert_not_called()
        assert capsys.readouterr().out == ""
        on_initialized()

    monkeypatch.setattr("core.launcher.KiraLifecycle", lambda **kwargs: SimpleNamespace(
        init_and_run_system=initialize,
    ))
    monkeypatch.setattr("core.launcher.Statistics", Mock())
    monkeypatch.setattr("core.launcher.KiraWebUI", lambda **kwargs: webui)
    monkeypatch.setattr("core.utils.dist_checker.ensure_dist", AsyncMock())
    monkeypatch.setattr("core.launcher._load_webui_config", lambda: {"host": host, "port": 5267})
    monkeypatch.setattr(launcher, "_get_ip_addresses", addresses)
    loop = asyncio.get_running_loop()
    handler = loop.get_exception_handler()
    try:
        await launcher.start()
    finally:
        loop.set_exception_handler(handler)

    effective_host = "127.0.0.1" if disable_auth else host
    webui.run.assert_awaited_once_with(effective_host, 5267)
    messages = [call.args[0] for call in launcher.logger.info.call_args_list]
    assert messages[0] == f"WebUI server started at http://{effective_host}:5267"
    assert messages.count("Access Token: test-token") == int(generated and not disable_auth)
    if generated and not disable_auth:
        assert messages[-1] == "Access Token: test-token"
    assert capsys.readouterr().out == ""
    assert not webui.access_token_generated
    if effective_host in ("localhost", "127.0.0.1"):
        addresses.assert_not_called()
    elif ip_error:
        launcher.logger.warning.assert_called_once_with(
            "Failed to get ip addresses: interfaces unavailable",
        )
    else:
        assert messages.index("Local: http://127.0.0.1:5267") < messages.index("Ethernet: http://192.0.2.1:5267")

    launcher._log_webui_info(effective_host, 5267)
    messages = [call.args[0] for call in launcher.logger.info.call_args_list]
    assert messages.count("Access Token: test-token") == int(generated and not disable_auth)


@pytest.mark.anyio
async def test_failed_initialization_does_not_log_generated_token(monkeypatch, capsys):
    launcher = KiraLauncher()
    launcher.logger = Mock()
    async def initialize(**kwargs):
        raise RuntimeError("initialization failed")

    webui = SimpleNamespace(run=AsyncMock(), access_token="test-token", access_token_generated=True)
    stop = AsyncMock()
    monkeypatch.setattr("core.launcher.KiraLifecycle", lambda **kwargs: SimpleNamespace(
        init_and_run_system=initialize,
        stop=stop,
    ))
    monkeypatch.setattr("core.launcher.Statistics", Mock())
    monkeypatch.setattr("core.launcher.KiraWebUI", lambda **kwargs: webui)
    monkeypatch.setattr("core.utils.dist_checker.ensure_dist", AsyncMock())
    monkeypatch.setattr("core.launcher._load_webui_config", lambda: {"host": "127.0.0.1", "port": 5267})
    loop = asyncio.get_running_loop()
    handler = loop.get_exception_handler()
    try:
        with pytest.raises(RuntimeError, match="initialization failed"):
            await launcher.start()
    finally:
        loop.set_exception_handler(handler)

    assert not any("Access Token:" in str(call) for call in launcher.logger.info.call_args_list)
    launcher.logger.exception.assert_called_once_with("KiraAI startup failed")
    stop.assert_awaited_once()
    webui.run.assert_awaited_once()
    assert capsys.readouterr().out == ""


@pytest.mark.anyio
async def test_startup_failure_stops_webui_before_lifecycle_cleanup(monkeypatch):
    launcher = KiraLauncher()
    launcher.logger = Mock()
    events = []

    async def initialize(**kwargs):
        await asyncio.sleep(0)
        raise RuntimeError("initialization failed")

    async def run_webui(host, port):
        while not server.should_exit:
            await asyncio.sleep(0)
        events.append("webui-stopped")

    async def stop():
        events.append("stop")

    server = SimpleNamespace(started=True, should_exit=False)
    webui = SimpleNamespace(
        run=run_webui, server=server, access_token="test-token", access_token_generated=False
    )
    monkeypatch.setattr(
        "core.launcher.KiraLifecycle",
        lambda **kwargs: SimpleNamespace(
            init_and_run_system=initialize,
            stop=stop,
        ),
    )
    monkeypatch.setattr("core.launcher.Statistics", Mock())
    monkeypatch.setattr("core.launcher.KiraWebUI", lambda **kwargs: webui)
    monkeypatch.setattr("core.utils.dist_checker.ensure_dist", AsyncMock())
    monkeypatch.setattr(
        "core.launcher._load_webui_config", lambda: {"host": "127.0.0.1", "port": 5267}
    )
    loop = asyncio.get_running_loop()
    handler = loop.get_exception_handler()
    try:
        with pytest.raises(RuntimeError, match="initialization failed"):
            await launcher.start()
    finally:
        loop.set_exception_handler(handler)

    assert events == ["webui-stopped", "stop"]


@pytest.mark.anyio
async def test_webui_failure_cancels_initialization_without_unsafe_shared_cleanup(
    monkeypatch,
):
    launcher = KiraLauncher()
    launcher.logger = Mock()
    events = []

    async def initialize(**kwargs):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            events.append("lifecycle-cancelled")
            raise

    async def run_webui(host, port):
        await asyncio.sleep(0)
        raise RuntimeError("webui failed")

    async def stop():
        events.append("stop")

    webui = SimpleNamespace(
        run=run_webui, access_token="test-token", access_token_generated=False
    )
    monkeypatch.setattr(
        "core.launcher.KiraLifecycle",
        lambda **kwargs: SimpleNamespace(
            init_and_run_system=initialize,
            stop=stop,
        ),
    )
    monkeypatch.setattr("core.launcher.Statistics", Mock())
    monkeypatch.setattr("core.launcher.KiraWebUI", lambda **kwargs: webui)
    monkeypatch.setattr("core.utils.dist_checker.ensure_dist", AsyncMock())
    monkeypatch.setattr(
        "core.launcher._load_webui_config", lambda: {"host": "127.0.0.1", "port": 5267}
    )
    loop = asyncio.get_running_loop()
    handler = loop.get_exception_handler()
    try:
        with pytest.raises(RuntimeError, match="webui failed"):
            await launcher.start()
    finally:
        loop.set_exception_handler(handler)

    assert events == ["lifecycle-cancelled"]
    assert "cleanup failed" in str(launcher.logger.exception.call_args_list[-1])


@pytest.mark.anyio
async def test_startup_failure_preserves_original_error_when_cleanup_fails(monkeypatch):
    launcher = KiraLauncher()
    launcher.logger = Mock()

    async def initialize(**kwargs):
        raise RuntimeError("initialization failed")

    async def stop():
        raise RuntimeError("cleanup failed")

    webui = SimpleNamespace(
        run=AsyncMock(), access_token="test-token", access_token_generated=False
    )
    monkeypatch.setattr(
        "core.launcher.KiraLifecycle",
        lambda **kwargs: SimpleNamespace(
            init_and_run_system=initialize,
            stop=stop,
        ),
    )
    monkeypatch.setattr("core.launcher.Statistics", Mock())
    monkeypatch.setattr("core.launcher.KiraWebUI", lambda **kwargs: webui)
    monkeypatch.setattr("core.utils.dist_checker.ensure_dist", AsyncMock())
    monkeypatch.setattr(
        "core.launcher._load_webui_config", lambda: {"host": "127.0.0.1", "port": 5267}
    )
    loop = asyncio.get_running_loop()
    handler = loop.get_exception_handler()
    try:
        with pytest.raises(RuntimeError, match="initialization failed"):
            await launcher.start()
    finally:
        loop.set_exception_handler(handler)

    assert [call.args[0] for call in launcher.logger.exception.call_args_list] == [
        "KiraAI startup failed",
        "KiraAI cleanup failed after startup failure",
    ]
