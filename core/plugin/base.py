from abc import ABC, abstractmethod
from copy import copy

from .plugin_context import PluginContext


class BasePlugin(ABC):
    def __init__(self, ctx: PluginContext, cfg: dict) -> None:
        self.ctx = ctx
        if isinstance(ctx, PluginContext):
            self.ctx = copy(ctx)
            self.ctx._component_instance = self
        self.plugin_cfg = cfg

    @abstractmethod
    async def initialize(self) -> None:
        """Called when the plugin is loaded"""

    @abstractmethod
    async def terminate(self) -> None:
        """Called before the plugin is to be turned off"""
