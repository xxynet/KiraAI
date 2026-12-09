from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from core.agent.func_tool_manager import FuncToolManager
from core.agent.main_agent_runs import MainAgentRuns
from core.chat.message_router import MessageRouter
from core.chat.session_manager import SessionManager
from core.config import KiraConfig
from core.event_bus import EventBus
from core.persona import PersonaManager
from core.sticker_manager import StickerManager
from core.utils.path_utils import get_data_path

from ..adapter import AdapterManager
from ..provider import ProviderManager
from .context_mixins.agent_execution import AgentExecutionMixin
from .context_mixins.messaging import MessagingMixin
from .context_mixins.registration import RegistrationMixin

if TYPE_CHECKING:
    from core.agent.mcp_mgr import MCPManager
    from core.agent.skills_mgr import SkillsManager
    from core.agent.subagent_manager import SubAgentManager
    from core.chat.message_history import MessageHistoryService
    from core.chat.session_buffer import SessionBufferManager
    from core.db.service import DatabaseService
    from core.image_desc_cache import ImageDescCache
    from core.message_manager import MessageProcessor
    from core.prompt_manager import PromptManager
    from core.workflow.src.im.message_delivery import MessageDeliveryService

    from .base import BasePlugin
    from .manager import PluginManager


@dataclass
class PluginContext(RegistrationMixin, AgentExecutionMixin, MessagingMixin):
    db: DatabaseService

    config: KiraConfig

    event_bus: EventBus

    provider_mgr: ProviderManager

    tool_mgr: FuncToolManager

    adapter_mgr: AdapterManager

    persona_mgr: PersonaManager

    sticker_mgr: StickerManager

    session_mgr: SessionManager

    prompt_mgr: PromptManager

    skills_mgr: SkillsManager

    mcp_mgr: MCPManager | None

    message_processor: MessageProcessor

    # Query structured incoming/outgoing messages and their memory links.
    message_history: MessageHistoryService

    image_desc_cache: ImageDescCache

    session_buffer_mgr: SessionBufferManager

    message_delivery: MessageDeliveryService

    message_router: MessageRouter

    subagent_mgr: SubAgentManager

    plugin_mgr: PluginManager | None = None

    _main_agent_runs: MainAgentRuns = field(repr=False, kw_only=True)

    @property
    def sticker_manager(self) -> StickerManager:
        """Compatibility alias for plugins using the original attribute name."""
        return self.sticker_mgr

    def get_plugin_data_dir(self) -> Path | None:
        base_dir = get_data_path() / "plugin_data"
        frame = inspect.currentframe()
        if frame is None:
            return base_dir
        caller_frame = frame.f_back
        if caller_frame is None:
            return base_dir
        module_name = caller_frame.f_globals.get("__name__", "")
        plugin_id = None
        if self.plugin_mgr is not None and module_name:
            plugin_id = self.plugin_mgr.get_plugin_id_for_module(module_name)
        if not plugin_id:
            return
        plugin_dir = base_dir / plugin_id
        plugin_dir.mkdir(parents=True, exist_ok=True)
        return plugin_dir

    def get_plugin_inst(self, plugin_id: str) -> BasePlugin | None:
        inst = self.plugin_mgr.get_plugin_inst(plugin_id)
        return inst

    def get_lang(self) -> str:
        """Get the configured backend language code (e.g. 'zh', 'en').

        Returns 'en' as default if not set.
        """
        return self.config.get_config("locale.lang", "en")

    def get_timezone(self):
        """Get the configured timezone object for the application.

        Returns a ZoneInfo object if locale.TZ is configured and valid,
        or None otherwise — callers should fall back to datetime.now().
        """
        return self.config.get_timezone()
