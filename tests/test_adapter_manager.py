import asyncio

import pytest

from core.adapter import AdapterContext, BaseAdapter
from core.adapter.adapter_info import AdapterInfo
from core.adapter.adapter_registry import AdapterManager


def test_adapter_name_rejects_colon():
    with pytest.raises(ValueError, match="must not contain"):
        AdapterManager._validate_adapter_name("my:adapter")


def test_adapter_name_allows_regular_name():
    AdapterManager._validate_adapter_name("my-adapter")

class _SavingConfig(dict):
    def __init__(self, value):
        super().__init__(value)
        self.save_count = 0

    def save_config(self):
        self.save_count += 1


class _DelayedFailingAdapter(BaseAdapter):
    def __init__(self, info):
        super().__init__(AdapterContext(info, asyncio.Queue()))

    async def start(self):
        await asyncio.sleep(0)
        raise RuntimeError("startup failed")

    async def stop(self):
        return None

    def get_client(self):
        return None


def test_delayed_adapter_start_failure_preserves_enabled_state_and_records_error():
    adapter_id = "delayed-failure"
    info = AdapterInfo(
        enabled=True,
        adapter_id=adapter_id,
        name="delayed-failure",
        platform="test-platform",
    )
    adapter = _DelayedFailingAdapter(info)
    manager = object.__new__(AdapterManager)
    manager._adapters = {info.name: adapter}
    manager._adapter_tasks = {}
    manager.kira_config = _SavingConfig(
        {"adapters": {adapter_id: {"enabled": True}}}
    )
    manager.adas_config = manager.kira_config["adapters"]

    async def run_startup():
        await manager.start_adapter(info.name)
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    asyncio.run(run_startup())

    assert info.name not in manager._adapters
    assert info.name not in manager._adapter_tasks
    assert manager.kira_config["adapters"][adapter_id]["enabled"] is True
    assert manager.kira_config.save_count == 0
    assert "RuntimeError: startup failed" in manager._adapter_errors[adapter_id].traceback


class _CancellationResistantStartAdapter:
    def __init__(self, release_event):
        self.release_event = release_event
        self.stop_calls = 0

    async def start(self):
        try:
            await self.release_event.wait()
        except asyncio.CancelledError:
            await self.release_event.wait()

    async def stop(self):
        self.stop_calls += 1


@pytest.mark.asyncio
async def test_stop_adapter_bounds_wait_for_cancellation_resistant_start_task(monkeypatch):
    monkeypatch.setattr("core.adapter.adapter_registry.ADAPTER_STOP_TIMEOUT", 0.01)
    release_event = asyncio.Event()
    adapter = _CancellationResistantStartAdapter(release_event)
    manager = object.__new__(AdapterManager)
    manager._adapters = {"test": adapter}
    start_task = asyncio.create_task(adapter.start())
    manager._adapter_tasks = {"test": start_task}
    await asyncio.sleep(0)

    await manager.stop_adapter("test")

    assert adapter.stop_calls == 1
    assert "test" not in manager._adapters
    release_event.set()
    await start_task


class _BlockingStopAdapter:
    async def stop(self):
        await asyncio.Event().wait()


@pytest.mark.asyncio
async def test_delete_adapter_uses_bounded_stop(monkeypatch):
    monkeypatch.setattr("core.adapter.adapter_registry.ADAPTER_STOP_TIMEOUT", 0.01)
    adapter_id = "blocked-adapter"
    manager = object.__new__(AdapterManager)
    manager._adapters = {"blocked": _BlockingStopAdapter()}
    manager._adapter_tasks = {}
    manager.kira_config = _SavingConfig(
        {"adapters": {adapter_id: {"name": "blocked"}}}
    )
    manager.adas_config = manager.kira_config["adapters"]

    assert await manager.delete_adapter(adapter_id) is True
    assert "blocked" not in manager._adapters
    assert adapter_id not in manager.kira_config["adapters"]
    assert manager.kira_config.save_count == 1


@pytest.mark.asyncio
async def test_failed_adapter_remains_enabled_in_api_and_can_recover(monkeypatch):
    from types import SimpleNamespace

    from webui.routes.adapters import AdaptersRoutes

    class RecoverableAdapter(BaseAdapter):
        failure = True

        async def start(self):
            if self.failure:
                raise RuntimeError("actual connection failure")
            await asyncio.Event().wait()

        async def stop(self):
            pass

        def get_client(self):
            return None

    manager = AdapterManager.__new__(AdapterManager)
    manager._adapters = {}
    manager._adapter_tasks = {}
    manager.event_queue = asyncio.Queue()
    manager.kira_config = _SavingConfig({"adapters": {"test": {
        "enabled": False, "name": "test", "platform": "test", "config": {},
    }}})
    manager.adas_config = manager.kira_config["adapters"]
    monkeypatch.setattr(manager, "get_adapter_class", lambda _: RecoverableAdapter)
    routes = AdaptersRoutes(None, SimpleNamespace(
        adapter_manager=manager, kira_config=manager.kira_config,
    ))

    info = await manager.update_adapter("test", status="active")
    assert info.enabled
    assert info.error.message == "RuntimeError: actual connection failure"
    assert "Traceback (most recent call last)" in info.error.traceback
    assert not manager._adapters
    listed = await routes.list_adapters()
    fetched = await routes.get_adapter("test")
    assert listed[0].status == fetched.status == "active"
    assert listed[0].error == fetched.error == info.error
    assert fetched.model_dump()["error"]["message"] == info.error.message
    assert fetched.model_dump()["error"]["traceback"] == info.error.traceback
    assert manager.kira_config["adapters"]["test"]["enabled"] is True

    RecoverableAdapter.failure = False
    try:
        recovered = await manager.update_adapter("test", status="active")
        assert recovered.enabled and recovered.error is None
        assert manager.get_adapter("test") is not None
        assert (await routes.list_adapters())[0].error is None
    finally:
        await manager.update_adapter("test", status="inactive")
    assert manager.get_adapter_info("test").error is None
    assert not manager._adapter_tasks


@pytest.mark.asyncio
async def test_disabling_and_deleting_failed_adapter_clear_runtime_error():
    manager = AdapterManager.__new__(AdapterManager)
    manager._adapters = {}
    manager._adapter_tasks = {}
    manager.kira_config = _SavingConfig({"adapters": {"test": {
        "enabled": True, "name": "test", "platform": "test",
    }}})
    manager.adas_config = manager.kira_config["adapters"]
    manager._adapter_errors["test"] = "failure"
    await manager.update_adapter("test", status="inactive")
    assert manager.get_adapter_info("test").error is None
    manager._adapter_errors["test"] = "failure"
    assert await manager.delete_adapter("test")
    assert "test" not in manager._adapter_errors


def test_error_summary_preserves_multiline_message_and_traceback_preserves_cause():
    manager = AdapterManager.__new__(AdapterManager)
    try:
        try:
            raise ConnectionError("upstream unavailable")
        except ConnectionError as cause:
            raise RuntimeError("Could not connect\nPlease check the endpoint") from cause
    except RuntimeError as error:
        manager._record_adapter_error("test", "test", error)
    recorded = manager._adapter_errors["test"]
    assert recorded.message == "RuntimeError: Could not connect\nPlease check the endpoint"
    assert "ConnectionError: upstream unavailable" in recorded.traceback
    assert "The above exception was the direct cause" in recorded.traceback
    assert recorded.message in recorded.traceback


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_unavailable_platform_preserves_enabled_state_and_exposes_error(enabled):
    from types import SimpleNamespace

    from webui.routes.adapters import AdaptersRoutes

    platform = "plugin-platform-that-is-not-registered"
    manager = AdapterManager.__new__(AdapterManager)
    manager._adapters = {}
    manager._adapter_tasks = {}
    manager.kira_config = _SavingConfig({"adapters": {"plugin-adapter": {
        "enabled": enabled, "name": "plugin-adapter", "platform": platform,
        "config": {},
    }}})
    manager.adas_config = manager.kira_config["adapters"]
    manager._record_adapter_error("plugin-adapter", "plugin-adapter", RuntimeError("old failure"))
    routes = AdaptersRoutes(None, SimpleNamespace(
        adapter_manager=manager, kira_config=manager.kira_config,
    ))

    info = await manager.update_adapter("plugin-adapter", status="active")

    assert info.enabled
    assert info.error.message == f"ValueError: No adapter registered for platform {platform}"
    assert "Traceback (most recent call last)" in info.error.traceback
    assert "old failure" not in info.error.message
    assert manager.kira_config["adapters"]["plugin-adapter"]["enabled"] is True
    assert manager.kira_config.save_count == 1
    assert not manager._adapters and not manager._adapter_tasks
    response = await routes.get_adapter("plugin-adapter")
    assert response.status == "active"
    assert response.error == info.error
    assert (await routes.list_adapters())[0].error == info.error

    await manager.update_adapter("plugin-adapter", status="inactive")
    assert manager.get_adapter_info("plugin-adapter").error is None


@pytest.mark.asyncio
async def test_unavailable_platform_records_registration_error_but_skips_disabled_adapter():
    manager = AdapterManager.__new__(AdapterManager)
    info = AdapterInfo(True, "missing", "missing", "unregistered-test-platform")
    with pytest.raises(ValueError, match="No adapter registered"):
        await manager.register_adapter(info)
    assert "No adapter registered" in manager._adapter_errors[info.adapter_id].message
    info.enabled = False
    await manager.register_adapter(info)
    assert info.adapter_id not in manager._adapter_errors
