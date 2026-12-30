from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.plugin import PluginManager, registry
from core.plugin.components import PluginComponents
from core.plugin.plugin_context import PluginContext
from webui.routes.plugins import PluginsRoutes


@pytest.fixture(autouse=True)
def isolated_plugin_components(monkeypatch):
    monkeypatch.setattr(registry, "_plugin_components", {})


def make_context(monkeypatch):
    monkeypatch.setattr(PluginManager, "_load_plugin_state", lambda self: None)
    context = object.__new__(PluginContext)
    manager = PluginManager(ctx=context)
    context.plugin_mgr = manager
    manager.get_plugin_id_for_module = Mock(return_value="first")
    return context, manager


def test_context_theme_ownership_merge_replace_and_clear(monkeypatch):
    ctx, manager = make_context(monkeypatch)
    common = {"--color-accent": "#111111"}
    ctx.set_webui_theme(common, dark={"--color-accent": "#222222"})
    comp = registry._plugin_components["first"]
    assert comp.has_any()
    assert comp.webui_theme["tokens"] == common
    manager.get_plugin_id_for_module.assert_called_with(__name__)
    common["--color-accent"] = "red"
    assert manager.get_webui_theme() == {
        "light": {"--color-accent": "#111111"}, "dark": {"--color-accent": "#222222"},
    }
    manager.get_plugin_id_for_module.return_value = "second"
    ctx.set_webui_theme({"--color-accent": "#333333"})
    assert manager.get_webui_theme()["dark"]["--color-accent"] == "#333333"
    ctx.set_webui_theme({})
    assert manager.get_webui_theme()["dark"]["--color-accent"] == "#222222"
    manager.get_plugin_id_for_module.return_value = "first"
    ctx.set_webui_theme({"--color-accent": "#444444"})
    assert manager.get_webui_theme()["dark"]["--color-accent"] == "#444444"
    ctx.set_webui_theme(light={"--color-page": "white"})
    assert manager.get_webui_theme() == {"light": {"--color-page": "white"}, "dark": {}}
    ctx.set_webui_theme({})
    assert manager.get_webui_theme() == {"light": {}, "dark": {}}
    assert not comp.has_any()


def test_component_theme_is_independent_and_empty_set_clears():
    first = PluginComponents()
    second = PluginComponents()
    first.set_webui_theme({"--color-accent": "green"})
    assert first.has_any()
    assert not second.has_any()
    first.set_webui_theme()
    assert not first.has_any()
    assert first.webui_theme == {}


def test_empty_tokens_reset_common_light_and_dark_overrides(monkeypatch):
    ctx, manager = make_context(monkeypatch)
    ctx.set_webui_theme(
        {"--color-accent": "green"},
        light={"--color-accent-strong": "darkgreen"},
        dark={"--color-accent-strong": "lightgreen"},
    )
    ctx.set_webui_theme({})
    assert registry._plugin_components["first"].webui_theme == {}
    assert manager.get_webui_theme() == {"light": {}, "dark": {}}


def test_latest_component_update_wins_without_reordering_other_components(monkeypatch):
    ctx, manager = make_context(monkeypatch)
    registry._ensure_components("second")
    ctx.set_webui_theme({"--color-accent": "green"})
    manager.get_plugin_id_for_module.return_value = "second"
    ctx.set_webui_theme({"--color-accent": "blue"})
    assert manager.get_webui_theme()["light"]["--color-accent"] == "blue"
    manager.get_plugin_id_for_module.return_value = "first"
    ctx.set_webui_theme({"--color-accent": "red"})
    assert manager.get_webui_theme()["light"]["--color-accent"] == "red"
    ctx.set_webui_theme({})
    assert manager.get_webui_theme()["light"]["--color-accent"] == "blue"


@pytest.mark.parametrize("tokens", [
    {"color": "red"}, {"--color-page": "red;display:none"},
    {"--color-page": "url(https://example.test)"}, {"--color-page": "red!important"},
    {"--color-page": ""}, {"--color-page": 123}, {"--bad}": "red"},
    *({"--color-accent": value, "--color-page": "black"} for value in (
        "red\\", "red\\\\", "red\\\n", "red\x00", "red\x7f", "var(--color-accent",
        "red)", "([)]", "[red", '"red', "'red", "red */", r"\75rl(example)",
    )),
])
def test_invalid_theme_is_atomic(monkeypatch, tokens):
    ctx, manager = make_context(monkeypatch)
    ctx.set_webui_theme({"--color-page": "white"})
    before = manager.get_webui_theme()
    with pytest.raises(ValueError):
        ctx.set_webui_theme({"--color-page": "black"}, dark=tokens)
    assert manager.get_webui_theme() == before


def test_theme_values_preserve_complete_declarations(monkeypatch):
    ctx, manager = make_context(monkeypatch)
    tokens = {
        "--color-accent": "var(--color-text-accent, rgb(1, 2, 3))",
        "--color-page": "black",
        "--theme-size": "calc(100% - (2 * 1px))",
        "--theme-label": '\"([label])\"',
    }
    ctx.set_webui_theme(tokens)
    assert manager.get_webui_theme() == {"light": tokens, "dark": tokens}


def test_context_rejects_unowned_calls(monkeypatch):
    ctx, manager = make_context(monkeypatch)
    manager.get_plugin_id_for_module.return_value = None
    for tokens in (None, {}):
        with pytest.raises(RuntimeError, match="not associated"):
            ctx.set_webui_theme(tokens)


def test_disable_filters_and_cleanup_clears_component_theme(monkeypatch):
    ctx, manager = make_context(monkeypatch)
    ctx.set_webui_theme({"--color-page": "white"})
    manager.plugin_enabled["first"] = False
    assert manager.get_webui_theme() == {"light": {}, "dark": {}}
    manager._cleanup_plugin_registration("first")
    assert registry._plugin_components["first"].webui_theme == {}
    manager.plugin_enabled["first"] = True
    assert manager.get_webui_theme() == {"light": {}, "dark": {}}


def test_removing_component_removes_theme_without_separate_manager_storage(monkeypatch):
    ctx, manager = make_context(monkeypatch)
    ctx.set_webui_theme({"--color-accent": "green"})
    registry._plugin_components.pop("first")
    assert manager.get_webui_theme() == {"light": {}, "dark": {}}
    manager.clear_plugin_webui_theme("first")
    assert "first" not in registry._plugin_components


@pytest.mark.anyio
async def test_webui_theme_endpoint_and_auth(monkeypatch):
    ctx, manager = make_context(monkeypatch)
    ctx.set_webui_theme(dark={"--color-page": "black"})
    routes = object.__new__(PluginsRoutes)
    routes.lifecycle = SimpleNamespace(plugin_manager=manager)
    assert await routes.get_webui_theme() == manager.get_webui_theme()
    route = next(r for r in routes.get_routes() if r.path == "/api/plugins/webui/theme")
    from webui.routes.auth import require_auth
    assert route.dependencies[0].dependency is require_auth
    routes.lifecycle.plugin_manager = None
    assert await routes.get_webui_theme() == {"light": {}, "dark": {}}


@pytest.mark.anyio
async def test_failed_plugin_initialization_removes_theme(monkeypatch):
    ctx, manager = make_context(monkeypatch)

    class FailingPlugin:
        def __init__(self, context, config):
            self.ctx = context

        async def initialize(self):
            self.ctx.set_webui_theme({"--color-page": "black"})
            raise RuntimeError("Initialization failed")

    monkeypatch.setattr(registry, "_plugin_classes", {"first": FailingPlugin})
    monkeypatch.setattr(registry, "_plugin_schemas", {})
    monkeypatch.setattr(registry, "_plugin_components", {})
    monkeypatch.setattr(manager, "_load_plugin_config_from_file", lambda _: {})
    await manager.init_plugin("first")
    assert manager.get_webui_theme() == {"light": {}, "dark": {}}
    assert manager.plugin_instances == {}
    assert registry._plugin_components["first"].webui_theme == {}


@pytest.mark.anyio
@pytest.mark.parametrize("fail_terminate", [False, True])
async def test_shutdown_clears_theme_without_plugin_clear_call(monkeypatch, fail_terminate):
    ctx, manager = make_context(monkeypatch)
    ctx.set_webui_theme({"--color-accent": "green"})

    class ThemePlugin:
        async def terminate(self):
            if fail_terminate:
                raise RuntimeError("Termination failed")

    manager.plugin_instances["first"] = ThemePlugin()
    await manager.terminate("first")
    assert manager.get_webui_theme() == {"light": {}, "dark": {}}
    assert registry._plugin_components["first"].webui_theme == {}


@pytest.mark.anyio
async def test_registration_cleanup_clears_theme_if_runtime_cleanup_fails(monkeypatch):
    ctx, manager = make_context(monkeypatch)
    ctx.set_webui_theme({"--color-accent": "green"})

    async def fail_cleanup(plugin_id):
        raise RuntimeError("Runtime cleanup failed")

    monkeypatch.setattr(manager, "_cleanup_plugin_runtime_components", fail_cleanup)
    await manager._cleanup_plugin_components("first")
    assert registry._plugin_components["first"].webui_theme == {}
    assert manager.get_webui_theme() == {"light": {}, "dark": {}}
