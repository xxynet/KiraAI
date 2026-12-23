import asyncio
import json
import threading

import pytest

from core.config import ConfigError, KiraConfig, config_loader
from core.provider import (
    BaseProvider,
    ModelType,
    ProviderAPIError,
    ProviderManager,
)
from core.provider.openai_responses import OpenAICompatibleResponsesClient


class ConfigProvider(BaseProvider):
    models = {ModelType.LLM: OpenAICompatibleResponsesClient}


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(config_loader, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(ProviderManager, "_registry", {"config_test": ConfigProvider})
    instance = object.__new__(ProviderManager)
    instance._providers = {}
    instance.kira_config = KiraConfig({"providers": {}})
    for key in ("first", "second"):
        entry = {
            "format": "config_test",
            "provider_config": {
                "base_url": "https://example.invalid/v1",
                "api_key": "old",
            },
            "model_config": {"llm": {"a": {}, "b": {}}},
        }
        instance.kira_config["providers"][key] = entry
        instance.set_provider(key, entry)
    instance.kira_config.save_config(raise_on_error=True)
    return instance


def stored():
    return json.loads(config_loader.CONFIG_PATH.read_text(encoding="utf8"))


@pytest.mark.asyncio
async def test_concurrent_patches_are_merged_and_reloaded(manager):
    first = manager.get_provider("first")
    second = manager.get_provider("second")
    clients = [manager.get_llm("first:a"), manager.get_llm("first:b")]
    patch = {"options": {"nested": 1}}
    await asyncio.gather(
        first.update_config({"api_key": "new"}),
        second.update_config({"api_key": "other"}),
        first.update_config(patch),
    )
    patch["options"]["nested"] = 2
    assert stored() == manager.kira_config
    assert first.provider_config["options"] == {"nested": 1}
    assert first.provider_config["api_key"] == "new"
    assert second.provider_config["api_key"] == "other"
    assert all(c.model.provider_config == first.provider_config for c in clients)
    assert all(c.client is None for c in clients)
    assert manager.get_provider("first") is first


@pytest.mark.asyncio
async def test_failed_write_keeps_published_config(manager, monkeypatch):
    provider = manager.get_provider("first")
    client = manager.get_llm("first:a")
    previous = stored()

    def fail(*args):
        raise OSError("simulated write failure")

    monkeypatch.setattr(config_loader.os, "replace", fail)
    await provider.update_config({"api_key": "old"})
    with pytest.raises(ConfigError):
        await provider.update_config({"api_key": "new"})
    assert stored() == previous
    assert client.model.provider_config["api_key"] == "new"
    assert provider.provider_config["api_key"] == "new"
    assert (
        manager.kira_config["providers"]["first"]["provider_config"]
        == provider.provider_config
    )


@pytest.mark.asyncio
async def test_stale_instance_cannot_overwrite_replacement(manager):
    old = manager.get_provider("first")
    manager.set_provider("first", manager.kira_config["providers"]["first"])
    with pytest.raises(ProviderAPIError, match="no longer active"):
        await old.update_config({"api_key": "stale"})
    assert stored() == manager.kira_config
    assert manager.get_provider("first").provider_config["api_key"] == "old"


@pytest.mark.asyncio
@pytest.mark.parametrize("synchronous", [True, False])
async def test_late_snapshot_is_discarded_without_retry(
    manager, monkeypatch, synchronous
):
    config = manager.kira_config
    provider = manager.get_provider("first")
    client = manager.get_llm("first:a")
    write = KiraConfig._write_config
    entered = asyncio.Event()
    resume = threading.Event()
    loop = asyncio.get_running_loop()
    writes = []

    def pause(self, data, revision, **kwargs):
        writes.append(data)
        if len(writes) == 1:
            loop.call_soon_threadsafe(entered.set)
            assert resume.wait(timeout=5)
        return write(self, data, revision, **kwargs)

    monkeypatch.setattr(KiraConfig, "_write_config", pause)
    task = asyncio.create_task(provider.update_config({"api_key": "new"}))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        assert client.model.provider_config["api_key"] == "new"
        assert provider.provider_config["api_key"] == "new"
        assert stored()["providers"]["first"]["provider_config"]["api_key"] == "old"
        if synchronous:
            config["other"] = "preserved"
            config.save_config(raise_on_error=True)
        else:
            await provider.update_config({"api_key": "latest"})
        assert stored() == config
    finally:
        resume.set()
        await task
    assert len(writes) == 2
    assert writes[0]["providers"]["first"]["provider_config"]["api_key"] == "new"
    assert stored() == config == writes[1]
    assert not list(config_loader.CONFIG_PATH.parent.glob(".system_config.*.tmp"))


@pytest.mark.asyncio
async def test_registered_provider_can_update_empty_config(manager, monkeypatch):
    monkeypatch.setattr(
        ProviderManager, "_schemas", {"config_test": {"provider_config": []}}
    )
    assert manager.register_provider("registered", "config_test")
    provider = next(
        p
        for p in manager.get_all_providers().values()
        if p.provider_name == "registered"
    )
    assert provider.provider_config == {}
    await provider.update_config({"api_key": "initial"})
    assert stored()["providers"][provider.provider_id]["provider_config"] == {
        "api_key": "initial"
    }
