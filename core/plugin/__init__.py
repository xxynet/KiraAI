import inspect
from logging import Logger
from typing import TYPE_CHECKING

from core.agent.hook_context import ToolCallContext
from core.logging_manager import get_logger

from .base import BasePlugin
from .decorators import on, register, register_tool
from .handlers import EventHandler, EventType, Priority
from .manager import PluginManager
from .metadata import PluginInfo
from .pages import PageMenu, PluginPage
from .plugin_agent_executor import PluginAgentExecutor
from .plugin_context import PluginContext
from .registry import get_plugin_id_for_module as _get_plugin_id_for_module
from .subagent import SubAgentPreset

_default_logger = get_logger("plugin", "orange")

if TYPE_CHECKING:
    logger: Logger


def __getattr__(name: str) -> Logger:
    if name != "logger":
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    # Resolve once at import/access time so logging keeps its native call site,
    # exception handling and thread/task behavior without a shared mutable owner.
    frame = inspect.currentframe()
    try:
        frame = frame.f_back if frame is not None else None
        while frame is not None:
            module_name = frame.f_globals.get("__name__", "")
            if module_name != __name__ and not module_name.startswith("importlib."):
                plugin_id = _get_plugin_id_for_module(module_name)
                if plugin_id:
                    return get_logger(f"plugin.{plugin_id}", "orange")
                break
            frame = frame.f_back
    finally:
        del frame
    return _default_logger


__all__ = [
    "BasePlugin",
    "EventHandler",
    "EventType",
    "PageMenu",
    "PluginAgentExecutor",
    "PluginContext",
    "PluginInfo",
    "PluginManager",
    "PluginPage",
    "Priority",
    "SubAgentPreset",
    "ToolCallContext",
    "logger",
    "on",
    "register",
    "register_tool",
]
