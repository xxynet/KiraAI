import asyncio
import threading
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from core.launcher import KiraLauncher
from webui.app import KiraWebUI
from webui.routes.settings import SettingsRoutes


@pytest.mark.anyio
@pytest.mark.parametrize("phase", ["startup", "request", "thread"])
@pytest.mark.parametrize("interrupt", [False, True])
async def test_failure_waits_for_real_webui_before_shared_cleanup(
    monkeypatch, session_db, phase, interrupt
):
    entered = asyncio.Event()
    failed = asyncio.Event()
    release = threading.Event()
    hook_release = asyncio.Event()
    request_task = None
    app_task = None
    teardown_states = []
    startup_error = RuntimeError("initialization failed")

    def worker():
        if not release.wait(10):
            raise TimeoutError("Test worker was not released")

    @asynccontextmanager
    async def lifespan(app):
        nonlocal app_task
        app_task = asyncio.current_task()
        if phase == "startup":
            entered.set()
            await hook_release.wait()
        yield
        teardown_states.append(("asgi", request_task is None or request_task.done()))

    app = FastAPI(lifespan=lifespan)

    @app.get("/probe")
    async def probe():
        nonlocal request_task
        request_task = asyncio.current_task()
        async with session_db.db.get_session() as session:
            await session.execute(text("SELECT 1"))
            entered.set()
            if phase == "thread":
                await SettingsRoutes._run_storage_worker(worker)
            else:
                await hook_release.wait()
        return {"ok": True}

    async def initialize(**kwargs):
        await entered.wait()
        raise startup_error

    async def stop():
        assert app_task.done()
        teardown_states.append(
            ("lifecycle", request_task is None or request_task.done())
        )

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
    loop = asyncio.get_running_loop()
    handler = loop.get_exception_handler()
    task = asyncio.create_task(launcher.start(on_failure=failed.set))
    http_task = None
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
            if phase != "startup":

                async def ready():
                    while not hasattr(webui, "server") or not webui.server.started:
                        await asyncio.sleep(0.01)

                await asyncio.wait_for(ready(), timeout=5)
                port = webui.server.servers[0].sockets[0].getsockname()[1]
                http_task = asyncio.create_task(
                    client.get(f"http://127.0.0.1:{port}/probe")
                )
            await asyncio.wait_for(failed.wait(), timeout=5)
            if interrupt:
                task.cancel()
            assert not task.done()
            assert teardown_states == []
            release.set()
            hook_release.set()
            with pytest.raises(RuntimeError) as error:
                await asyncio.wait_for(asyncio.shield(task), timeout=5)
            assert error.value is startup_error
            assert teardown_states == [("asgi", True), ("lifecycle", True)]
            assert all(not server.sockets for server in webui.server.servers)
            if http_task is not None:
                assert (await http_task).status_code == 200
    finally:
        release.set()
        hook_release.set()
        try:
            if not task.done():
                task.cancel()
            await asyncio.wait_for(
                asyncio.gather(task, return_exceptions=True), timeout=5
            )
            if http_task is not None:
                await asyncio.gather(http_task, return_exceptions=True)
        finally:
            if hasattr(webui, "server"):
                webui.server.should_exit = True
                for server in getattr(webui.server, "servers", ()):
                    server.close()
            try:
                if app_task is not None and not app_task.done():
                    app_task.cancel()
                    await asyncio.wait_for(
                        asyncio.gather(app_task, return_exceptions=True), timeout=5
                    )
            finally:
                loop.set_exception_handler(handler)
