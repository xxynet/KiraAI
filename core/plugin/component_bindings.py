"""Publish and withdraw plugin component declarations in live registries."""

import inspect
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from core.logging_manager import get_logger
from core.tag import BaseTag, tag_registry

from . import registry
from .components import (
    PluginComponents,
    normalize_component_path,
    resolve_component_callback,
)
from .handlers import EventHandler, event_handler_reg
from .pages import PluginPage

if TYPE_CHECKING:
    from .manager import PluginManager

logger = get_logger("plugin_manager", "cyan")


def _build_tag_inst(
    tag_name: str, tag_description: str, func: Callable, tag_parent: str | None = "msg"
):
    class TagInst(BaseTag):
        name = tag_name
        description = tag_description
        parent = tag_parent

        async def handle(self, value: str, **kwargs) -> Any:
            return await func(value, **kwargs)

    return TagInst()


class PluginComponentBindings:
    """Apply component metadata to tools, tags, hooks and WebUI bindings."""

    def __init__(self, manager: "PluginManager") -> None:
        self.manager = manager

    def _find_hook(
        self, plugin_id: str, comp: PluginComponents, identity: tuple
    ) -> EventHandler | None:
        instance = self.manager.plugin_instances.get(plugin_id)
        return next(
            (
                hook
                for hook in comp.hooks
                if hook.event_type == identity[1]
                and resolve_component_callback(instance, hook.handler) == identity[0]
            ),
            None,
        )

    def _refresh_routes(self, plugin_id: str, kind: str) -> None:
        if self.manager._web_app is not None:
            self.manager._get_web_bindings().refresh_routes(plugin_id, kind)

    def publish(self, plugin_id: str, kind: str, identity: tuple) -> None:
        comp = registry._plugin_components[plugin_id]
        instance = self.manager.plugin_instances.get(plugin_id)
        name = identity[0]
        if kind == "tool":
            meta = comp.tools[name]
            tools = self.manager.ctx.tool_mgr
            if name in comp.tool_instances:
                tools.tool_set.add(comp.tool_instances[name])
            else:
                tools.register_tool(
                    name=name,
                    description=meta.get("description", ""),
                    parameters=meta.get("parameters") or {},
                    func=resolve_component_callback(instance, comp.tool_funcs[name]),
                )
            comp._tool_bindings[name] = tools.tool_set.get(name)
        elif kind == "tag":
            tag = comp.tag_instances.get(name)
            if tag is None:
                meta = next(item for item in comp.tags if item["name"] == name)
                func = resolve_component_callback(instance, comp.tag_funcs[name])
                tag = _build_tag_inst(
                    name, meta["description"], func, meta.get("parent", "msg")
                )
            tag_registry.register(tag)
            comp._tag_bindings[name] = tag
        elif kind == "hook":
            for hook in comp.hooks:
                if (hook.handler, hook.event_type) == identity:
                    hook.handler = resolve_component_callback(instance, hook.handler)
                    if hook not in event_handler_reg.get_handlers(hook.event_type):
                        event_handler_reg.register(hook)
        elif kind in {"page", "api", "ws", "static"}:
            self._refresh_routes(plugin_id, kind)

    def withdraw(self, comp: PluginComponents, kind: str, identity: tuple) -> None:
        name = identity[0]
        if kind == "tool":
            binding = comp._tool_bindings.get(name)
            tools = getattr(self.manager.ctx, "tool_mgr", None)
            if (
                binding is not None
                and tools is not None
                and tools.tool_set.get(name) is binding
            ):
                tools.unregister_tool(name)
            comp._tool_bindings.pop(name, None)
        elif kind == "tag":
            binding = comp._tag_bindings.get(name)
            if binding is not None:
                tag_registry.unregister_instance(binding)
            comp._tag_bindings.pop(name, None)
        elif kind == "hook":
            for hook in comp.hooks:
                if (hook.handler, hook.event_type) == identity:
                    event_handler_reg.del_handler(hook)

    def register_declared(self, plugin_id: str, kind: str) -> None:
        comp = registry._plugin_components.get(plugin_id)
        if comp is None:
            return
        if kind == "tool":
            identities = [
                (name,)
                for name in comp.tools
                if comp.tool_funcs.get(name)
                and ("tool", (name,)) not in comp.runtime_registrations
            ]
        elif kind == "tag":
            identities = [
                (tag["name"],)
                for tag in comp.tags
                if comp.tag_funcs.get(tag["name"])
                and ("tag", (tag["name"],)) not in comp.runtime_registrations
            ]
        else:
            identities = [(hook.handler, hook.event_type) for hook in comp.hooks]
        for identity in identities:
            self.publish(plugin_id, kind, identity)
        if identities:
            if kind == "hook":
                logger.info(f"Registered {len(identities)} hooks from {plugin_id}")
            else:
                logger.info(
                    f"Registered {len(identities)} {kind}(s) from {plugin_id}: "
                    f"{[identity[0] for identity in identities]}"
                )

    def register(self, plugin_id: str, kind: str, *args, **kwargs) -> None:
        manager = self.manager
        if plugin_id not in manager.plugin_instances or not manager.is_plugin_enabled(
            plugin_id
        ):
            raise RuntimeError("Plugin must be initialized and enabled")
        comp = registry._ensure_components(plugin_id)
        register = getattr(comp, f"register_{kind}")
        bound = inspect.signature(register).bind(*args, **kwargs)
        bound.apply_defaults()
        values = bound.arguments
        if kind == "api":
            values["method"] = values["method"].upper()
        if kind in {"page", "api", "ws", "static"}:
            key = "route" if kind == "page" else "path"
            values[key] = normalize_component_path(values[key])
        if kind == "page":
            if isinstance(values["func"], PluginPage):
                values["page_obj"] = values["func"]
                values["func"] = None
            else:
                values["returns_plugin_page"] = True
        callback = values.get("func", values.get("handler"))
        if callback is not None and not callable(callback):
            raise TypeError("Component handler must be callable")
        if callback is not None:
            values["func" if "func" in values else "handler"] = (
                resolve_component_callback(
                    manager.plugin_instances[plugin_id], callback
                )
            )
        identity = comp.component_identity(kind, values)
        exists = (
            self._find_hook(plugin_id, comp, identity) is not None
            if kind == "hook"
            else comp.has_component(kind, identity)
        )
        if exists:
            raise ValueError(f"Component {kind} {identity} is already registered")
        if kind == "hook" and values["hook_instance"] is not None:
            for owner, other in registry._plugin_components.items():
                if values["hook_instance"] in other.hooks:
                    raise ValueError(f"EventHandler is owned by {owner}")
        if kind in {"tool", "tag"}:
            for owner, other in registry._plugin_components.items():
                if owner != plugin_id and other.has_component(kind, identity):
                    raise ValueError(
                        f"Component {kind} {identity[0]} is owned by {owner}"
                    )
            existing = (
                manager.ctx.tool_mgr.tool_set.get(identity[0])
                if kind == "tool"
                else tag_registry.get(identity[0])
            )
            if existing is not None:
                raise ValueError(f"Component {kind} {identity[0]} already exists")
        if kind == "static":
            root = manager.get_plugin_module_path(plugin_id)
            if root is None or not (root / values["directory"]).is_dir():
                raise ValueError(
                    f"Static directory is unavailable: {values['directory']}"
                )
        # Validate metadata before changing the plugin's declarations.
        candidate = PluginComponents()
        getattr(candidate, f"register_{kind}")(*bound.args, **bound.kwargs)
        register(*bound.args, **bound.kwargs)
        comp.runtime_registrations.append((kind, identity))
        try:
            self.publish(plugin_id, kind, identity)
        except Exception:
            self.unregister(plugin_id, kind, *identity)
            raise

    def unregister(self, plugin_id: str, kind: str, *identity) -> bool:
        comp = registry._plugin_components.get(plugin_id)
        if kind == "hook" and isinstance(identity[0], EventHandler):
            hook = identity[0]
            if comp is None or hook not in comp.hooks:
                return False
            identity = (hook.handler, hook.event_type)
        if kind == "api":
            identity = (identity[0].upper(), normalize_component_path(identity[1]))
        elif kind in {"page", "ws", "static"}:
            identity = (normalize_component_path(identity[0]),)
        elif kind == "hook" and plugin_id in self.manager.plugin_instances:
            identity = (
                resolve_component_callback(
                    self.manager.plugin_instances[plugin_id], identity[0]
                ),
                identity[1],
            )
        if kind == "hook" and comp is not None:
            hook = self._find_hook(plugin_id, comp, identity)
            if hook is not None:
                identity = (hook.handler, hook.event_type)
        if comp is None or not comp.has_component(kind, identity):
            return False
        self.withdraw(comp, kind, identity)
        removed = getattr(comp, f"unregister_{kind}")(*identity)
        if (kind, identity) in comp.runtime_registrations:
            comp.runtime_registrations.remove((kind, identity))
        if kind in {"page", "api", "ws", "static"}:
            self._refresh_routes(plugin_id, kind)
        return removed

    def cleanup(self, plugin_id: str) -> None:
        comp = registry._plugin_components.get(plugin_id)
        if comp is None:
            return
        for name in list(comp._tool_bindings):
            try:
                self.withdraw(comp, "tool", (name,))
            except Exception as exc:
                logger.error(
                    f"Failed to unregister tool {name} for plugin {plugin_id}: {exc}"
                )
        for name in list(comp._tag_bindings):
            self.withdraw(comp, "tag", (name,))
        for hook in comp.hooks:
            self.withdraw(comp, "hook", (hook.handler, hook.event_type))
        self.manager._remove_plugin_routes(plugin_id)
        for kind, identity in list(comp.runtime_registrations):
            getattr(comp, f"unregister_{kind}")(*identity)
            comp.runtime_registrations.remove((kind, identity))
