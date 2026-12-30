"""Integration coverage for plugin-owned runtime component registration."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from core.agent.func_tool_manager import FuncToolManager
from core.agent.skills_mgr import SkillInfo
from core.plugin import EventHandler, PageMenu, PluginPage, registry
from core.plugin.components import PluginComponents
from core.plugin.handlers import EventType, Priority, event_handler_reg
from core.plugin.manager import PluginManager
from core.plugin.plugin_context import PluginContext
from core.tag import BaseTag, tag_registry
from core.utils.tool_utils import BaseTool


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "_plugin_components", {})
    monkeypatch.setattr(registry, "_module_to_plugin", {__name__: "runtime"})
    monkeypatch.setattr(registry, "_plugin_module_paths", {"runtime": tmp_path})
    monkeypatch.setattr(event_handler_reg, "_handlers", {})
    monkeypatch.setattr(tag_registry, "_tags", [])
    monkeypatch.setattr(tag_registry, "_root_tags", [])
    monkeypatch.setattr(PluginManager, "_load_plugin_state", lambda self: None)
    ctx = object.__new__(PluginContext)
    ctx.tool_mgr = FuncToolManager()
    manager = PluginManager(ctx)
    ctx.plugin_mgr = manager
    manager.plugin_instances["runtime"] = SimpleNamespace()
    manager.set_web_app(FastAPI())
    with TestClient(manager._web_app) as client:
        yield ctx, manager, client, tmp_path


@pytest.fixture
def skill_runtime(runtime, monkeypatch):
    from core.agent import skills_mgr

    ctx, manager, _, root = runtime
    data = root / "data"
    (data / "skills").mkdir(parents=True)
    monkeypatch.setattr(skills_mgr, "get_data_path", lambda: data)
    monkeypatch.setattr(skills_mgr, "get_config_path", lambda: data)
    ctx.skills_mgr = skills_mgr.SkillsManager()

    def make_skill(path, name):
        folder = root / path
        folder.mkdir(parents=True, exist_ok=True)
        md = folder / "SKILL.md"
        md.write_text(
            f"---\nname: {name}\ndescription: Use {name}\n---\n", encoding="utf-8"
        )
        return md

    return ctx, manager, make_skill


@pytest.mark.asyncio
async def test_plugin_skill_batch_is_explicit_and_isolates_failures(skill_runtime):
    ctx, manager, make = skill_runtime
    make("data/skills/local", "local")
    make("bundle/a", "first")
    make("bundle/b", "broken").write_text("bad", encoding="utf-8")
    make("bundle/c", "local")
    make("bundle/d", "first")
    make("bundle/e", "last")
    make("bundle/ignored/nested", "nested")
    ctx.skills_mgr.refresh_skills()
    assert [s.name for s in ctx.skills_mgr.skills_info] == ["local"]
    registered = await ctx.register_skill("bundle")
    assert [s.name for s in registered] == ["first", "last"]
    assert all(isinstance(s, SkillInfo) for s in registered)
    assert registered == ctx.skills_mgr.skills_info[1:]
    components = registry._plugin_components["runtime"]
    assert components.skills[0] is ctx.skills_mgr.skills_info[1]
    assert components.skills[0] is not registered[0]
    registered[0].name = "changed"
    registered[0].plugin_id = None
    registered[1].enabled = False
    assert ctx.skills_mgr.skills_info[1].name == "first"
    assert ctx.skills_mgr.skills_info[1].plugin_id == "runtime"
    assert ctx.skills_mgr.skills_info[2].enabled
    assert await ctx.register_skill("bundle") == []
    assert await ctx.register_skill("bundle/b") == []
    assert not await ctx.unregister_skill("local")
    assert not await manager.unregister_plugin_skill("other", "first")
    ctx.skills_mgr.set_skill_enabled("last", False)
    assert not components.skills[1].enabled
    ctx.skills_mgr.refresh_skills()
    assert [(s.name, s.enabled) for s in ctx.skills_mgr.skills_info] == [
        ("local", True),
        ("first", True),
        ("last", False),
    ]
    assert await ctx.unregister_skill("last")
    assert [skill.name for skill in components.skills] == ["first"]
    (last,) = await ctx.register_skill("bundle/e")
    assert last.name == "last" and not last.enabled
    assert not ctx.skills_mgr.skills_info[-1].enabled
    await manager._cleanup_plugin_runtime_components("runtime")
    assert not components.skills
    assert [s.name for s in ctx.skills_mgr.skills_info] == ["local"]
    with pytest.raises(ValueError):
        await ctx.register_skill("../")
    with pytest.raises(ValueError):
        await ctx.register_skill("missing")


@pytest.mark.asyncio
async def test_plugin_skill_conflict_keeps_owner_until_unload(skill_runtime):
    ctx, manager, make = skill_runtime
    make("single", "shared")
    second = make("other/bundle/a", "shared")
    make("other/bundle/b", "unique")
    registry._plugin_module_paths["other"] = second.parents[2]
    manager.plugin_instances["other"] = SimpleNamespace()

    await ctx.register_skill("single")
    registered = await manager.register_plugin_skill("other", "bundle")
    assert [s.name for s in registered] == ["unique"]
    assert not await manager.unregister_plugin_skill("other", "shared")
    assert ctx.skills_mgr.skills_info[0].plugin_id == "runtime"

    await manager._cleanup_plugin_runtime_components("runtime")
    (claimed,) = await manager.register_plugin_skill("other", "bundle/a")
    assert (claimed.name, claimed.plugin_id) == ("shared", "other")
    await manager._cleanup_plugin_runtime_components("other")
    assert not ctx.skills_mgr.skills_info


@pytest.mark.asyncio
async def test_refresh_only_reloads_local_skills(skill_runtime):
    ctx, _, make = skill_runtime
    make("single", "demo")
    await ctx.register_skill("single")
    manager = ctx.skills_mgr
    (plugin_skill,) = manager.skills_info
    make("data/skills/local", "local")
    make("data/skills/conflict", "demo")
    manager.skills_config.write_text(
        '{"local": false, "demo": false}', encoding="utf-8"
    )

    manager.refresh_skills()

    local, retained = manager.skills_info
    assert local.name == "local" and not local.enabled
    assert retained is plugin_skill and retained.enabled


@pytest.mark.asyncio
async def test_plugin_skill_read_access_tracks_scope_and_lifecycle(skill_runtime):
    from core.plugin.builtin_plugins.agent.main import AgentPlugin

    ctx, _, make = skill_runtime
    md = make("single", "demo")
    make("single/sub", "nested")
    sibling = make("sibling", "private")
    (demo,) = await ctx.register_skill("single")
    assert demo.name == "demo"
    agent = AgentPlugin(ctx, {"tools": {"enabled_tools": []}})
    await agent.initialize()
    event = SimpleNamespace(sid="test:dm:1")
    ctx.skills_mgr.set_skill_scope("demo", "allow", [event.sid])
    assert "Use demo" in await agent.read_file(event, str(md))
    assert "Permission denied" in await agent.read_file(event, str(sibling))
    assert "Permission denied" in await agent.read_file(
        SimpleNamespace(sid="blocked"), str(md)
    )
    assert "Permission denied" in await agent.write_file(event, str(md), "changed")
    ctx.skills_mgr.set_skill_enabled("demo", False)
    assert "Permission denied" in await agent.read_file(event, str(md))
    ctx.skills_mgr.set_skill_enabled("demo", True)
    assert await ctx.unregister_skill("demo")
    assert "Permission denied" in await agent.read_file(event, str(md))


def test_tools_publish_execute_withdraw_and_preserve_request_snapshot(runtime):
    ctx, manager, _, _ = runtime

    async def tool(value: int):
        return value + 1

    ctx.register_tool("runtime_tool", "Increment", {}, tool)
    snapshot = ctx.tool_mgr.build_tool_set()
    assert asyncio.run(snapshot.get("runtime_tool").execute(value=2)) == 3
    assert "runtime_tool" in manager.get_plugin_tools("runtime")
    with pytest.raises(ValueError, match="already registered"):
        ctx.register_tool("runtime_tool", "Duplicate", {}, tool)
    assert ctx.unregister_tool("runtime_tool") is True
    assert ctx.unregister_tool("runtime_tool") is False
    assert ctx.tool_mgr.tool_set.get("runtime_tool") is None
    assert asyncio.run(snapshot.get("runtime_tool").execute(value=3)) == 4


class StatefulTool(BaseTool):
    name = "stateful"
    description = "Increment"
    parameters = {}

    def get_schema(self):
        return {**super().get_schema(), "description": "Custom schema"}

    async def execute(self):
        self.count = getattr(self, "count", 0) + 1
        return self.count


def test_register_tool_instance_and_class(runtime):
    ctx, manager, _, _ = runtime
    tool = StatefulTool(ctx=ctx)
    ctx.register_tool(tool)
    manager._register_plugin_tools_for("runtime")
    snapshot = ctx.tool_mgr.build_tool_set()
    assert snapshot.get(tool.name) is tool
    assert tool.ctx is ctx
    assert snapshot.to_list()[0]["function"] == tool.get_schema()
    assert manager.get_plugin_tools("runtime")[tool.name]["description"] == "Custom schema"
    assert asyncio.run(tool.execute()) == 1
    assert asyncio.run(ctx.tool_mgr.tool_set.get(tool.name).execute()) == 2
    with pytest.raises(ValueError, match="already registered"):
        ctx.register_tool(StatefulTool)
    assert ctx.unregister_tool(tool.name)
    assert ctx.tool_mgr.is_withdrawn(tool)
    ctx.register_tool(StatefulTool)
    replacement = ctx.tool_mgr.tool_set.get(tool.name)
    assert replacement is not tool and replacement.ctx is None
    assert asyncio.run(replacement.execute()) == 1
    manager.component_bindings.cleanup("runtime")
    assert tool.name not in ctx.tool_mgr.tool_set
    assert not registry._plugin_components["runtime"].tool_instances


def test_agent_reinitialization_replaces_only_enabled_tools(runtime, monkeypatch):
    from core.plugin.builtin_plugins.agent import main as agent_main

    ctx, manager, _, _ = runtime
    monkeypatch.setitem(registry._module_to_plugin, agent_main.__name__, "agent")
    monkeypatch.setitem(registry._plugin_classes, "agent", agent_main.AgentPlugin)
    monkeypatch.setattr(registry, "_plugin_schemas", {})
    config = {"tools": {"enabled_tools": ["exec", "read_file"]}}
    monkeypatch.setattr(manager, "_load_plugin_config_from_file", lambda _: config)

    async def reload_agent():
        await manager.init_plugin("agent")
        snapshot = ctx.tool_mgr.build_tool_set()
        assert {t.name for t in snapshot.tools} == {"exec", "manage_background_exec", "read_file"}
        config["tools"]["enabled_tools"] = ["read_file"]
        await manager.init_plugin("agent")
        assert list(manager.get_plugin_tools("agent")) == ["read_file"]
        assert ctx.tool_mgr.is_withdrawn(snapshot.get("exec"))
        assert ctx.tool_mgr.tool_set.get("read_file") is not snapshot.get("read_file")
        await manager.terminate("agent")
        assert not ctx.tool_mgr.tool_set.tools

    asyncio.run(reload_agent())


def test_register_tool_class_with_no_argument_constructor(runtime):
    class StandaloneTool(StatefulTool):
        def __init__(self):
            super().__init__()
            self.count = 5

    ctx, _, _, _ = runtime
    ctx.register_tool(StandaloneTool)
    assert asyncio.run(ctx.tool_mgr.tool_set.get("stateful").execute()) == 6


def test_register_tool_rejects_invalid_forms(runtime):
    ctx, _, _, _ = runtime
    with pytest.raises(TypeError):
        ctx.register_tool(StatefulTool(), "mixed", {}, lambda: None)
    with pytest.raises(TypeError):
        ctx.register_tool(object)
    with pytest.raises(TypeError):
        ctx.register_tool("incomplete")
    assert not ctx.tool_mgr.tool_set.tools


class StatefulTag(BaseTag):
    name = "stateful_tag"
    description = "Stateful tag"

    async def handle(self, value, **kwargs):
        self.last_call = (value, kwargs)
        return []


@pytest.mark.parametrize("parent", ["msg", None])
def test_tag_instance_keeps_context_state_and_parent(runtime, parent):
    ctx, manager, _, _ = runtime
    custom_ctx = object()
    tag = StatefulTag(ctx=custom_ctx)
    tag.parent = parent
    ctx.register_tag(tag)
    manager._register_plugin_tags_for("runtime")
    assert tag_registry.get(tag.name) is tag
    assert tag_registry.get_root(tag.name) is (tag if parent is None else None)
    assert tag.ctx is custom_ctx
    asyncio.run(tag_registry.get(tag.name).handle("value", key="test"))
    assert tag.last_call == ("value", {"key": "test"})
    with pytest.raises(ValueError, match="already registered"):
        ctx.register_tag(StatefulTag)
    assert ctx.unregister_tag(tag.name)
    assert tag_registry.get(tag.name) is None
    assert not registry._plugin_components["runtime"].tag_instances
    ctx.register_tag(StatefulTag)
    replacement = tag_registry.get(tag.name)
    assert isinstance(replacement, StatefulTag) and replacement.ctx is None
    manager.component_bindings.cleanup("runtime")
    assert tag_registry.get(tag.name) is None
    assert not registry._plugin_components["runtime"].tag_instances


@pytest.mark.parametrize("base, method", [(StatefulTool, "register_tool"), (StatefulTag, "register_tag")])
def test_component_construction_is_explicit(runtime, base, method):
    ctx, _, _, _ = runtime
    register = getattr(ctx, method)

    class RequiresContext(base):
        def __init__(self, *, ctx):
            super().__init__(ctx=ctx)

    with pytest.raises(TypeError, match="ctx"):
        register(RequiresContext)
    with pytest.raises(TypeError):
        register(StatefulTool if base is StatefulTag else StatefulTag)
    invalid = base()
    invalid.name = " "
    with pytest.raises(ValueError, match="nonempty"):
        register(invalid)
    register(RequiresContext(ctx=ctx))


def test_component_instances_reject_mixed_arguments(runtime):
    ctx, _, _, _ = runtime
    with pytest.raises(TypeError):
        ctx.register_tag(StatefulTag, parent=None)
    with pytest.raises(TypeError):
        ctx.register_tag("incomplete")
    hook = EventHandler(EventType.ON_LOADED, Priority.HIGH, None)
    with pytest.raises(TypeError):
        ctx.register_hook(hook)
    with pytest.raises(TypeError):
        ctx.register_hook(hook, Priority.LOW)
    with pytest.raises(TypeError):
        ctx.unregister_hook(hook, EventType.ON_LOADED)
    assert not event_handler_reg.get_handlers(EventType.ON_LOADED)
    assert tag_registry.get(StatefulTag.name) is None


def test_event_handler_instance_registration_and_replacement(runtime):
    ctx, manager, _, _ = runtime
    calls = []
    event = EventType.ON_LOADED

    async def callback():
        calls.append("called")

    hook = EventHandler(event, Priority.HIGH, callback, desc="custom")
    ctx.register_hook(hook)
    manager._register_plugin_hooks_for("runtime")
    manager.plugin_instances["other"] = SimpleNamespace()
    with pytest.raises(ValueError, match="owned by runtime"):
        manager.component_bindings.register(
            "other", "hook", callback, Priority.HIGH, event, hook_instance=hook,
        )
    assert not manager.component_bindings.unregister("other", "hook", hook)
    assert event_handler_reg.get_handlers(event) == [hook]
    assert hook.desc == "custom"
    asyncio.run(hook.exec_handler())
    assert calls == ["called"]
    with pytest.raises(ValueError, match="already registered"):
        ctx.register_hook(callback, Priority.LOW, event)
    assert ctx.unregister_hook(hook)
    ctx.register_hook(callback, Priority.MEDIUM, event)
    assert not ctx.unregister_hook(hook)
    assert ctx.unregister_hook(callback, event)
    ctx.register_hook(hook)
    manager.component_bindings.cleanup("runtime")
    assert not event_handler_reg.get_handlers(event)
    assert not registry._plugin_components["runtime"].hooks


def test_tags_and_hooks_publish_and_withdraw_without_initialize_duplicates(runtime):
    ctx, manager, _, _ = runtime
    calls = []

    async def callback(*args, **kwargs):
        calls.append("called")

    ctx.register_tag("runtime_tag", "Runtime tag", callback)
    assert tag_registry.get("runtime_tag") is not None
    ctx.register_hook(callback, Priority.HIGH, EventType.ON_LOADED)
    manager._register_plugin_hooks_for("runtime")
    handlers = event_handler_reg.get_handlers(EventType.ON_LOADED)
    assert len(handlers) == 1
    asyncio.run(handlers[0].exec_handler())
    assert calls == ["called"]
    assert ctx.unregister_hook(callback, EventType.ON_LOADED)
    assert not event_handler_reg.get_handlers(EventType.ON_LOADED)
    assert not ctx.unregister_hook(callback, EventType.ON_LOADED)
    assert ctx.unregister_tag("runtime_tag")
    assert tag_registry.get("runtime_tag") is None


def test_pages_menus_api_openapi_ws_and_static_update_live(runtime):
    ctx, manager, client, root = runtime

    def page():
        return PluginPage.from_html("dynamic page")

    async def status(value: int = 1):
        return {"value": value}

    async def stream(ws):
        await ws.accept()
        await ws.send_text("dynamic stream")
        await ws.close()

    (root / "assets").mkdir()
    (root / "assets" / "hello.txt").write_text("dynamic asset", encoding="utf-8")
    ctx.register_page("dashboard", page, auth=False, menu=PageMenu(label="Dashboard"))
    assert client.get("/page/plugin/runtime/dashboard").text == "dynamic page"
    assert (
        manager.get_plugin_components()["runtime"].pages[0]["menu"].label == "Dashboard"
    )
    client.app.openapi()
    ctx.register_api("get", "status", status, auth=False, summary="Dynamic API")
    assert client.get("/api/plugin/runtime/status?value=3").json() == {"value": 3}
    assert "/api/plugin/runtime/status" in client.app.openapi()["paths"]
    ctx.register_api("POST", "/status", status, auth=False)
    ctx.register_ws("stream", stream, auth=False)
    with client.websocket_connect("/ws/plugin/runtime/stream") as ws:
        assert ws.receive_text() == "dynamic stream"
    ctx.register_static("assets", "assets")
    assert client.get("/static/plugin/runtime/assets/hello.txt").text == "dynamic asset"

    assert ctx.unregister_api("GET", "/status")
    assert client.get("/api/plugin/runtime/status").status_code == 405
    assert client.post("/api/plugin/runtime/status").json() == {"value": 1}
    assert "get" not in client.app.openapi()["paths"]["/api/plugin/runtime/status"]
    assert ctx.unregister_api("post", "status")
    assert client.get("/api/plugin/runtime/status").status_code == 404
    assert ctx.unregister_page("/dashboard")
    assert client.get("/page/plugin/runtime/dashboard").status_code == 404
    assert not manager.get_plugin_components()["runtime"].pages
    assert ctx.unregister_ws("/stream")
    assert all(
        getattr(route, "path", "") != "/ws/plugin/runtime/stream"
        for route in client.app.routes
    )
    assert ctx.unregister_static("/assets")
    assert client.get("/static/plugin/runtime/assets/hello.txt").status_code == 404


def test_page_objects_auth_widgets_and_callback_name_collision(runtime):
    ctx, manager, client, _ = runtime
    manager.plugin_instances["runtime"].callback = lambda: "wrong callback"

    def callback():
        return PluginPage.from_html("correct callback")

    ctx.register_page("/callable", callback, auth=False)
    ctx.register_page("/secure", PluginPage.from_html("private page"))
    assert client.get("/page/plugin/runtime/callable").text == "correct callback"
    assert client.get("/page/plugin/runtime/secure").status_code == 401
    ctx.register_widget("runtime:counter", "Counter", lambda: 42)
    assert manager.get_all_widgets()[0].content == "42"
    assert ctx.unregister_widget("runtime:counter")
    assert not manager.get_all_widgets()


@pytest.mark.parametrize("kind", ["tool", "tag"])
def test_global_names_cannot_overwrite_another_plugin(runtime, kind):
    ctx, manager, _, _ = runtime

    async def callback():
        pass

    other = registry._ensure_components("other")
    if kind == "tool":
        other.register_tool("owned", "Other", {}, callback)
        with pytest.raises(ValueError, match="owned by other"):
            ctx.register_tool("owned", "Mine", {}, callback)
    else:
        other.register_tag("owned", "Other", callback)
        with pytest.raises(ValueError, match="owned by other"):
            ctx.register_tag("owned", "Mine", callback)
    assert not getattr(ctx, f"unregister_{kind}")("owned")
    assert other.has_component(kind, ("owned",))


def test_cleanup_discards_runtime_components_but_preserves_decorators(runtime):
    ctx, manager, client, _ = runtime

    async def callback():
        pass

    declared = registry._ensure_components("runtime")
    declared.register_widget(
        "runtime:declared", "Declared", "Box", "blue", 0, "small", lambda: 1
    )
    ctx.register_tool("temporary", "Temporary", {}, callback)
    ctx.register_hook(callback, Priority.MEDIUM, EventType.ON_LOADED)
    ctx.register_tag("temporary_tag", "Temporary", callback)
    ctx.register_page("/temporary", PluginPage.from_html("temporary"), auth=False)
    ctx.register_widget("runtime:temporary", "Temporary", lambda: 2)
    manager._cleanup_plugin_registration("runtime")
    assert list(declared.widget_funcs) == ["runtime:declared"]
    assert (
        not declared.tools
        and not declared.hooks
        and not declared.tags
        and not declared.pages
    )
    assert not registry._plugin_components["runtime"].runtime_registrations
    assert ctx.tool_mgr.tool_set.get("temporary") is None
    assert tag_registry.get("temporary_tag") is None
    assert not event_handler_reg.get_handlers(EventType.ON_LOADED)
    assert client.get("/page/plugin/runtime/temporary").status_code == 404
    ctx.register_tool("temporary", "Restored", {}, callback)


def test_invalid_registration_rolls_back_and_existing_api_survives(runtime):
    ctx, manager, client, _ = runtime

    async def callback():
        return {"ok": True}

    ctx.register_api("GET", "/good", callback, auth=False)
    with pytest.raises(TypeError):
        ctx.register_api("GET", "/bad", callback, invalid_fastapi_option=True)
    assert client.get("/api/plugin/runtime/good").json() == {"ok": True}
    assert client.get("/api/plugin/runtime/bad").status_code == 404
    assert not registry._plugin_components["runtime"].has_component(
        "api", ("GET", "/bad")
    )


def test_context_requires_owner_and_registration_requires_active_plugin(runtime):
    ctx, manager, _, _ = runtime
    registry._module_to_plugin.clear()
    with pytest.raises(RuntimeError, match="associated"):
        ctx.register_page("/page", PluginPage.from_html("test"))
    registry._module_to_plugin[__name__] = "runtime"
    manager.plugin_instances.clear()
    with pytest.raises(RuntimeError, match="initialized"):
        ctx.register_page("/page", PluginPage.from_html("test"))


def test_unregister_shared_callback_keeps_remaining_function_metadata():
    comp = PluginComponents()

    async def callback():
        pass

    comp.register_api("GET", "/one", callback)
    comp.register_api("GET", "/two", callback)
    assert comp.unregister_api("get", "/one")
    assert comp.api_route_funcs["callback"] is callback
    assert comp.unregister_api("GET", "/two")
    assert not comp.api_route_funcs


@pytest.mark.parametrize("fail", [False, True])
def test_initialize_and_terminate_remove_runtime_bindings(runtime, monkeypatch, fail):
    from core.plugin import BasePlugin

    ctx, manager, client, _ = runtime
    manager.plugin_instances.clear()
    monkeypatch.setattr(manager, "_load_plugin_config_from_file", lambda plugin_id: {})

    class RuntimePlugin(BasePlugin):
        async def initialize(self):
            assert self.ctx is ctx
            self.ctx.register_tool("initialized_tool", "Initialized", {}, self.tool)
            self.ctx.register_tag(StatefulTag)
            self.ctx.register_hook(self.tool, Priority.MEDIUM, EventType.ON_LOADED)
            self.ctx.register_page(
                "/initialized", PluginPage.from_html("initialized"), auth=False
            )
            if fail:
                raise RuntimeError("Initialization failed")

        async def tool(self):
            return "done"

        async def terminate(self):
            pass

    monkeypatch.setitem(registry._plugin_classes, "runtime", RuntimePlugin)
    asyncio.run(manager.init_plugin("runtime"))
    if fail:
        assert "runtime" not in manager.plugin_instances
        assert not registry._plugin_components["runtime"].runtime_registrations
        assert ctx.tool_mgr.tool_set.get("initialized_tool") is None
        assert tag_registry.get(StatefulTag.name) is None
        assert not event_handler_reg.get_handlers(EventType.ON_LOADED)
        assert client.get("/page/plugin/runtime/initialized").status_code == 404
    else:
        assert (
            asyncio.run(ctx.tool_mgr.tool_set.get("initialized_tool").execute())
            == "done"
        )
        assert len(event_handler_reg.get_handlers(EventType.ON_LOADED)) == 1
        assert client.get("/page/plugin/runtime/initialized").text == "initialized"
        asyncio.run(manager.terminate("runtime"))
        assert not registry._plugin_components["runtime"].runtime_registrations
        assert ctx.tool_mgr.tool_set.get("initialized_tool") is None
        assert not event_handler_reg.get_handlers(EventType.ON_LOADED)
        assert client.get("/page/plugin/runtime/initialized").status_code == 404
        asyncio.run(manager.init_plugin("runtime"))
        assert len(event_handler_reg.get_handlers(EventType.ON_LOADED)) == 1
        asyncio.run(manager.terminate("runtime"))


def test_registration_before_web_app_and_duplicate_route_rejection(runtime):
    ctx, manager, _, _ = runtime
    manager._web_app = None
    ctx.register_page("/late", PluginPage.from_html("late page"), auth=False)
    with pytest.raises(ValueError, match="already registered"):
        ctx.register_page("late", PluginPage.from_html("duplicate"), auth=False)
    app = FastAPI()
    manager.set_web_app(app)
    with TestClient(app) as client:
        assert client.get("/page/plugin/runtime/late").text == "late page"
        assert ctx.unregister_page("late")
        assert client.get("/page/plugin/runtime/late").status_code == 404


def test_api_changes_preserve_page_routes_and_do_not_rerun_page_factories(runtime):
    ctx, _, client, _ = runtime
    calls = []

    def page():
        calls.append("resolved")
        return PluginPage.from_html("stable page")

    async def status():
        return "ok"

    ctx.register_page("/stable", page, auth=False)
    route = next(
        route
        for route in client.app.routes
        if getattr(route, "path", "") == "/page/plugin/runtime/stable"
    )
    ctx.register_api("GET", "/status", status, auth=False)
    assert ctx.unregister_api("GET", "/status")
    assert calls == ["resolved"]
    assert route in client.app.routes
    assert client.get("/page/plugin/runtime/stable").text == "stable page"


def test_page_factory_and_api_accept_partial_callables(runtime):
    from functools import partial

    ctx, _, client, _ = runtime

    def page(text):
        return PluginPage.from_html(text)

    async def status(text):
        return {"text": text}

    ctx.register_page("/partial", partial(page, "partial page"), auth=False)
    ctx.register_api("GET", "/partial", partial(status, "partial api"), auth=False)
    assert client.get("/page/plugin/runtime/partial").text == "partial page"
    assert client.get("/api/plugin/runtime/partial").json() == {"text": "partial api"}
    assert ctx.unregister_page("/partial")
    assert ctx.unregister_api("GET", "/partial")


def test_decorator_hooks_rebind_to_new_instance_after_restart(runtime):
    _, manager, _, _ = runtime

    class Plugin:
        async def loaded(self):
            pass

    first = Plugin()
    manager.plugin_instances["runtime"] = first
    comp = registry._ensure_components("runtime")
    comp.register_hook(Plugin.loaded, Priority.MEDIUM, EventType.ON_LOADED)
    manager._register_plugin_hooks_for("runtime")
    assert comp.hooks[0].handler.__self__ is first
    manager._cleanup_plugin_registration("runtime")
    second = Plugin()
    manager.plugin_instances["runtime"] = second
    manager._register_plugin_hooks_for("runtime")
    assert comp.hooks[0].handler.__self__ is second
    assert event_handler_reg.get_handlers(EventType.ON_LOADED) == comp.hooks


def test_wrapped_decorator_method_calls_bound_wrapper_and_preserves_standalone(runtime):
    from functools import wraps

    from core.plugin import register
    from core.plugin.components import resolve_component_callback

    ctx, manager, _, _ = runtime
    calls = []

    def wrapped(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            calls.append("wrapper")
            return await func(*args, **kwargs)

        return wrapper

    class Plugin:
        @wrapped
        @register.tool("wrapped_tool", "Wrapped", {})
        async def action(self):
            return "bound"

    instance = Plugin()
    manager.plugin_instances["runtime"] = instance
    manager._register_plugin_tools_for("runtime")
    assert asyncio.run(ctx.tool_mgr.tool_set.get("wrapped_tool").execute()) == "bound"
    assert calls == ["wrapper"]

    async def action():
        return "standalone"

    assert resolve_component_callback(instance, action) is action


@pytest.mark.parametrize("kind", ["page", "api", "ws", "static"])
def test_decorator_and_runtime_paths_share_identity(runtime, kind):
    from core.plugin import register

    ctx, manager, _, root = runtime

    async def callback(*args, **kwargs):
        pass

    if kind == "page":
        register.page("status", auth=False)(PluginPage.from_html("declared"))
        register_args = ("/status", PluginPage.from_html("duplicate"))
        unregister_args = ("status",)
    elif kind == "api":
        register.api("get", "status", auth=False)(callback)
        register_args = ("GET", "/status", callback)
        unregister_args = ("get", "status")
        ctx.register_api("POST", "status", callback, auth=False)
    elif kind == "ws":
        register.ws("status", auth=False)(callback)
        register_args = ("/status", callback)
        unregister_args = ("status",)
    else:
        (root / "assets").mkdir()
        register.static("status", "assets")(callback)
        register_args = ("/status", "assets")
        unregister_args = ("status",)

    with pytest.raises(ValueError, match="already registered"):
        getattr(ctx, f"register_{kind}")(*register_args)
    unregister = getattr(ctx, f"unregister_{kind}")
    assert unregister(*unregister_args)
    assert not unregister(*unregister_args)
    if kind == "api":
        assert registry._plugin_components["runtime"].has_component(
            "api", ("POST", "/status")
        )


def test_page_changes_do_not_consume_unchanged_factories_again(runtime):
    ctx, _, client, _ = runtime
    descriptors = iter([PluginPage.from_html("first page")])
    ctx.register_page("/first", lambda: next(descriptors), auth=False)
    ctx.register_page("/second", PluginPage.from_html("second page"), auth=False)
    assert client.get("/page/plugin/runtime/first").text == "first page"
    assert ctx.unregister_page("/second")
    assert client.get("/page/plugin/runtime/first").text == "first page"


def test_resolved_pages_follow_current_instance_and_new_declarations(runtime):
    _, manager, client, _ = runtime

    class Plugin:
        def __init__(self, version):
            self.version = version

        def page(self):
            return PluginPage.from_html(self.version)

    comp = registry._ensure_components("runtime")
    comp.register_page("/version", Plugin.page, auth=False, returns_plugin_page=True)
    manager.plugin_instances["runtime"] = Plugin("first")
    manager._get_web_bindings().refresh_routes("runtime", "page")
    assert client.get("/page/plugin/runtime/version").text == "first"
    manager.plugin_instances["runtime"] = Plugin("second")
    manager._get_web_bindings().refresh_routes("runtime", "page")
    assert client.get("/page/plugin/runtime/version").text == "second"
    manager._cleanup_plugin_registration("runtime")
    assert not manager._get_web_bindings()._resolved_pages


def test_failed_initialization_keeps_other_plugins_live_bindings(runtime, monkeypatch):
    from core.plugin import BasePlugin

    ctx, manager, client, _ = runtime

    async def shared():
        return "other plugin"

    other = registry._ensure_components("other")
    other.register_tool("shared", "Other", {}, shared)
    other.register_tag("shared_tag", "Other", shared)
    manager._register_plugin_tools_for("other")
    manager._register_plugin_tags_for("other")
    tool = ctx.tool_mgr.tool_set.get("shared")
    tag = tag_registry.get("shared_tag")
    failing = registry._ensure_components("runtime")
    failing.register_tool("shared", "Not installed", {}, shared)
    failing.register_tag("shared_tag", "Not installed", shared)
    manager.plugin_instances.pop("runtime")
    monkeypatch.setattr(manager, "_load_plugin_config_from_file", lambda plugin_id: {})

    class FailingPlugin(BasePlugin):
        async def initialize(self):
            self.ctx.register_tool("temporary", "Temporary", {}, shared)
            self.ctx.register_tag("temporary_tag", "Temporary", shared)
            self.ctx.register_page(
                "/temporary", PluginPage.from_html("temporary"), auth=False
            )
            raise RuntimeError("failed after runtime registration")

        async def terminate(self):
            pass

    monkeypatch.setitem(registry._plugin_classes, "runtime", FailingPlugin)
    asyncio.run(manager.init_plugin("runtime"))
    assert ctx.tool_mgr.tool_set.get("shared") is tool
    assert tag_registry.get("shared_tag") is tag
    assert asyncio.run(tool.execute()) == "other plugin"
    assert ctx.tool_mgr.tool_set.get("temporary") is None
    assert tag_registry.get("temporary_tag") is None
    assert client.get("/page/plugin/runtime/temporary").status_code == 404
    assert not registry._plugin_components["runtime"].runtime_registrations


def test_unregister_and_cleanup_do_not_remove_replaced_global_bindings(runtime):
    ctx, manager, _, _ = runtime

    async def callback():
        pass

    ctx.register_tool("replaced", "Owned", {}, callback)
    ctx.register_tag("replaced_tag", "Owned", callback)
    other = registry._ensure_components("other")
    other.register_tool("replaced", "Replacement", {}, callback)
    other.register_tag("replaced_tag", "Replacement", callback)
    manager._register_plugin_tools_for("other")
    manager._register_plugin_tags_for("other")
    replacement = ctx.tool_mgr.tool_set.get("replaced")
    replacement_tag = tag_registry.get("replaced_tag")
    assert ctx.unregister_tool("replaced")
    manager._cleanup_plugin_registration("runtime")
    assert ctx.tool_mgr.tool_set.get("replaced") is replacement
    assert tag_registry.get("replaced_tag") is replacement_tag


def test_context_resolves_plugin_submodules_but_rejects_sibling_paths(
    runtime, monkeypatch
):
    import sys
    from types import ModuleType

    ctx, manager, client, root = runtime
    helper = ModuleType("plugins.example.handlers")
    helper.__file__ = str(root / "helpers" / "handlers.py")
    helper.PluginPage = PluginPage
    exec(
        "def add(ctx):\n    ctx.register_page('/helper', PluginPage.from_html('helper'), auth=False)\n"
        "def remove(ctx):\n    return ctx.unregister_page('/helper')\n",
        helper.__dict__,
    )
    monkeypatch.setitem(sys.modules, helper.__name__, helper)
    helper.add(ctx)
    assert manager.get_plugin_id_for_module(helper.__name__) == "runtime"
    assert client.get("/page/plugin/runtime/helper").text == "helper"
    assert helper.remove(ctx)

    unknown = ModuleType("plugins.example2.handlers")
    unknown.__file__ = str(root.parent / (root.name + "-sibling") / "handlers.py")
    unknown.PluginPage = PluginPage
    exec(
        "def add(ctx):\n    ctx.register_page('/unknown', PluginPage.from_html('unknown'))\n",
        unknown.__dict__,
    )
    monkeypatch.setitem(sys.modules, unknown.__name__, unknown)
    with pytest.raises(RuntimeError, match="associated"):
        unknown.add(ctx)
    assert manager.get_plugin_id_for_module(unknown.__name__) is None


@pytest.mark.parametrize("cleanup", ["unregister", "terminate", "disable"])
def test_root_static_mount_removal_preserves_sibling_plugin(
    runtime, monkeypatch, cleanup
):
    ctx, manager, client, root = runtime
    assets = root / "assets"
    assets.mkdir()
    (assets / "hello.txt").write_text("asset", encoding="utf-8")
    from unittest.mock import AsyncMock

    manager.plugin_instances["runtime"].terminate = AsyncMock()
    registry._plugin_module_paths["runtime2"] = root
    manager.plugin_instances["runtime2"] = SimpleNamespace()
    ctx.register_static("/", "assets")
    manager.component_bindings.register("runtime2", "static", "/", "assets")
    assert client.get("/static/plugin/runtime/hello.txt").text == "asset"
    assert client.get("/static/plugin/runtime2/hello.txt").text == "asset"
    if cleanup == "unregister":
        assert ctx.unregister_static("/")
    elif cleanup == "terminate":
        asyncio.run(manager.terminate("runtime"))
    else:
        monkeypatch.setattr(manager, "_save_plugin_state", lambda: None)
        asyncio.run(manager.set_plugin_enabled("runtime", False))
    assert all(
        getattr(route, "path", "") != "/static/plugin/runtime"
        for route in client.app.routes
    )
    assert client.get("/static/plugin/runtime/hello.txt").status_code == 404
    assert client.get("/static/plugin/runtime2/hello.txt").text == "asset"


def test_removing_last_page_releases_resolved_descriptor(runtime):
    ctx, manager, _, _ = runtime
    ctx.register_page("/only", lambda: PluginPage.from_html("only"), auth=False)
    assert manager._get_web_bindings()._resolved_pages
    assert ctx.unregister_page("/only")
    assert not manager._get_web_bindings()._resolved_pages


@pytest.mark.parametrize("kind", ["tool", "tag", "hook"])
def test_runtime_wrapped_closures_keep_their_behavior(runtime, kind):
    from functools import wraps

    ctx, manager, _, _ = runtime

    class Plugin:
        async def action(self, *args, **kwargs):
            return "class method"

    instance = Plugin()
    manager.plugin_instances["runtime"] = instance
    calls = []

    @wraps(Plugin.action)
    async def closure(*args, **kwargs):
        calls.append("closure")
        return "runtime closure"

    if kind == "tool":
        ctx.register_tool("wrapped_runtime", "Runtime closure", {}, closure)
        assert (
            asyncio.run(ctx.tool_mgr.tool_set.get("wrapped_runtime").execute())
            == "runtime closure"
        )
    elif kind == "tag":
        ctx.register_tag("wrapped_runtime", "Runtime closure", closure)
        assert (
            asyncio.run(tag_registry.get("wrapped_runtime").handle("value"))
            == "runtime closure"
        )
    else:
        ctx.register_hook(closure, Priority.MEDIUM, EventType.ON_LOADED)
        asyncio.run(
            event_handler_reg.get_handlers(EventType.ON_LOADED)[0].exec_handler()
        )
        assert ctx.unregister_hook(closure, EventType.ON_LOADED)
    assert calls == ["closure"]


@pytest.mark.parametrize("cleanup", [False, True])
@pytest.mark.parametrize("parent", [None, "msg"])
def test_tag_removal_preserves_other_namespace(runtime, cleanup, parent):
    ctx, manager, _, _ = runtime

    async def callback(*args, **kwargs):
        return "ok"

    ctx.register_tag("shared_name", "Owned", callback, parent=parent)
    owned = tag_registry.get("shared_name")
    other = registry._ensure_components("other")
    other.register_tag(
        "shared_name",
        "Other namespace",
        callback,
        parent="msg" if parent is None else None,
    )
    manager._register_plugin_tags_for("other")
    replacement = other._tag_bindings["shared_name"]
    assert owned in tag_registry.get_all() + tag_registry.get_all_root()
    if cleanup:
        manager._cleanup_plugin_registration("runtime")
    else:
        assert ctx.unregister_tag("shared_name")
    assert owned not in tag_registry.get_all() + tag_registry.get_all_root()
    assert tag_registry.get("shared_name") is replacement
    assert not registry._plugin_components["runtime"]._tag_bindings


@pytest.mark.parametrize("event_type", [EventType.ON_LOADED, EventType.ON_LLM_REQUEST])
@pytest.mark.parametrize("change", ["remove_self", "remove_next", "add"])
def test_hook_changes_apply_to_next_dispatch(runtime, event_type, change):
    ctx, _, _, _ = runtime
    calls = []
    changed = False

    async def added():
        calls.append("added")

    async def first():
        nonlocal changed
        calls.append("first")
        if changed:
            return
        changed = True
        if change == "remove_self":
            assert ctx.unregister_hook(first, event_type)
        elif change == "remove_next":
            assert ctx.unregister_hook(second, event_type)
        else:
            ctx.register_hook(added, Priority.SYS_HIGH, event_type)

    async def second():
        calls.append("second")

    async def third():
        calls.append("third")

    ctx.register_hook(first, Priority.HIGH, event_type)
    ctx.register_hook(second, Priority.MEDIUM, event_type)
    ctx.register_hook(third, Priority.LOW, event_type)

    async def dispatch():
        for hook in event_handler_reg.get_handlers(event_type):
            await hook.exec_handler()

    asyncio.run(dispatch())
    assert calls == ["first", "second", "third"]
    calls.clear()
    asyncio.run(dispatch())
    assert (
        calls
        == {
            "remove_self": ["second", "third"],
            "remove_next": ["first", "third"],
            "add": ["added", "first", "second", "third"],
        }[change]
    )


@pytest.mark.parametrize("kind", ["tool", "tag", "hook"])
def test_inherited_declarations_call_subclass_override(runtime, kind):
    from core.plugin import register

    ctx, manager, _, _ = runtime
    calls = []

    class Mixin:
        async def action(self, *args, **kwargs):
            raise AssertionError("The subclass override should run")

    if kind == "tool":
        register.tool("inherited", "Inherited", {})(Mixin.action)
    elif kind == "tag":
        register.tag("inherited", "Inherited")(Mixin.action)
    else:
        registry._ensure_components("runtime").register_hook(
            Mixin.action, Priority.MEDIUM, EventType.ON_LOADED
        )

    class Plugin(Mixin):
        async def action(self, *args, **kwargs):
            calls.append(self)
            return "subclass"

    instance = Plugin()
    manager.plugin_instances["runtime"] = instance
    manager.component_bindings.register_declared("runtime", kind)
    if kind == "tool":
        assert (
            asyncio.run(ctx.tool_mgr.tool_set.get("inherited").execute()) == "subclass"
        )
    elif kind == "tag":
        assert asyncio.run(tag_registry.get("inherited").handle("value")) == "subclass"
    else:
        asyncio.run(
            event_handler_reg.get_handlers(EventType.ON_LOADED)[0].exec_handler()
        )
    assert calls == [instance]


@pytest.mark.parametrize("replace", [False, True])
def test_page_factory_can_unregister_itself_without_stale_routes(runtime, replace):
    ctx, manager, client, _ = runtime
    calls = []

    def stable():
        calls.append("stable")
        return PluginPage.from_html("stable")

    ctx.register_page("/stable", stable, auth=False)

    def ephemeral():
        calls.append("ephemeral")
        assert ctx.unregister_page("/ephemeral")
        if replace:
            ctx.register_page(
                "/ephemeral", PluginPage.from_html("replacement"), auth=False
            )
        return PluginPage.from_html("stale")

    ctx.register_page("/ephemeral", ephemeral, auth=False)
    assert client.get("/page/plugin/runtime/stable").text == "stable"
    response = client.get("/page/plugin/runtime/ephemeral")
    assert sum(
        getattr(route, "path", "") == "/page/plugin/runtime/ephemeral"
        for route in client.app.routes
    ) == int(replace)
    if replace:
        assert response.text == "replacement"
        assert ctx.unregister_page("/ephemeral")
    else:
        assert response.status_code == 404
        assert not ctx.unregister_page("/ephemeral")
    assert calls == ["stable", "ephemeral"]
    assert (
        sum(
            getattr(route, "path", "") == "/page/plugin/runtime/stable"
            for route in client.app.routes
        )
        == 1
    )
    comp = registry._plugin_components["runtime"]
    cache = manager._get_web_bindings()._resolved_pages["runtime"][1]
    assert all(
        any(declared is page for page in comp.pages) for declared, _ in cache.values()
    )


def test_page_factory_can_remove_another_page(runtime):
    ctx, manager, client, _ = runtime
    ctx.register_page("/removed", PluginPage.from_html("removed"), auth=False)
    calls = []

    def page():
        calls.append("resolved")
        assert ctx.unregister_page("/removed")
        return PluginPage.from_html("remaining")

    ctx.register_page("/remaining", page, auth=False)
    assert client.get("/page/plugin/runtime/removed").status_code == 404
    assert client.get("/page/plugin/runtime/remaining").text == "remaining"
    assert calls == ["resolved"]
    assert (
        len(
            [
                route
                for route in client.app.routes
                if getattr(route, "path", "") == "/page/plugin/runtime/remaining"
            ]
        )
        == 1
    )
    assert manager._get_web_bindings()._resolved_pages


def test_only_page_factory_can_unregister_itself_and_register_again(runtime):
    ctx, manager, client, _ = runtime

    def ephemeral():
        assert ctx.unregister_page("/only")
        return PluginPage.from_html("stale")

    ctx.register_page("/only", ephemeral, auth=False)
    assert client.get("/page/plugin/runtime/only").status_code == 404
    assert not ctx.unregister_page("/only")
    assert not manager._get_web_bindings()._resolved_pages
    ctx.register_page("/only", PluginPage.from_html("restored"), auth=False)
    assert client.get("/page/plugin/runtime/only").text == "restored"


@pytest.mark.parametrize("operation", ["register", "unregister"])
def test_declared_hook_identity_before_publication(runtime, operation):
    ctx, manager, _, _ = runtime

    class Plugin:
        async def handler(self):
            pass

    instance = Plugin()
    manager.plugin_instances["runtime"] = instance
    comp = registry._ensure_components("runtime")
    comp.register_hook(Plugin.handler, Priority.MEDIUM, EventType.ON_LOADED)
    if operation == "register":
        with pytest.raises(ValueError, match="already registered"):
            ctx.register_hook(instance.handler, Priority.HIGH, EventType.ON_LOADED)
        assert comp.hooks[0].handler is Plugin.handler
        manager.component_bindings.register_declared("runtime", "hook")
        assert len(event_handler_reg.get_handlers(EventType.ON_LOADED)) == 1
    else:
        assert ctx.unregister_hook(instance.handler, EventType.ON_LOADED)
        manager.component_bindings.register_declared("runtime", "hook")
        assert not event_handler_reg.get_handlers(EventType.ON_LOADED)


@pytest.mark.parametrize("failure", ["raise", "invalid", "async"])
def test_failed_runtime_page_does_not_reserve_route(runtime, failure):
    ctx, manager, client, _ = runtime
    calls = []

    def stable():
        calls.append("stable")
        return PluginPage.from_html("stable")

    ctx.register_page("/stable", stable, auth=False)

    async def asynchronous():
        return PluginPage.from_html("async")

    def broken():
        if failure == "raise":
            raise ValueError("factory failed")
        if failure == "async":
            return asynchronous()
        return None

    with pytest.raises((ValueError, TypeError)):
        ctx.register_page("/retry", broken, auth=False)
    comp = registry._plugin_components["runtime"]
    assert not comp.has_component("page", ("/retry",))
    assert ("page", ("/retry",)) not in comp.runtime_registrations
    assert client.get("/page/plugin/runtime/stable").text == "stable"
    ctx.register_page("/retry", PluginPage.from_html("fixed"), auth=False)
    assert client.get("/page/plugin/runtime/retry").text == "fixed"
    assert calls == ["stable"]


@pytest.mark.parametrize("failure", ["missing", "mount"])
def test_failed_runtime_static_can_be_retried(runtime, monkeypatch, failure):
    ctx, manager, client, root = runtime
    (root / "stable").mkdir()
    (root / "stable" / "index.txt").write_text("stable")
    ctx.register_static("/stable", "stable")
    if failure == "mount":
        (root / "generated").mkdir()
        original_mount = client.app.mount

        def fail_mount(path, *args, **kwargs):
            if path.endswith("/assets"):
                raise ValueError("mount failed")
            return original_mount(path, *args, **kwargs)

        monkeypatch.setattr(client.app, "mount", fail_mount)
    with pytest.raises(ValueError):
        ctx.register_static("/assets", "generated")
    comp = registry._plugin_components["runtime"]
    assert not comp.has_component("static", ("/assets",))
    assert ("static", ("/assets",)) not in comp.runtime_registrations
    assert client.get("/static/plugin/runtime/stable/index.txt").text == "stable"
    if failure == "mount":
        monkeypatch.setattr(client.app, "mount", original_mount)
    else:
        (root / "generated").mkdir()
    (root / "generated" / "index.txt").write_text("fixed")
    ctx.register_static("/assets", "generated")
    assert client.get("/static/plugin/runtime/assets/index.txt").text == "fixed"


def test_page_factory_repeated_replacement_is_rejected(runtime):
    ctx, manager, client, _ = runtime
    ctx.register_page("/stable", PluginPage.from_html("stable"), auth=False)
    calls = []

    def repeating():
        calls.append("called")
        if len(calls) > 10:
            raise AssertionError("unbounded page factory resolution")
        ctx.unregister_page("/loop")
        ctx.register_page("/loop", repeating, auth=False)
        return PluginPage.from_html("replaced")

    with pytest.raises(RuntimeError, match="page factory"):
        ctx.register_page("/loop", repeating, auth=False)
    assert len(calls) == 8
    assert not registry._plugin_components["runtime"].has_component("page", ("/loop",))
    assert client.get("/page/plugin/runtime/stable").text == "stable"
    ctx.register_page("/loop", PluginPage.from_html("fixed"), auth=False)
    assert client.get("/page/plugin/runtime/loop").text == "fixed"


def test_finite_repeated_page_factory_can_settle(runtime):
    ctx, _, client, _ = runtime
    calls = []

    def factory():
        calls.append("called")
        if len(calls) < 3:
            ctx.unregister_page("/finite")
            ctx.register_page("/finite", factory, auth=False)
        return PluginPage.from_html(f"pass {len(calls)}")

    ctx.register_page("/finite", factory, auth=False)
    assert calls == ["called"] * 3
    assert client.get("/page/plugin/runtime/finite").text == "pass 3"


def test_page_factory_chain_has_total_resolution_limit(runtime):
    ctx, manager, client, _ = runtime
    calls = []
    ctx.register_page("/stable", PluginPage.from_html("stable"), auth=False)

    def factory():
        def next_factory():
            calls.append("called")
            if len(calls) > 256:
                raise AssertionError("unbounded page factory resolution")
            ctx.unregister_page("/chain")
            ctx.register_page("/chain", factory(), auth=False)
            return PluginPage.from_html("replaced")
        return next_factory

    with pytest.raises(RuntimeError, match="page factory"):
        ctx.register_page("/chain", factory(), auth=False)
    assert len(calls) == 128
    assert not registry._plugin_components["runtime"].has_component("page", ("/chain",))
    assert client.get("/page/plugin/runtime/stable").text == "stable"


def test_failed_nested_page_does_not_leave_declarations(runtime):
    ctx, manager, client, _ = runtime
    ctx.register_page("/stable", PluginPage.from_html("stable"), auth=False)

    def broken():
        raise ValueError("nested failure")

    def outer():
        ctx.register_page("/nested", broken, auth=False)
        return PluginPage.from_html("outer")

    with pytest.raises(ValueError, match="nested failure"):
        ctx.register_page("/outer", outer, auth=False)
    comp = registry._plugin_components["runtime"]
    assert not comp.has_component("page", ("/nested",))
    assert not comp.has_component("page", ("/outer",))
    assert client.get("/page/plugin/runtime/stable").text == "stable"
    ctx.register_page("/nested", PluginPage.from_html("fixed"), auth=False)
    assert client.get("/page/plugin/runtime/nested").text == "fixed"
