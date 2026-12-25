"""Component declarations collected for each plugin."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from inspect import unwrap
from itertools import count
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from core.agent.skills_mgr import SkillInfo
    from core.agent.subagent_presets import PluginSubAgentRegistration
    from core.tag import BaseTag
    from core.utils.tool_utils import BaseTool

from .handlers import EventHandler, EventType, Priority
from .pages import PageMenu, PluginPage
from .webui_theme import validate_theme_tokens

_webui_theme_orders = count(1)


def resolve_component_callback(instance, func: Callable) -> Callable:
    """Bind declared class methods without replacing runtime closures."""
    name = getattr(func, "__name__", "")
    declared = getattr(func, "__func__", func)
    if instance is not None:
        for cls in type(instance).__mro__:
            member = vars(cls).get(name)
            member_func = getattr(member, "__func__", member)
            if (
                member_func is not None
                and unwrap(member_func, stop=lambda current: current is declared)
                is declared
            ):
                return getattr(instance, name)
    return func


def normalize_component_path(path: str) -> str:
    """Use the same relative URL identity for declarations and runtime APIs."""
    return "/" + path.lstrip("/")


@dataclass
class PluginComponents:
    """Typed container for all components registered by a single plugin."""

    runtime_registrations: list[tuple[str, tuple]] = field(
        default_factory=list, repr=False, compare=False
    )
    tools: dict[str, dict] = field(default_factory=dict)
    tool_funcs: dict[str, Callable] = field(default_factory=dict)
    tool_instances: dict[str, BaseTool] = field(default_factory=dict)
    _tool_bindings: dict[str, object] = field(
        default_factory=dict, repr=False, compare=False
    )
    _tag_bindings: dict[str, object] = field(
        default_factory=dict, repr=False, compare=False
    )
    tags: list[dict] = field(default_factory=list)
    tag_funcs: dict[str, Callable] = field(default_factory=dict)
    tag_instances: dict[str, BaseTag] = field(default_factory=dict)
    hooks: list[EventHandler] = field(default_factory=list)
    pages: list[dict] = field(default_factory=list)
    page_funcs: dict[str, Callable] = field(default_factory=dict)
    api_routes: list[dict] = field(default_factory=list)
    api_route_funcs: dict[str, Callable] = field(default_factory=dict)
    ws_routes: list[dict] = field(default_factory=list)
    ws_route_funcs: dict[str, Callable] = field(default_factory=dict)
    static_dirs: list[dict] = field(default_factory=list)
    widgets: list[dict] = field(default_factory=list)
    widget_funcs: dict[str, Callable] = field(default_factory=dict)

    providers: dict[str, dict] = field(default_factory=dict)
    adapters: dict[str, dict] = field(default_factory=dict)
    adapter_capabilities: set[tuple[str, type]] = field(default_factory=set)
    subagents: dict[str, PluginSubAgentRegistration] = field(default_factory=dict)
    skills: list[SkillInfo] = field(default_factory=list)
    webui_theme: dict[str, dict[str, str]] = field(default_factory=dict)
    webui_theme_order: int = 0

    @staticmethod
    def component_identity(kind: str, arguments: dict) -> tuple:
        keys = {
            "tool": ("name",),
            "tag": ("name",),
            "hook": ("handler", "event_type"),
            "page": ("route",),
            "api": ("method", "path"),
            "ws": ("path",),
            "static": ("path",),
            "widget": ("widget_id",),
        }
        return tuple(arguments[key] for key in keys[kind])

    def has_component(self, kind: str, identity: tuple) -> bool:
        if kind == "tool":
            return identity[0] in self.tools
        if kind == "hook":
            return any(
                hook.handler == identity[0] and hook.event_type == identity[1]
                for hook in self.hooks
            )
        attr, keys = {
            "tag": ("tags", ("name",)),
            "page": ("pages", ("route",)),
            "api": ("api_routes", ("method", "path")),
            "ws": ("ws_routes", ("path",)),
            "static": ("static_dirs", ("path",)),
            "widget": ("widgets", ("widget_id",)),
        }[kind]
        return any(
            tuple(entry[key] for key in keys) == identity
            for entry in getattr(self, attr)
        )

    def has_any(self) -> bool:
        return bool(
            self.tools
            or self.tags
            or self.hooks
            or self.pages
            or self.api_routes
            or self.ws_routes
            or self.static_dirs
            or self.widgets
            or self.providers
            or self.adapters
            or self.adapter_capabilities
            or self.subagents
            or self.skills
            or self.webui_theme
        )

    def set_webui_theme(
        self,
        tokens: dict[str, str] | None = None,
        *,
        light: dict[str, str] | None = None,
        dark: dict[str, str] | None = None,
    ) -> None:
        theme = {
            "tokens": validate_theme_tokens(tokens),
            "light": validate_theme_tokens(light),
            "dark": validate_theme_tokens(dark),
        }
        self.webui_theme = theme if any(theme.values()) else {}
        self.webui_theme_order = next(_webui_theme_orders)

    def clear_webui_theme(self) -> None:
        self.webui_theme.clear()
        self.webui_theme_order = 0

    def register_subagent(
        self, identity: str, registration: PluginSubAgentRegistration
    ) -> None:
        self.subagents[identity] = registration

    def unregister_subagent(self, identity: str) -> PluginSubAgentRegistration | None:
        return self.subagents.pop(identity, None)

    def register_skill(self, skill: SkillInfo) -> None:
        self.skills.append(skill)

    def unregister_skill(self, name: str) -> SkillInfo | None:
        for index, skill in enumerate(self.skills):
            if skill.name == name:
                return self.skills.pop(index)
        return None

    def register_tool(
        self,
        name: str,
        description: str,
        params: dict,
        func: Callable,
        *,
        tool_instance: BaseTool | None = None,
    ) -> None:
        self.tools[name] = {
            "name": name,
            "description": description,
            "parameters": params,
            "func": func,
        }
        self.tool_funcs[name] = func
        if tool_instance is not None:
            self.tool_instances[name] = tool_instance

    def register_tag(
        self,
        name: str,
        description: str,
        func: Callable,
        parent: str | None = "msg",
        *,
        tag_instance: BaseTag | None = None,
    ) -> None:
        self.tags.append({"name": name, "description": description, "parent": parent})
        self.tag_funcs[name] = func
        if tag_instance is not None:
            self.tag_instances[name] = tag_instance

    def register_hook(
        self,
        handler: Callable,
        priority: Priority | int,
        event_type: EventType,
        *,
        hook_instance: EventHandler | None = None,
    ) -> None:
        if hook_instance is not None:
            hook_instance.handler = handler
            self.hooks.append(hook_instance)
            return
        eh = EventHandler(
            event_type=event_type,
            priority=priority,
            handler=handler,
            desc=handler.__doc__,
        )
        self.hooks.append(eh)

    def register_page(
        self,
        route: str,
        func: Callable,
        auth: bool = True,
        menu: dict | PageMenu | None = None,
        page_obj: PluginPage | None = None,
        returns_plugin_page: bool = False,
    ) -> None:
        if isinstance(menu, dict):
            menu = PageMenu(**menu)
        self.pages.append(
            {
                "route": normalize_component_path(route),
                "func": func,
                "auth": auth,
                "menu": menu,
                "page": page_obj,
                "returns_plugin_page": returns_plugin_page,
            }
        )
        if func is not None:
            self.page_funcs[getattr(func, "__name__", type(func).__name__)] = func

    def register_static(self, path: str, directory: str, html: bool = False) -> None:
        self.static_dirs.append(
            {
                "path": normalize_component_path(path),
                "directory": directory,
                "html": html,
            }
        )

    def register_api(
        self, method: str, path: str, func: Callable, auth: bool = True, **kwargs
    ) -> None:
        self.api_routes.append(
            {
                "method": method.upper(),
                "path": normalize_component_path(path),
                "func": func,
                "auth": auth,
                "kwargs": kwargs,
            }
        )
        self.api_route_funcs[getattr(func, "__name__", type(func).__name__)] = func

    def register_ws(self, path: str, func: Callable, auth: bool = True) -> None:
        self.ws_routes.append(
            {
                "path": normalize_component_path(path),
                "func": func,
                "auth": auth,
            }
        )
        self.ws_route_funcs[getattr(func, "__name__", type(func).__name__)] = func

    def register_widget(
        self,
        widget_id: str,
        label: str | dict[str, str],
        icon: str,
        color: Literal["blue", "green", "purple", "yellow", "red", "gray"],
        order: int,
        size: Literal["small", "wide"],
        func: Callable,
    ) -> None:
        self.widgets.append(
            {
                "widget_id": widget_id,
                "label": label,
                "icon": icon,
                "color": color,
                "order": order,
                "size": size,
            }
        )
        self.widget_funcs[widget_id] = func

    def register_provider(self, provider_format: str, metadata: dict) -> None:
        self.providers[provider_format] = metadata

    def unregister_provider(self, provider_format: str) -> dict | None:
        return self.providers.pop(provider_format, None)

    def register_adapter(self, platform: str, metadata: dict) -> None:
        self.adapters[platform] = metadata

    def unregister_adapter(self, platform: str) -> dict | None:
        return self.adapters.pop(platform, None)

    def unregister_tool(self, name: str) -> bool:
        if name not in self.tools:
            return False
        del self.tools[name]
        self.tool_funcs.pop(name, None)
        self.tool_instances.pop(name, None)
        return True

    def unregister_tag(self, name: str) -> bool:
        removed = self._remove_entries(self.tags, name=name)
        if removed:
            self.tag_funcs.pop(name, None)
            self.tag_instances.pop(name, None)
        return removed

    def unregister_hook(self, handler: Callable, event_type: EventType) -> bool:
        matches = [
            hook
            for hook in self.hooks
            if hook.handler == handler and hook.event_type == event_type
        ]
        for hook in matches:
            self.hooks.remove(hook)
        return bool(matches)

    @staticmethod
    def _remove_entries(entries: list[dict], **identity) -> bool:
        retained = [
            entry
            for entry in entries
            if not all(entry.get(key) == value for key, value in identity.items())
        ]
        removed = len(retained) != len(entries)
        entries[:] = retained
        return removed

    def _unregister_route(
        self, entries: list[dict], funcs: dict[str, Callable], **identity
    ) -> bool:
        removed = self._remove_entries(entries, **identity)
        if removed:
            funcs.clear()
            funcs.update(
                {
                    getattr(
                        entry["func"], "__name__", type(entry["func"]).__name__
                    ): entry["func"]
                    for entry in entries
                    if entry.get("func") is not None
                }
            )
        return removed

    def unregister_page(self, route: str) -> bool:
        return self._unregister_route(
            self.pages, self.page_funcs, route=normalize_component_path(route)
        )

    def unregister_api(self, method: str, path: str) -> bool:
        return self._unregister_route(
            self.api_routes,
            self.api_route_funcs,
            method=method.upper(),
            path=normalize_component_path(path),
        )

    def unregister_ws(self, path: str) -> bool:
        return self._unregister_route(
            self.ws_routes, self.ws_route_funcs, path=normalize_component_path(path)
        )

    def unregister_static(self, path: str) -> bool:
        return self._remove_entries(
            self.static_dirs, path=normalize_component_path(path)
        )

    def unregister_widget(self, widget_id: str) -> bool:
        removed = self._remove_entries(self.widgets, widget_id=widget_id)
        if removed:
            self.widget_funcs.pop(widget_id, None)
        return removed
