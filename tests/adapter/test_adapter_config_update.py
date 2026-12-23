import asyncio
import json
from types import SimpleNamespace

import pytest

from core.adapter import AdapterManager, BaseAdapter
from core.config import ConfigError, KiraConfig, config_loader
from core.provider import BaseProvider, ProviderManager
from webui.models import AdapterBase
from webui.routes.adapters import AdaptersRoutes


class RunningAdapter(BaseAdapter):
    stopped = False

    async def start(self):
        await asyncio.Event().wait()

    async def stop(self):
        self.stopped = True

    def get_client(self):
        return None


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(config_loader, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(AdapterManager, "scan_adapters", lambda *args: None)
    monkeypatch.setattr(AdapterManager, "_registry", {"test": RunningAdapter})
    entry = {
        "enabled": True,
        "platform": "test",
        "name": "bot",
        "config": {"keep": True},
    }
    config = KiraConfig({"adapters": {"bot.id": entry}, "providers": {}})
    return AdapterManager(config, asyncio.Queue())


def stored():
    return json.loads(config_loader.CONFIG_PATH.read_text(encoding="utf8"))


@pytest.mark.asyncio
async def test_self_update_preserves_instance_but_webui_edit_restarts(manager):
    await manager.register_adapter(manager.get_adapter_info("bot.id"))
    first = manager.get_adapter("bot")
    original = first.config
    try:
        await first.update_config({"token": "new"})
        assert manager.get_adapter("bot") is first
        assert not first.stopped
        assert first.config is first.info.config is original
        assert first.config == {"keep": True, "token": "new"}
        assert stored() == manager.kira_config

        routes = AdaptersRoutes(None, SimpleNamespace(adapter_manager=manager))
        await routes.update_adapter(
            "bot.id",
            AdapterBase(
                name="bot",
                platform="test",
                status="active",
                config={"keep": False},
            ),
        )
        second = manager.get_adapter("bot")
        assert second is not first and first.stopped
        assert second.config == {"keep": False, "token": "new"}
        with pytest.raises(RuntimeError, match="no longer active"):
            await first.update_config({"token": "stale"})
        assert stored() == manager.kira_config
        assert second.config["token"] == "new"
    finally:
        await manager.stop_adapter("bot")


@pytest.mark.asyncio
async def test_adapter_and_provider_share_config_writer(manager, monkeypatch):
    class TestProvider(BaseProvider):
        models = {}

    providers = object.__new__(ProviderManager)
    providers._providers = {}
    providers.kira_config = manager.kira_config
    monkeypatch.setattr(ProviderManager, "_registry", {"test": TestProvider})
    entry = {"format": "test", "provider_config": {}}
    providers.kira_config["providers"]["provider"] = entry
    providers.set_provider("provider", entry)
    await manager.register_adapter(manager.get_adapter_info("bot.id"))
    try:
        adapter = manager.get_adapter("bot")
        provider = providers.get_provider("provider")
        await asyncio.gather(
            adapter.update_config({"cursor": "next"}),
            provider.update_config({"token": "rotated"}),
        )
        assert stored() == manager.kira_config
        assert stored()["adapters"]["bot.id"]["config"]["cursor"] == "next"
        assert stored()["providers"]["provider"]["provider_config"] == {
            "token": "rotated"
        }
    finally:
        await manager.stop_adapter("bot")


@pytest.mark.asyncio
async def test_update_rejects_missing_section_and_keeps_memory_on_save_failure(
    manager, monkeypatch
):
    config = manager.kira_config
    before = stored()
    with pytest.raises(ConfigError):
        await config.update_config(("adapters", "missing", "config"), {"x": 1})

    def fail(*args):
        raise OSError("simulated write failure")

    await manager.register_adapter(manager.get_adapter_info("bot.id"))
    try:
        monkeypatch.setattr(config_loader.os, "replace", fail)
        adapter = manager.get_adapter("bot")
        with pytest.raises(ConfigError):
            await adapter.update_config({"keep": False})
        assert adapter.config == {"keep": False}
        assert adapter.config is config["adapters"]["bot.id"]["config"]
        assert stored() == before
    finally:
        await manager.stop_adapter("bot")
