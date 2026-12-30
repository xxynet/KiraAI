import asyncio
import os
from copy import deepcopy
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI, HTTPException

from core.chat.message_history_cleanup import MessageHistoryCleanup
from core.config import ConfigError, KiraConfig, config_loader
from core.event_bus import EventBus
from core.lifecycle import KiraLifecycle
from core.logging_manager import init_logging
from core.network_env import init_network_env
from core.provider import ProviderManager
from core.temp_monitor import AsyncTempMonitor
from webui.routes.config import ConfigRoutes


@pytest.fixture
def routes(tmp_path, monkeypatch):
    monkeypatch.setattr(config_loader, "CONFIG_PATH", tmp_path / "config.json")
    lifecycle = KiraLifecycle(Mock())
    config = lifecycle.kira_config = KiraConfig()
    monkeypatch.setenv("HTTP_PROXY", "initial")
    monkeypatch.setenv("HTTPS_PROXY", "initial")
    monkeypatch.setattr("core.logging_manager.apply_logging_config", Mock())
    bus = lifecycle.event_bus = EventBus(lifecycle.stats, asyncio.Queue())
    init_network_env(config, bus)
    init_logging(config, bus)
    assert len(bus.subscribers["config_changed"]) == 2
    lifecycle.temp_monitor = AsyncTempMonitor(
        str(tmp_path / "temp"), config, event_bus=bus
    )
    lifecycle.message_history_cleanup = MessageHistoryCleanup(
        None, config, event_bus=bus
    )
    lifecycle.message_history_cleanup.notify_config_changed = Mock()
    return ConfigRoutes(FastAPI(), lifecycle)


@pytest.mark.anyio
async def test_change_is_published_once_and_applied_by_subscribers(routes):
    lifecycle = routes.lifecycle
    bus = lifecycle.event_bus
    payload = {
        "logging": {"log_level": "DEBUG"},
        "network": {"http_proxy": "http://localhost"},
    }
    await routes.update_configuration(payload)
    from core.logging_manager import apply_logging_config

    apply_logging_config.assert_called_once()
    assert os.environ["HTTP_PROXY"] == "initial"
    event = bus.event_queue.get_nowait()
    assert event.event_type == "config_changed"
    assert event.payload == {"sections": {"logging", "network"}}
    assert KiraConfig()["network"]["http_proxy"] == "http://localhost"
    await bus._process_event(event)
    assert apply_logging_config.call_count == 2
    assert apply_logging_config.call_args.kwargs["log_level"] == "DEBUG"
    assert os.environ["HTTP_PROXY"] == os.environ["HTTPS_PROXY"] == "http://localhost"
    lifecycle.message_history_cleanup.notify_config_changed.assert_not_called()

    await routes.update_configuration({**payload, "adapters": {"stale": {}}})
    assert bus.event_queue.empty()
    bot = {**lifecycle.kira_config["bot_config"], "cache": {"max_files": 123}}
    await routes.update_configuration({"bot_config": bot})
    await bus._process_event(bus.event_queue.get_nowait())
    assert lifecycle.temp_monitor.max_files == 123
    lifecycle.message_history_cleanup.notify_config_changed.assert_called_once()
    assert apply_logging_config.call_count == 2
    assert apply_logging_config.call_args.kwargs["log_level"] == "DEBUG"
    assert os.environ["HTTP_PROXY"] == os.environ["HTTPS_PROXY"] == "http://localhost"
    assert bus.get_stats()["errors"] == 0
    assert bus.event_queue.empty()


@pytest.mark.anyio
async def test_failed_save_restores_config_without_publishing(routes, monkeypatch):
    config = routes.lifecycle.kira_config
    previous = config["logging"]
    monkeypatch.setattr(
        KiraConfig,
        "save_config_async",
        AsyncMock(side_effect=ConfigError("write failed")),
    )
    with pytest.raises(HTTPException) as exc:
        await routes.update_configuration({"logging": {"log_level": "DEBUG"}})
    assert exc.value.status_code == 500
    assert config["logging"] is previous
    assert routes.lifecycle.event_bus.event_queue.empty()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "value",
    [
        None,
        {"session_retention_hours": -1},
        {"max_concurrent_per_session": 0},
        {"max_concurrent_per_session": True},
    ],
)
async def test_invalid_subagent_config_is_rejected_before_save(routes, value):
    config = routes.lifecycle.kira_config
    previous = config["bot_config"]
    with pytest.raises(HTTPException) as exc:
        await routes.update_configuration({"bot_config": {"subagent": value}})
    assert exc.value.status_code == 400
    assert config["bot_config"] is previous
    assert routes.lifecycle.event_bus.event_queue.empty()


@pytest.mark.anyio
async def test_configuration_requires_provider_manager(routes):
    with pytest.raises(HTTPException) as exc:
        await routes.get_configuration()
    assert exc.value.status_code == 503


@pytest.mark.anyio
async def test_model_error_only_affects_one_provider(routes, monkeypatch):
    config = routes.lifecycle.kira_config
    raw = {"llm": {"example": {}}}
    config["providers"] = {
        "a": {"name": "A", "model_config": raw},
        "b": {"status": "inactive"},
    }
    manager = object.__new__(ProviderManager)
    manager.kira_config = config
    live = {"llm": {"id": {"model_name": "B"}}}
    monkeypatch.setattr(
        manager, "get_models", Mock(side_effect=[ValueError("invalid"), live])
    )
    routes.lifecycle.provider_manager = manager
    data = await routes.get_configuration()
    assert data["providers"] == [{"id": "a", "name": "A"}, {"id": "b", "name": "b"}]
    assert data["provider_models"] == {"a": raw, "b": live}


@pytest.mark.anyio
@pytest.mark.parametrize(
    "invalid",
    [
        {"log_level": "INVALID"},
        {"log_file_max_size": 0},
        {"log_file_max_size": 1025},
        {"log_file_max_size": True},
        {"log_file_path": 42},
        {"log_file_path": "missing/app.log"},
        {"log_file_path": "."},
    ],
)
async def test_invalid_logging_rejected_before_save(
    routes, tmp_path, monkeypatch, invalid
):
    monkeypatch.chdir(tmp_path)
    config = routes.lifecycle.kira_config
    previous = config["logging"]
    saved = config_loader.CONFIG_PATH.read_bytes()
    with pytest.raises(HTTPException) as exc:
        await routes.update_configuration({"logging": invalid})
    assert exc.value.status_code == 400
    assert config["logging"] is previous
    assert config_loader.CONFIG_PATH.read_bytes() == saved
    assert routes.lifecycle.event_bus.event_queue.empty()


@pytest.mark.anyio
async def test_valid_log_destination_preserves_existing_contents(routes, tmp_path):
    path = tmp_path / "app.log"
    path.write_bytes(b"existing")
    await routes.update_configuration({"logging": {"log_file_path": str(path)}})
    assert path.read_bytes() == b"existing"
    assert KiraConfig()["logging"]["log_file_path"] == str(path)
    assert routes.lifecycle.event_bus.event_queue.get_nowait().payload["sections"] == {
        "logging"
    }


@pytest.mark.anyio
async def test_partial_security_update_preserves_other_settings(routes):
    config = routes.lifecycle.kira_config
    security = config["security"]
    security.update(trust_proxy_headers=True, trusted_proxies=["127.0.0.1"])
    security["login_rate_limit"]["window_seconds"] = 90
    expected = deepcopy(security)
    expected["login_rate_limit"]["max_failures"] = 8

    await routes.update_configuration(
        {"security": {"login_rate_limit": {"max_failures": 8}}}
    )
    await routes.update_configuration({"security": {}})
    assert config["security"] == expected
    assert KiraConfig()["security"] == expected


@pytest.mark.anyio
async def test_security_settings_round_trip(routes):
    security = deepcopy(routes.lifecycle.kira_config["security"])
    assert security["trust_proxy_headers"] is False
    assert security["trusted_proxies"] == []
    security.update(
        trust_proxy_headers=True, trusted_proxies=["127.0.0.1", "fd00::/64"]
    )
    security["login_rate_limit"]["max_failures"] = 8
    response = await routes.update_configuration({"security": security})
    assert response["configuration"]["security"] == security
    assert KiraConfig()["security"] == security


@pytest.mark.anyio
@pytest.mark.parametrize(
    "key,value",
    [
        ("trusted_proxies", ["*"]),
        ("trusted_proxies", ["0.0.0.0/0"]),
        ("trusted_proxies", ["not-an-ip"]),
        ("trust_proxy_headers", "false"),
        ("window_seconds", 0),
        ("max_failures", True),
        ("global_max_failures", -1),
    ],
)
async def test_invalid_security_settings_rejected(routes, key, value):
    original = routes.lifecycle.kira_config["security"]
    security = deepcopy(original)
    target = security if key in security else security["login_rate_limit"]
    target[key] = value
    with pytest.raises(HTTPException) as exc:
        await routes.update_configuration({"security": security})
    assert exc.value.status_code == 400
    assert routes.lifecycle.kira_config["security"] == original
