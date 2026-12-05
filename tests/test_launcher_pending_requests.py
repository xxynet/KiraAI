import asyncio
import threading
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from core.db.mixins import messages
from core.launcher import KiraLauncher
from webui.app import KiraWebUI
from webui.routes.settings import SettingsRoutes


@pytest.mark.anyio
@pytest.mark.parametrize("helper", ["storage", "message_search"])
@pytest.mark.parametrize("completion", ["released", "pending", "interrupted"])
async def test_startup_shutdown_respects_requests_deferring_cancellation(
    monkeypatch, session_db, helper, completion
):
    loop = asyncio.get_running_loop()
    worker_entered = asyncio.Event()
    cancel_phase = asyncio.Event()
    release_worker = threading.Event()
    active = False
    request_task = None
    teardown_states = []
    startup_error = RuntimeError("initialization failed")

    def worker(*args):
        loop.call_soon_threadsafe(worker_entered.set)
        if not release_worker.wait(10):
            raise TimeoutError("Test worker was not released")
        return True

    monkeypatch.setattr(messages, "_message_chain_matches", worker)

    @asynccontextmanager
    async def lifespan(app):
        yield
        teardown_states.append(("asgi", active))

    app = FastAPI(lifespan=lifespan)

    @app.get("/probe")
    async def probe():
        nonlocal active, request_task
        request_task = asyncio.current_task()
        async with session_db.db.get_session() as session:
            await session.execute(text("SELECT 1"))
            active = True
            try:
                if helper == "storage":
                    await SettingsRoutes._run_storage_worker(worker)
                else:
                    await messages._matching_message_records(
                        [SimpleNamespace(chain=[])], "test"
                    )
            finally:
                active = False
        return {"ok": True}

    async def initialize(**kwargs):
        await worker_entered.wait()
        raise startup_error

    async def stop():
        teardown_states.append(("lifecycle", active))

    lifecycle = SimpleNamespace(init_and_run_system=initialize, stop=stop)
    webui = object.__new__(KiraWebUI)
    webui.app = app
    webui.lifecycle = lifecycle
    webui.is_prod = True
    webui.access_token = "test-token"
    webui.access_token_generated = False
    launcher = KiraLauncher()
    launcher.logger = Mock()
    launcher.logger.warning.side_effect = lambda *args: cancel_phase.set()
    monkeypatch.setattr("core.launcher.KiraLifecycle", lambda **kwargs: lifecycle)
    monkeypatch.setattr("core.launcher.Statistics", Mock())
    monkeypatch.setattr("core.launcher.KiraWebUI", lambda **kwargs: webui)
    monkeypatch.setattr("core.utils.dist_checker.ensure_dist", AsyncMock())
    monkeypatch.setattr(
        "core.launcher._load_webui_config", lambda: {"host": "127.0.0.1", "port": 0}
    )
    monkeypatch.setattr("core.launcher.STARTUP_DRAIN_TIMEOUT", 0.25)
    monkeypatch.setattr("core.launcher.STARTUP_CANCEL_TIMEOUT", 0.1)
    handler = loop.get_exception_handler()
    start_task = asyncio.create_task(launcher.start())
    http_task = None
    try:

        async def ready():
            while not hasattr(webui, "server") or not webui.server.started:
                await asyncio.sleep(0.01)

        await asyncio.wait_for(ready(), timeout=5)
        listener = webui.server.servers[0]
        port = listener.sockets[0].getsockname()[1]
        async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
            http_task = asyncio.create_task(
                client.get(f"http://127.0.0.1:{port}/probe")
            )
            await asyncio.wait_for(cancel_phase.wait(), timeout=5)
            if completion == "released":
                release_worker.set()
            elif completion == "interrupted":
                start_task.cancel()
            with pytest.raises(RuntimeError) as error:
                await asyncio.wait_for(asyncio.shield(start_task), timeout=5)
            assert error.value is startup_error
            assert not listener.is_serving()
            assert not listener.sockets
            if completion == "released":
                assert request_task.done()
                assert teardown_states == [("asgi", False), ("lifecycle", False)]
            else:
                assert active
                assert not request_task.done()
                assert teardown_states == []
                assert not webui.lifespan_task.done()
                assert any(
                    "skipping shared lifecycle" in str(call)
                    for call in launcher.logger.error.call_args_list
                )
                release_worker.set()
            await asyncio.gather(request_task, http_task, return_exceptions=True)
            assert not active
    finally:
        release_worker.set()
        if request_task is not None:
            await asyncio.gather(request_task, return_exceptions=True)
        if not start_task.done():
            start_task.cancel()
        await asyncio.gather(start_task, return_exceptions=True)
        if http_task is not None:
            await asyncio.gather(http_task, return_exceptions=True)
        if hasattr(webui, "server"):
            webui.server.should_exit = True
            for listener in getattr(webui.server, "servers", ()):
                listener.close()
            if getattr(webui, "lifespan_task", None) is not None:
                if not webui.lifespan_task.done():
                    await asyncio.wait_for(webui.server.lifespan.shutdown(), timeout=5)
                await webui.lifespan_task
        loop.set_exception_handler(handler)
