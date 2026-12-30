"""HTTP regression coverage for registered plugin component summaries."""

from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from core.agent.skills_mgr import SkillInfo
from core.agent.subagent_presets import PluginSubAgentRegistration, SubAgentPreset
from core.plugin import PageMenu, PluginInfo, PluginManager, registry
from core.plugin.components import PluginComponents
from core.plugin.handlers import EventType, Priority
from webui.routes.auth import require_auth
from webui.routes.plugins import PluginsRoutes


@pytest.fixture
def components_client(monkeypatch):
    monkeypatch.setattr(registry, "_plugin_infos", {
        "test-plugin": PluginInfo(plugin_id="test-plugin", display_name="Test Plugin"),
    })
    monkeypatch.setattr(registry, "_plugin_components", {})
    app = FastAPI()
    routes = PluginsRoutes(app, SimpleNamespace(plugin_manager=PluginManager()))
    routes.register()
    app.dependency_overrides[require_auth] = lambda: "admin"
    with TestClient(app) as client:
        yield client


def test_summaries_cover_registered_types_without_runtime_data(components_client, monkeypatch):
    async def handler(*args, **kwargs):
        """Handle plugin events."""

    async def custom_handler(*args, **kwargs):
        pass

    custom_handler._custom_event_name = "plugin_ready"

    class Capability:
        pass

    components = PluginComponents()
    components.register_tool("search", "Search the web", {"private_default": "hidden"}, handler)
    components.register_tag("image", "Generate an image", handler)
    components.register_hook(handler, Priority.MEDIUM, EventType.ON_LOADED)
    components.register_hook(custom_handler, Priority.LOW, EventType.ON_CUSTOM_EVENT)
    components.register_page("/dashboard", handler, menu=PageMenu(
        label={"en": "Dashboard", "zh": "仪表盘"},
    ))
    components.register_page("/plain", handler)
    components.register_api("post", "/action", handler, internal_option="hidden")
    components.register_ws("/stream", handler)
    components.register_static("/assets", "/private/plugin/assets")
    components.register_widget(
        "test-plugin:status", {"en": "Status", "zh": "状态"},
        "", "blue", 0, "small", handler,
    )
    components.register_provider("model-format", {"class": object, "path": "/private/provider"})
    components.register_adapter("chat-platform", {"class": object, "path": "/private/adapter"})
    components.adapter_capabilities.add(("chat-platform", Capability))
    components.register_skill(SkillInfo("lookup", "Find records", Path("/private/lookup")))
    components.register_subagent(
        "review",
        PluginSubAgentRegistration(
            plugin_id="test-plugin",
            preset=SubAgentPreset(name="Reviewer", description="Review changes",
                                  instruction_source="custom", instruction="hidden"),
        ),
    )
    components.set_webui_theme(dark={"--color-accent": "#222222"})
    monkeypatch.setitem(registry._plugin_components, "test-plugin", components)

    response = components_client.get("/api/plugins/test-plugin/components")
    assert response.status_code == 200
    items = response.json()
    assert {item["type"] for item in items} == {
        "tool", "tag", "hook", "page", "api", "websocket", "static",
        "widget", "provider", "adapter", "adapter_capability",
        "skill", "subagent", "webui_theme",
    }
    by_name = {item["name"]: item for item in items}
    assert by_name["search"]["description"] == "Search the web"
    assert by_name["on_loaded: handler"]["description"] == "Handle plugin events."
    assert "plugin_ready: custom_handler" in by_name
    assert by_name["/dashboard"]["description"] == {"en": "Dashboard", "zh": "仪表盘"}
    assert by_name["test-plugin:status"]["description"] == {"en": "Status", "zh": "状态"}
    assert "POST /action" in by_name
    assert "chat-platform: Capability" in by_name
    assert by_name["lookup"]["description"] == "Find records"
    assert by_name["Reviewer"]["description"] == "Review changes"
    assert by_name["dark"]["description"] == "--color-accent"
    assert "#222222" not in response.text
    assert all(set(item) == {"type", "name", "description"} for item in items)
    assert "/private" not in response.text
    assert "hidden" not in response.text


@pytest.mark.parametrize(
    "handler_kind,expected_name",
    [
        ("function", "callback"),
        ("bound_method", "handle"),
        ("partial_function", "callback"),
        ("partial_bound_method", "handle"),
        ("named_partial", "named_callback"),
        ("callable_object", "CallableHook"),
        ("partial_callable_object", "CallableHook"),
    ],
)
def test_hook_summaries_accept_callable_handlers(
    components_client, monkeypatch, handler_kind, expected_name,
):
    """Keep component summaries available for named and unnamed hook callables."""
    async def callback():
        """Handle the plugin event."""

    class CallableHook:
        """Handle events through a callable object."""

        async def __call__(self):
            pass

        async def handle(self):
            pass

    instance = CallableHook()
    handlers = {
        "function": callback,
        "bound_method": instance.handle,
        "partial_function": partial(callback),
        "partial_bound_method": partial(instance.handle),
        "named_partial": partial(callback),
        "callable_object": instance,
        "partial_callable_object": partial(instance),
    }
    handler = handlers[handler_kind]
    if isinstance(handler, partial):
        handler._custom_event_name = "plugin_ready"
    if handler_kind == "named_partial":
        handler.__name__ = "named_callback"
    components = PluginComponents()
    components.register_hook(handler, Priority.MEDIUM, EventType.ON_CUSTOM_EVENT)
    components.register_tool("search", "Search", {}, callback)
    monkeypatch.setitem(registry._plugin_components, "test-plugin", components)

    response = components_client.get("/api/plugins/test-plugin/components")

    assert response.status_code == 200
    items = response.json()
    event_name = "plugin_ready" if isinstance(handler, partial) else "on_custom_event"
    assert {"type": "hook", "name": f"{event_name}: {expected_name}",
            "description": handler.__doc__ or ""} in items
    assert {"type": "tool", "name": "search", "description": "Search"} in items
    assert components.hooks[0].handler is handler


@pytest.mark.parametrize("registered", [False, True])
def test_installed_plugin_without_components_returns_empty(components_client, monkeypatch, registered):
    if registered:
        monkeypatch.setitem(registry._plugin_components, "test-plugin", PluginComponents())
    assert components_client.get("/api/plugins/test-plugin/components").json() == []


def test_components_reject_unknown_plugin(components_client):
    assert components_client.get("/api/plugins/missing/components").status_code == 404


def test_components_require_authentication(components_client):
    components_client.app.dependency_overrides.clear()
    assert components_client.get("/api/plugins/test-plugin/components").status_code == 401


def test_components_report_unavailable_manager():
    app = FastAPI()
    PluginsRoutes(app, SimpleNamespace()).register()
    app.dependency_overrides[require_auth] = lambda: "admin"
    with TestClient(app) as client:
        assert client.get("/api/plugins/test-plugin/components").status_code == 503
