from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import TYPE_CHECKING, TypeVar, overload

from core.adapter import BaseAdapter, BaseCapability
from core.agent.skills_mgr import SkillInfo
from core.tag import BaseTag
from core.utils.tool_utils import BaseTool

from ..handlers import EventHandler, EventType, Priority
from ..pages import PageMenu, PluginPage
from ..subagent import SubAgentPreset

if TYPE_CHECKING:
    from ..manager import PluginManager


_Component = TypeVar("_Component", BaseTool, BaseTag)


def _resolve_component(
    component: _Component | type[_Component], base: type[_Component]
) -> _Component:
    """Construct classes without arguments and preserve supplied instances."""
    if isinstance(component, type) and issubclass(component, base):
        component = component()
    if not isinstance(component, base):
        raise TypeError(f"Expected a {base.__name__} instance or subclass")
    if not isinstance(component.name, str) or not component.name.strip():
        raise ValueError("Component name must be a nonempty string")
    return component


class RegistrationMixin:
    plugin_mgr: PluginManager | None

    def set_webui_theme(
        self,
        tokens: dict[str, str] | None = None,
        *,
        light: dict[str, str] | None = None,
        dark: dict[str, str] | None = None,
    ) -> None:
        """Replace this plugin's WebUI CSS custom properties in all clients.

        Call from the plugin event loop, typically during initialize(). Common
        tokens apply to both modes; light/dark override them for that mode.
        Later plugin registrations win conflicts. Runtime-only: termination,
        disable, reload and uninstall remove the theme; initialize must restore
        it. Connected WebUIs synchronize within their next polling interval.
        Overrides belong to PluginComponents and are cleaned up automatically.
        Pass an empty dict without light/dark overrides to reset this plugin's
        entire theme at runtime; terminate() needs no explicit cleanup.
        """
        frame = inspect.currentframe().f_back
        plugin_id = None
        if frame and self.plugin_mgr:
            plugin_id = self.plugin_mgr.get_plugin_id_for_module(
                frame.f_globals.get("__name__", ""),
            )
        if not plugin_id:
            raise RuntimeError("Plugin context is not associated with a loaded plugin")
        self.plugin_mgr.set_plugin_webui_theme(
            plugin_id, tokens, light=light, dark=dark
        )

    def _component_plugin_id(self) -> str:
        frame = inspect.currentframe()
        try:
            caller = frame.f_back.f_back
            plugin_id = (
                self.plugin_mgr.get_plugin_id_for_module(
                    caller.f_globals.get("__name__", "")
                )
                if self.plugin_mgr and caller
                else None
            )
        finally:
            del frame
        if not plugin_id:
            raise RuntimeError("Plugin context is not associated with a loaded plugin")
        return plugin_id

    @overload
    def register_tool(self, name: BaseTool | type[BaseTool]) -> None: ...

    @overload
    def register_tool(
        self, name: str, description: str, params: dict, func: Callable
    ) -> None: ...

    def register_tool(
        self,
        name: str | BaseTool | type[BaseTool],
        description: str | None = None,
        params: dict | None = None,
        func: Callable | None = None,
    ) -> None:
        """Register a plugin-owned tool immediately on the plugin event loop.

        Pass an instance, a class, or name, description, params and callback.
        Classes are called without arguments. Pass an instance for ctx or other dependencies.
        Duplicate identities raise ValueError; unregister before replacing.
        """
        plugin_id = self._component_plugin_id()
        if not isinstance(name, str):
            if any(arg is not None for arg in (description, params, func)):
                raise TypeError("Pass a BaseTool alone or all four callback arguments")
            tool = _resolve_component(name, BaseTool)
            schema = tool.get_schema()
            if schema.get("name") != tool.name:
                raise ValueError("Tool name must match its schema")
            self.plugin_mgr.component_bindings.register(
                plugin_id,
                "tool",
                tool.name,
                schema["description"],
                schema["parameters"],
                tool.execute,
                tool_instance=tool,
            )
            return
        if func is None or description is None or params is None:
            raise TypeError("Expected name, description, params and func")
        self.plugin_mgr.component_bindings.register(
            plugin_id, "tool", name, description, params, func
        )

    def unregister_tool(self, name: str) -> bool:
        """Remove only this plugin's tool; return False when absent."""
        plugin_id = self._component_plugin_id()
        return self.plugin_mgr.component_bindings.unregister(plugin_id, "tool", name)

    @overload
    def register_tag(self, name: BaseTag | type[BaseTag]) -> None: ...

    @overload
    def register_tag(
        self, name: str, description: str, func: Callable, parent: str | None = "msg"
    ) -> None: ...

    def register_tag(
        self,
        name: str | BaseTag | type[BaseTag],
        description: str | None = None,
        func: Callable | None = None,
        parent: str | None = "msg",
    ) -> None:
        """Register a plugin-owned tag immediately on the plugin event loop.

        Classes are called without arguments. Pass an instance for ctx or other dependencies.
        The tag's parent determines whether it is a message or root tag.
        Duplicate identities raise ValueError; unregister before replacing.
        """
        plugin_id = self._component_plugin_id()
        if not isinstance(name, str):
            if description is not None or func is not None or parent != "msg":
                raise TypeError("Pass a BaseTag alone or use the callback form")
            tag = _resolve_component(name, BaseTag)
            if not isinstance(tag.description, str):
                raise TypeError("Tag description must be a string")
            self.plugin_mgr.component_bindings.register(
                plugin_id,
                "tag",
                tag.name,
                tag.description,
                tag.handle,
                tag.parent,
                tag_instance=tag,
            )
            return
        if description is None or func is None:
            raise TypeError("Expected name, description and func")
        self.plugin_mgr.component_bindings.register(
            plugin_id, "tag", name, description, func, parent
        )

    def unregister_tag(self, name: str) -> bool:
        """Remove only this plugin's tag; return False when absent."""
        plugin_id = self._component_plugin_id()
        return self.plugin_mgr.component_bindings.unregister(plugin_id, "tag", name)

    @overload
    def register_hook(self, handler: EventHandler) -> None: ...

    @overload
    def register_hook(
        self, handler: Callable, priority: Priority | int, event_type: EventType
    ) -> None: ...

    def register_hook(
        self,
        handler: Callable | EventHandler,
        priority: Priority | int | None = None,
        event_type: EventType | None = None,
    ) -> None:
        """Register a plugin-owned hook immediately on the plugin event loop.

        Pass an EventHandler alone or a callback with priority and event type.
        Duplicate identities raise ValueError; unregister before replacing.
        """
        plugin_id = self._component_plugin_id()
        if isinstance(handler, EventHandler):
            if priority is not None or event_type is not None:
                raise TypeError("Pass an EventHandler alone")
            if not callable(handler.handler):
                raise TypeError("EventHandler must contain a callable")
            self.plugin_mgr.component_bindings.register(
                plugin_id,
                "hook",
                handler.handler,
                handler.priority,
                handler.event_type,
                hook_instance=handler,
            )
            return
        if priority is None or event_type is None:
            raise TypeError("Expected handler, priority and event_type")
        self.plugin_mgr.component_bindings.register(
            plugin_id, "hook", handler, priority, event_type
        )

    @overload
    def unregister_hook(self, handler: EventHandler) -> bool: ...

    @overload
    def unregister_hook(self, handler: Callable, event_type: EventType) -> bool: ...

    def unregister_hook(
        self, handler: Callable | EventHandler, event_type: EventType | None = None
    ) -> bool:
        """Remove only this plugin's hook; return False when absent."""
        plugin_id = self._component_plugin_id()
        if isinstance(handler, EventHandler):
            if event_type is not None:
                raise TypeError("Pass an EventHandler alone")
            return self.plugin_mgr.component_bindings.unregister(
                plugin_id, "hook", handler
            )
        if event_type is None:
            raise TypeError("Expected handler and event_type")
        return self.plugin_mgr.component_bindings.unregister(
            plugin_id, "hook", handler, event_type
        )

    def register_page(
        self,
        route: str,
        func: Callable | PluginPage,
        auth: bool = True,
        menu: dict | PageMenu | None = None,
    ) -> None:
        """Register a plugin-owned page immediately on the plugin event loop.

        Duplicate identities raise ValueError; unregister before replacing.
        """
        plugin_id = self._component_plugin_id()
        self.plugin_mgr.component_bindings.register(
            plugin_id, "page", route, func, auth, menu
        )

    def unregister_page(self, route: str) -> bool:
        """Remove only this plugin's page; return False when absent."""
        plugin_id = self._component_plugin_id()
        return self.plugin_mgr.component_bindings.unregister(plugin_id, "page", route)

    def register_api(
        self, method: str, path: str, func: Callable, auth: bool = True, **kwargs
    ) -> None:
        """Register a plugin-owned api immediately on the plugin event loop.

        Duplicate identities raise ValueError; unregister before replacing.
        """
        plugin_id = self._component_plugin_id()
        self.plugin_mgr.component_bindings.register(
            plugin_id, "api", method, path, func, auth, **kwargs
        )

    def unregister_api(self, method: str, path: str) -> bool:
        """Remove only this plugin's api; return False when absent."""
        plugin_id = self._component_plugin_id()
        return self.plugin_mgr.component_bindings.unregister(
            plugin_id, "api", method, path
        )

    def register_ws(self, path: str, func: Callable, auth: bool = True) -> None:
        """Register a plugin-owned ws immediately on the plugin event loop.

        Duplicate identities raise ValueError; unregister before replacing.
        """
        plugin_id = self._component_plugin_id()
        self.plugin_mgr.component_bindings.register(plugin_id, "ws", path, func, auth)

    def unregister_ws(self, path: str) -> bool:
        """Remove only this plugin's ws; return False when absent."""
        plugin_id = self._component_plugin_id()
        return self.plugin_mgr.component_bindings.unregister(plugin_id, "ws", path)

    def register_static(self, path: str, directory: str, html: bool = False) -> None:
        """Register a plugin-owned static immediately on the plugin event loop.

        Duplicate identities raise ValueError; unregister before replacing.
        """
        plugin_id = self._component_plugin_id()
        self.plugin_mgr.component_bindings.register(
            plugin_id, "static", path, directory, html
        )

    def unregister_static(self, path: str) -> bool:
        """Remove only this plugin's static; return False when absent."""
        plugin_id = self._component_plugin_id()
        return self.plugin_mgr.component_bindings.unregister(plugin_id, "static", path)

    def register_widget(
        self,
        widget_id: str,
        label: str | dict[str, str],
        func: Callable,
        icon: str = "Box",
        color: str = "blue",
        order: int = 100,
        size: str = "small",
    ) -> None:
        """Register a plugin-owned widget immediately on the plugin event loop.

        Duplicate identities raise ValueError; unregister before replacing.
        """
        plugin_id = self._component_plugin_id()
        self.plugin_mgr.component_bindings.register(
            plugin_id, "widget", widget_id, label, icon, color, order, size, func
        )

    def unregister_widget(self, widget_id: str) -> bool:
        """Remove only this plugin's widget; return False when absent."""
        plugin_id = self._component_plugin_id()
        return self.plugin_mgr.component_bindings.unregister(
            plugin_id, "widget", widget_id
        )

    async def register_subagent(self, preset: SubAgentPreset) -> dict:
        """Register a read-only plugin subagent preset and return its ID/settings.

        Call during plugin initialization with a core.plugin.SubAgentPreset.
        The plugin ID and preset name identify the registration. Repeated calls
        update settings and scope from plugin code. Populate preset.scope from
        plugin configuration to let users choose sessions in the plugin schema.
        Presets are read-only in WebUI and exist only while registered.
        BaseTool instances in tools are runtime-only and scoped to this preset.
        Plugin shutdown removes these bindings; initialization must restore them.
        Names must be unique across all presets; conflicts raise ValueError.
        """
        if not isinstance(preset, SubAgentPreset):
            raise TypeError("preset must be a core.plugin.SubAgentPreset instance")
        frame = inspect.currentframe().f_back
        plugin_id = None
        if frame and self.plugin_mgr:
            plugin_id = self.plugin_mgr.get_plugin_id_for_module(
                frame.f_globals.get("__name__", ""),
            )
        if not plugin_id:
            raise RuntimeError("Plugin context is not associated with a loaded plugin")
        return await self.plugin_mgr.register_plugin_subagent(plugin_id, preset)

    async def unregister_subagent(self, preset_id: str) -> bool:
        """Remove a preset owned by the calling plugin using its registered ID.

        Return False if it is already absent. Raise PermissionError for user
        presets or presets owned by another plugin. Remove runtime settings,
        session scopes and runtime tools, retaining existing agent sessions.
        Running turns are not interrupted; later turns require the preset again.
        """
        if not isinstance(preset_id, str) or not preset_id.strip():
            raise ValueError("preset_id must be a non-empty string")
        frame = inspect.currentframe().f_back
        plugin_id = None
        if frame and self.plugin_mgr:
            plugin_id = self.plugin_mgr.get_plugin_id_for_module(
                frame.f_globals.get("__name__", ""),
            )
        if not plugin_id:
            raise RuntimeError("Plugin context is not associated with a loaded plugin")
        return await self.plugin_mgr.unregister_plugin_subagent(plugin_id, preset_id)

    async def register_skill(self, relative_path: str) -> list[SkillInfo]:
        """Register a skill or its immediate child skills and return copies of successful entries.

        Paths are relative to the plugin root. A direct SKILL.md takes precedence.
        Invalid or duplicate skills are logged and skipped independently.
        """
        return await self.plugin_mgr.register_plugin_skill(
            self._component_plugin_id(), relative_path
        )

    async def unregister_skill(self, name: str) -> bool:
        """Withdraw one skill owned by the calling plugin without deleting files."""
        return await self.plugin_mgr.unregister_plugin_skill(
            self._component_plugin_id(), name
        )

    async def register_provider(self, relative_path: str) -> str:
        """Register a Provider directory for the calling plugin."""
        frame = inspect.currentframe().f_back
        plugin_id = None
        if frame and self.plugin_mgr:
            module_name = frame.f_globals.get("__name__", "")
            plugin_id = self.plugin_mgr.get_plugin_id_for_module(module_name)
        if not plugin_id:
            raise RuntimeError("Plugin context is not associated with a loaded plugin")
        return await self.plugin_mgr.register_plugin_provider(plugin_id, relative_path)

    async def unregister_provider(self, provider_format: str) -> bool:
        """Unregister a Provider type owned by the calling plugin."""
        frame = inspect.currentframe().f_back
        plugin_id = None
        if frame and self.plugin_mgr:
            module_name = frame.f_globals.get("__name__", "")
            plugin_id = self.plugin_mgr.get_plugin_id_for_module(module_name)
        if not plugin_id:
            raise RuntimeError("Plugin context is not associated with a loaded plugin")
        return await self.plugin_mgr.unregister_plugin_provider(
            plugin_id, provider_format
        )

    async def register_adapter(self, relative_path: str) -> str:
        """Register an Adapter directory for the calling plugin."""
        frame = inspect.currentframe().f_back
        plugin_id = None
        if frame and self.plugin_mgr:
            module_name = frame.f_globals.get("__name__", "")
            plugin_id = self.plugin_mgr.get_plugin_id_for_module(module_name)
        if not plugin_id:
            raise RuntimeError("Plugin context is not associated with a loaded plugin")
        return await self.plugin_mgr.register_plugin_adapter(plugin_id, relative_path)

    async def unregister_adapter(self, platform: str) -> bool:
        """Unregister an Adapter type owned by the calling plugin."""
        frame = inspect.currentframe().f_back
        plugin_id = None
        if frame and self.plugin_mgr:
            module_name = frame.f_globals.get("__name__", "")
            plugin_id = self.plugin_mgr.get_plugin_id_for_module(module_name)
        if not plugin_id:
            raise RuntimeError("Plugin context is not associated with a loaded plugin")
        return await self.plugin_mgr.unregister_plugin_adapter(plugin_id, platform)

    async def register_adapter_capability(
        self,
        *,
        platform: str,
        capability_type: type[BaseCapability],
        factory: Callable[[BaseAdapter], BaseCapability],
    ) -> None:
        """Attach a plugin-owned capability to existing and future platform accounts.

        The synchronous factory receives one adapter and returns a fresh capability.
        Optional async initialize/terminate hooks may own resources and requests.
        Registration is atomic across current instances; duplicates never replace
        native capabilities. Hooks must not mutate capability registrations.
        """
        frame = inspect.currentframe().f_back
        plugin_id = None
        if frame and self.plugin_mgr:
            plugin_id = self.plugin_mgr.get_plugin_id_for_module(
                frame.f_globals.get("__name__", ""),
            )
        if not plugin_id:
            raise RuntimeError("Plugin context is not associated with a loaded plugin")
        await self.plugin_mgr.register_plugin_adapter_capability(
            plugin_id,
            platform,
            capability_type,
            factory,
        )

    async def unregister_adapter_capability(
        self,
        *,
        platform: str,
        capability_type: type[BaseCapability],
    ) -> bool:
        """Withdraw only the calling plugin's binding and close its instances."""
        frame = inspect.currentframe().f_back
        plugin_id = None
        if frame and self.plugin_mgr:
            plugin_id = self.plugin_mgr.get_plugin_id_for_module(
                frame.f_globals.get("__name__", ""),
            )
        if not plugin_id:
            raise RuntimeError("Plugin context is not associated with a loaded plugin")
        return await self.plugin_mgr.unregister_plugin_adapter_capability(
            plugin_id,
            platform,
            capability_type,
        )
