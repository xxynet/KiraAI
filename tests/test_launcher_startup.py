import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI

from core.launcher import KiraLauncher
from webui.app import KiraWebUI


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

    launcher.logger.info.assert_not_called()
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

    server = SimpleNamespace(should_exit=False, started=True)

    async def run_webui(host, port):
        while not server.should_exit:
            await asyncio.sleep(0)
        events.append("webui-stopped")

    async def stop():
        events.append("stop")

    webui = SimpleNamespace(
        run=run_webui, server=server,
        access_token="test-token", access_token_generated=False,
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
@pytest.mark.parametrize("ignore_cancellation", [False, True])
async def test_startup_failure_cancels_lifecycle_before_cleanup_when_webui_fails(
    monkeypatch, ignore_cancellation
):
    launcher = KiraLauncher()
    launcher.logger = Mock()
    events = []

    release_lifecycle = asyncio.Event()
    lifecycle_task = None
    if ignore_cancellation:
        monkeypatch.setattr("core.launcher.STARTUP_DRAIN_TIMEOUT", 0.05)
        monkeypatch.setattr("core.launcher.STARTUP_CANCEL_TIMEOUT", 0.05)

    async def initialize(**kwargs):
        nonlocal lifecycle_task
        lifecycle_task = asyncio.current_task()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            events.append("lifecycle-cancelled")
            if not ignore_cancellation:
                raise
        while not release_lifecycle.is_set():
            try:
                await release_lifecycle.wait()
            except asyncio.CancelledError:
                pass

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
            await asyncio.wait_for(launcher.start(), timeout=2)
        if ignore_cancellation:
            assert any(
                "skipping shared lifecycle" in str(call)
                for call in launcher.logger.error.call_args_list
           )
    finally:
        release_lifecycle.set()
        if lifecycle_task is not None:
            await asyncio.gather(lifecycle_task, return_exceptions=True)
        loop.set_exception_handler(handler)

    assert events == (
        ["lifecycle-cancelled"]
        if ignore_cancellation
        else ["lifecycle-cancelled", "stop"]
    )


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


@pytest.mark.anyio
@pytest.mark.parametrize("shutdown_mode", ["graceful", "timeout", "cancel"])
async def test_startup_failure_drains_real_webui_before_lifecycle_cleanup(
    monkeypatch, shutdown_mode
):
    events = []
    request_started = asyncio.Event()
    release_request = asyncio.Event()
    cleanup_started = asyncio.Event()

    @asynccontextmanager
    async def lifespan(app):
        yield
        events.append("webui-shutdown")

    app = FastAPI(lifespan=lifespan)

    @app.get("/probe")
    async def probe():
        request_started.set()
        try:
            await release_request.wait()
        except asyncio.CancelledError:
            events.append("request-cancelled")
            raise
        events.append("request-finished")
        return {"ok": True}

    async def initialize(**kwargs):
        await request_started.wait()
        raise RuntimeError("initialization failed")

    async def stop():
        cleanup_started.set()
        events.append("lifecycle-stop")

    lifecycle = SimpleNamespace(init_and_run_system=initialize, stop=stop)
    webui = object.__new__(KiraWebUI)
    webui.app = app
    webui.lifecycle = lifecycle
    webui.is_prod = True
    webui.access_token = "test-token"
    webui.access_token_generated = False
    launcher = KiraLauncher()
    launcher.logger = Mock()
    monkeypatch.setattr("core.launcher.KiraLifecycle", lambda **kwargs: lifecycle)
    monkeypatch.setattr("core.launcher.Statistics", Mock())
    monkeypatch.setattr("core.launcher.KiraWebUI", lambda **kwargs: webui)
    monkeypatch.setattr("core.utils.dist_checker.ensure_dist", AsyncMock())
    monkeypatch.setattr(
        "core.launcher._load_webui_config", lambda: {"host": "127.0.0.1", "port": 0}
    )

    async def wait_until(predicate):
        while not predicate():
            await asyncio.sleep(0.01)

    if shutdown_mode == "timeout":
        monkeypatch.setattr("core.launcher.STARTUP_DRAIN_TIMEOUT", 0.3)
    loop = asyncio.get_running_loop()
    handler = loop.get_exception_handler()
    start_task = asyncio.create_task(launcher.start())
    request_task = None
    try:
        await asyncio.wait_for(
            wait_until(lambda: hasattr(webui, "server") and webui.server.started),
            timeout=5,
        )
        listener = webui.server.servers[0]
        port = listener.sockets[0].getsockname()[1]
        async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
            request_task = asyncio.create_task(
                client.get(f"http://127.0.0.1:{port}/probe")
            )
            await asyncio.wait_for(request_started.wait(), timeout=5)
            await asyncio.wait_for(
                wait_until(
                    lambda: webui.server.should_exit or cleanup_started.is_set()
                ),
                timeout=5,
            )
            assert webui.server.should_exit
            assert not cleanup_started.is_set()
            if shutdown_mode == "graceful":
                release_request.set()
            elif shutdown_mode == "cancel":
                start_task.cancel()
            with pytest.raises(RuntimeError, match="initialization failed"):
                await asyncio.wait_for(asyncio.shield(start_task), timeout=5)
            response = (await asyncio.gather(request_task, return_exceptions=True))[0]
            if shutdown_mode == "graceful":
                assert response.status_code == 200
                assert events == ["request-finished", "webui-shutdown", "lifecycle-stop"]
            else:
                assert events == ["request-cancelled", "webui-shutdown", "lifecycle-stop"]
            if shutdown_mode == "timeout":
                launcher.logger.warning.assert_called_once()
            assert not listener.is_serving()
            assert not listener.sockets
            assert not webui.server.server_state.tasks
            with pytest.raises(httpx.ConnectError):
                await client.get(f"http://127.0.0.1:{port}/probe")
    finally:
        release_request.set()
        if hasattr(webui, "server"):
            webui.server.should_exit = True
        if not start_task.done():
            start_task.cancel()
        await asyncio.gather(start_task, return_exceptions=True)
        if request_task is not None:
            await asyncio.gather(request_task, return_exceptions=True)
        if hasattr(webui, "server") and hasattr(webui.server, "servers"):
            if any(server.is_serving() for server in webui.server.servers):
                await asyncio.wait_for(webui.server.shutdown(), timeout=5)
        loop.set_exception_handler(handler)


@pytest.mark.anyio
async def test_startup_failure_waits_for_webui_startup_before_requesting_exit(
    monkeypatch,
):
    startup_entered = asyncio.Event()
    release_startup = asyncio.Event()
    startup_failed = asyncio.Event()
    events = []

    @asynccontextmanager
    async def lifespan(app):
        startup_entered.set()
        await release_startup.wait()
        events.append(("startup", webui.server.should_exit))
        yield
        events.append("webui-shutdown")

    async def initialize(**kwargs):
        await startup_entered.wait()
        raise RuntimeError("initialization failed")

    async def stop():
        events.append("lifecycle-stop")

    lifecycle = SimpleNamespace(init_and_run_system=initialize, stop=stop)
    webui = object.__new__(KiraWebUI)
    webui.app = FastAPI(lifespan=lifespan)
    webui.lifecycle = lifecycle
    webui.is_prod = True
    webui.access_token = "test-token"
    webui.access_token_generated = False
    launcher = KiraLauncher()
    launcher.logger = Mock()
    monkeypatch.setattr("core.launcher.KiraLifecycle", lambda **kwargs: lifecycle)
    monkeypatch.setattr("core.launcher.Statistics", Mock())
    monkeypatch.setattr("core.launcher.KiraWebUI", lambda **kwargs: webui)
    monkeypatch.setattr("core.utils.dist_checker.ensure_dist", AsyncMock())
    monkeypatch.setattr(
        "core.launcher._load_webui_config", lambda: {"host": "127.0.0.1", "port": 0}
    )
    loop = asyncio.get_running_loop()
    handler = loop.get_exception_handler()
    launcher.logger.exception.side_effect = lambda *args: startup_failed.set()
    start_task = asyncio.create_task(launcher.start())
    try:
        await asyncio.wait_for(startup_entered.wait(), timeout=5)
        await asyncio.wait_for(startup_failed.wait(), timeout=5)
        release_startup.set()
        with pytest.raises(RuntimeError, match="initialization failed"):
            await asyncio.wait_for(asyncio.shield(start_task), timeout=5)
        assert events == [("startup", False), "webui-shutdown", "lifecycle-stop"]
        assert all(
            not server.is_serving() and not server.sockets
            for server in webui.server.servers
        )
    finally:
        release_startup.set()
        if hasattr(webui, "server"):
            webui.server.should_exit = True
        if not start_task.done():
            start_task.cancel()
        await asyncio.gather(start_task, return_exceptions=True)
        if hasattr(webui, "server") and hasattr(webui.server, "servers"):
            if any(server.is_serving() for server in webui.server.servers):
                await asyncio.wait_for(webui.server.shutdown(), timeout=5)
        loop.set_exception_handler(handler)


@pytest.mark.anyio
@pytest.mark.parametrize("interrupt", [False, True])
async def test_startup_failure_cleans_up_when_webui_never_starts(
    monkeypatch, interrupt
):
    launcher = KiraLauncher()
    launcher.logger = Mock()
    startup_failed = asyncio.Event()
    webui_entered = asyncio.Event()
    events = []
    startup_error = RuntimeError("initialization failed")

    async def initialize(**kwargs):
        await webui_entered.wait()
        raise startup_error

    async def run_webui(host, port):
        webui_entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            events.append("webui-stopped")

    async def stop():
        events.append("lifecycle-stop")

    lifecycle = SimpleNamespace(init_and_run_system=initialize, stop=stop)
    webui = SimpleNamespace(
        run=run_webui,
        server=SimpleNamespace(started=False, should_exit=False),
        access_token="test-token",
        access_token_generated=False,
    )
    monkeypatch.setattr("core.launcher.KiraLifecycle", lambda **kwargs: lifecycle)
    monkeypatch.setattr("core.launcher.Statistics", Mock())
    monkeypatch.setattr("core.launcher.KiraWebUI", lambda **kwargs: webui)
    monkeypatch.setattr("core.utils.dist_checker.ensure_dist", AsyncMock())
    monkeypatch.setattr("core.launcher._load_webui_config", lambda: {})
    monkeypatch.setattr("core.launcher.STARTUP_DRAIN_TIMEOUT", 0.05)
    launcher.logger.exception.side_effect = lambda *args: startup_failed.set()
    loop = asyncio.get_running_loop()
    handler = loop.get_exception_handler()
    task = asyncio.create_task(launcher.start())
    try:
        await asyncio.wait_for(startup_failed.wait(), timeout=2)
        if interrupt:
            task.cancel()
        with pytest.raises(RuntimeError) as error:
            await asyncio.wait_for(asyncio.shield(task), timeout=2)
        assert error.value is startup_error
        assert events == ["webui-stopped", "lifecycle-stop"]
        if not interrupt:
            launcher.logger.warning.assert_called_once()
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        loop.set_exception_handler(handler)


@pytest.mark.anyio
@pytest.mark.parametrize("phase", ["startup", "shutdown"])
@pytest.mark.parametrize("completion", ["graceful", "timeout", "cancel", "resist"])
async def test_startup_failure_settles_real_lifespan_hooks_before_teardown(
    monkeypatch, phase, completion
):
    hook_entered = asyncio.Event()
    release_hook = asyncio.Event()
    startup_failed = asyncio.Event()
    events = []
    teardown_states = []
    startup_error = RuntimeError("initialization failed")
    app_task = None

    async def run_hook():
        hook_entered.set()
        try:
            await release_hook.wait()
        except asyncio.CancelledError:
            events.append("hook-cancelled")
            if completion != "resist":
                raise
            while not release_hook.is_set():
                try:
                    await release_hook.wait()
                except asyncio.CancelledError:
                    pass
        finally:
            if completion != "resist" or release_hook.is_set():
                events.append("hook-finished")

    @asynccontextmanager
    async def lifespan(app):
        nonlocal app_task
        app_task = asyncio.current_task()
        if phase == "startup":
            await run_hook()
        yield
        if phase == "shutdown":
            await run_hook()

    async def initialize(**kwargs):
        if phase == "startup":
            await hook_entered.wait()
        else:
            while not hasattr(webui, "server") or not webui.server.started:
                await asyncio.sleep(0.01)
        raise startup_error

    async def stop():
        teardown_states.append(app_task.done())
        events.append("lifecycle-stop")

    lifecycle = SimpleNamespace(init_and_run_system=initialize, stop=stop)
    webui = object.__new__(KiraWebUI)
    webui.app = FastAPI(lifespan=lifespan)
    webui.lifecycle = lifecycle
    webui.is_prod = True
    webui.access_token = "test-token"
    webui.access_token_generated = False
    launcher = KiraLauncher()
    launcher.logger = Mock()
    launcher.logger.exception.side_effect = lambda *args: startup_failed.set()
    monkeypatch.setattr("core.launcher.KiraLifecycle", lambda **kwargs: lifecycle)
    monkeypatch.setattr("core.launcher.Statistics", Mock())
    monkeypatch.setattr("core.launcher.KiraWebUI", lambda **kwargs: webui)
    monkeypatch.setattr("core.utils.dist_checker.ensure_dist", AsyncMock())
    monkeypatch.setattr(
        "core.launcher._load_webui_config", lambda: {"host": "127.0.0.1", "port": 0}
    )
    if completion in ("timeout", "resist"):
        monkeypatch.setattr("core.launcher.STARTUP_DRAIN_TIMEOUT", 0.2)
        monkeypatch.setattr("core.launcher.STARTUP_CANCEL_TIMEOUT", 0.05)
    loop = asyncio.get_running_loop()
    handler = loop.get_exception_handler()
    task = asyncio.create_task(launcher.start())
    try:
        await asyncio.wait_for(hook_entered.wait(), timeout=5)
        await asyncio.wait_for(startup_failed.wait(), timeout=5)
        if completion == "graceful":
            release_hook.set()
        elif completion == "cancel":
            task.cancel()
            monkeypatch.setattr("core.launcher.STARTUP_CANCEL_TIMEOUT", 0.05)
        with pytest.raises(RuntimeError) as error:
            await asyncio.wait_for(asyncio.shield(task), timeout=5)
        assert error.value is startup_error
        if completion == "resist":
            assert not app_task.done()
            assert teardown_states == []
            assert any(
                "skipping shared lifecycle" in str(call)
                for call in launcher.logger.error.call_args_list
            )
        else:
            assert app_task.done()
            assert teardown_states == [True]
            assert events.index("hook-finished") < events.index("lifecycle-stop")
            assert ("hook-cancelled" in events) == (completion != "graceful")
        assert webui.lifespan_task is app_task
        assert all(
            not listener.is_serving() and not listener.sockets
            for listener in getattr(webui.server, "servers", ())
        )
    finally:
        release_hook.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if app_task is not None:
            await asyncio.wait_for(asyncio.shield(app_task), timeout=5)
        if hasattr(webui, "server"):
            webui.server.should_exit = True
            for listener in getattr(webui.server, "servers", ()):
                listener.close()
        loop.set_exception_handler(handler)
