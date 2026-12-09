from __future__ import annotations

import inspect
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from core.agent.base_agent_executor import (
    AgentStepResult,
    BaseAgentExecutionContext,
)
from core.agent.config import AgentExecutionConfig, ToolExecutionConfig
from core.agent.func_tool_manager import FuncToolManager
from core.agent.hooks import AgentExecutionHooks
from core.agent.main_agent_runs import MainAgentRuns
from core.agent.message import OpenAIMessage
from core.agent.tool import ToolSet
from core.agent.tool_executor import ToolExecutor
from core.chat import (
    Group,
    KiraIMMessage,
    KiraIMSentResult,
    KiraMessageEvent,
    MessageChain,
    Session,
    User,
)
from core.chat.message_router import MessageRouter
from core.chat.session_buffer import SessionBuffer
from core.chat.session_manager import SessionManager
from core.config import KiraConfig
from core.event_bus import EventBus
from core.persona import PersonaManager
from core.sticker_manager import StickerManager
from core.utils.path_utils import get_data_path
from core.utils.tool_utils import BaseTool
from core.workflow.src.im.batching import publish_buffered_messages

from ..adapter import AdapterManager, BaseAdapter, BaseCapability, IMCapability
from ..provider import (
    EmbeddingModelClient,
    LLMModelClient,
    LLMRequest,
    LLMResponse,
    ModelType,
    ProviderManager,
)
from .handlers import EventType, Priority
from .pages import PageMenu, PluginPage
from .plugin_agent_executor import PluginAgentExecutor
from .subagent import SubAgentPreset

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
class PluginContext:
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

    def get_buffer(self, sid: str) -> SessionBuffer:
        buffer = self.session_buffer_mgr.get_buffer(sid)
        return buffer

    async def get_session_capabilities(self, sid: str) -> dict:
        global_capabilities = self.config.get_config("bot_config.capabilities", {})
        return await self.session_mgr.get_effective_capabilities(
            sid, global_capabilities
        )

    async def flush_session_messages(
        self,
        sid: str,
        filter_fn: Callable[[KiraMessageEvent], bool] | None = None,
    ) -> bool:
        """Publish matching buffered events, leaving unmatched events buffered.

        Return True when a batch is published, or False when no events match.
        Publication does not imply processing has completed. Errors propagate.
        """
        return await publish_buffered_messages(
            self.session_buffer_mgr,
            self.event_bus,
            sid,
            filter_fn=filter_fn,
        )

    def steer_main_agent(
        self, target: Session | str, message: str | OpenAIMessage
    ) -> bool:
        """Queue a user instruction for the unique active IM turn of a session.

        A string may be a SID or internal ID. A Session uses its internal ID when
        present and its SID otherwise.
        Call from the workflow event loop. True means the instruction was accepted for
        the next model request, which may be skipped if the turn stops. False means
        the target was missing or ambiguous, or the turn no longer accepts steering.
        """
        if isinstance(target, Session):
            target = target.internal_id or target.sid
        return self._main_agent_runs.steer(target, message)

    def create_agent_executor(
        self,
        model_group: list[LLMModelClient] | None = None,
        *,
        tools: Sequence[BaseTool] | ToolSet | None = None,
        context: BaseAgentExecutionContext | None = None,
        request: LLMRequest | None = None,
        hooks: AgentExecutionHooks[BaseAgentExecutionContext] | None = None,
        tool_executor: ToolExecutor | None = None,
        config: AgentExecutionConfig | None = None,
        on_result: Callable[[AgentStepResult], Awaitable[None]] | None = None,
    ) -> PluginAgentExecutor:
        """Create an independent agent, using the default LLM when models are omitted.

        Pass a sequence of tool instances or a ToolSet via tools, or configure a custom request.
        """
        if model_group is None:
            client = self.get_default_llm_client()
            if client is None:
                raise ValueError("No default LLM is available for agent execution")
            model_group = [client]
        return PluginAgentExecutor(
            model_group,
            tools=tools,
            context=context,
            request=request,
            hooks=hooks,
            tool_executor=tool_executor,
            config=config,
            on_result=on_result,
        )

    async def run_agent(
        self,
        prompt: str | OpenAIMessage,
        *,
        tools: Sequence[BaseTool] | ToolSet | None = None,
        model_group: list[LLMModelClient] | None = None,
        max_steps: int = AgentExecutionConfig.max_steps,
        final_step_hint: str | None = AgentExecutionConfig.final_step_hint,
        max_tool_calls_per_step: int = ToolExecutionConfig.max_tool_calls_per_step,
        tool_call_timeout: float | None = ToolExecutionConfig.tool_call_timeout,
        max_tool_output_tokens: int = ToolExecutionConfig.max_tool_output_tokens,
        **kwargs: Any,
    ) -> LLMResponse:
        """Run a prompt in a fresh conversation and return the final LLM response.

        Use the default LLM unless a model group is supplied.
        Raise RuntimeError if execution fails or ends without a final response.
        """
        config = AgentExecutionConfig(
            max_steps=max_steps,
            final_step_hint=final_step_hint,
            tool_config=ToolExecutionConfig(
                max_tool_calls_per_step=max_tool_calls_per_step,
                tool_call_timeout=tool_call_timeout,
                max_tool_output_tokens=max_tool_output_tokens,
            ),
        )
        executor = self.create_agent_executor(
            model_group,
            tools=tools,
            config=config,
        )
        task = executor.queue(prompt)
        if task is None:
            raise RuntimeError("Agent execution did not start")
        result = await task
        if result is None:
            raise RuntimeError("Agent execution produced no result")
        if result.state != "success":
            raise RuntimeError(
                result.err or f"Agent execution ended with state: {result.state}"
            )
        if not result.is_final or result.has_tool_calls or result.llm_response is None:
            raise RuntimeError("Agent execution ended without a final reply")
        return result.llm_response

    def get_default_llm_client(self, session: Session | None = None) -> LLMModelClient:
        """Get the session's selected LLM or the global default if unavailable.

        Pass a session loaded from session_mgr; incoming event sessions may
        contain routing information only.
        """
        return self.provider_mgr.get_default_llm(session=session)

    def get_default_fast_llm_client(self) -> LLMModelClient:
        client = self.get_llm_client(llm_type="fast")
        return client

    def get_llm_client(
        self, model_uuid: str | None = None, llm_type: str | None = None
    ) -> LLMModelClient | None:
        """
        Get LLMModelClient object by model uuid
        :param model_uuid: provider_id:model_id
        :param llm_type: default or fast or None
        :return: LLMModelClient
        """
        if llm_type and llm_type == "default":
            client = self.provider_mgr.get_default_llm()
            if isinstance(client, LLMModelClient):
                return client

        if llm_type and llm_type == "fast":
            client = self.provider_mgr.get_default_fast_llm()
            if isinstance(client, LLMModelClient):
                return client
        try:
            parts = model_uuid.split(":")
            provider_id = parts[0]
            model_id = ":".join(parts[1:])
            client = self.provider_mgr.get_model_client(
                provider_id, model_id, ModelType.LLM
            )
        except Exception:
            return
        if isinstance(client, LLMModelClient):
            return client
        return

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

    def register_tool(
        self, name: str, description: str, params: dict, func: Callable
    ) -> None:
        """Register a plugin-owned tool immediately on the plugin event loop.

        Duplicate identities raise ValueError; unregister before replacing.
        """
        plugin_id = self._component_plugin_id()
        self.plugin_mgr.component_bindings.register(
            plugin_id, "tool", name, description, params, func
        )

    def unregister_tool(self, name: str) -> bool:
        """Remove only this plugin's tool; return False when absent."""
        plugin_id = self._component_plugin_id()
        return self.plugin_mgr.component_bindings.unregister(plugin_id, "tool", name)

    def register_tag(
        self, name: str, description: str, func: Callable, parent: str | None = "msg"
    ) -> None:
        """Register a plugin-owned tag immediately on the plugin event loop.

        Duplicate identities raise ValueError; unregister before replacing.
        """
        plugin_id = self._component_plugin_id()
        self.plugin_mgr.component_bindings.register(
            plugin_id, "tag", name, description, func, parent
        )

    def unregister_tag(self, name: str) -> bool:
        """Remove only this plugin's tag; return False when absent."""
        plugin_id = self._component_plugin_id()
        return self.plugin_mgr.component_bindings.unregister(plugin_id, "tag", name)

    def register_hook(
        self, handler: Callable, priority: Priority | int, event_type: EventType
    ) -> None:
        """Register a plugin-owned hook immediately on the plugin event loop.

        Duplicate identities raise ValueError; unregister before replacing.
        """
        plugin_id = self._component_plugin_id()
        self.plugin_mgr.component_bindings.register(
            plugin_id, "hook", handler, priority, event_type
        )

    def unregister_hook(self, handler: Callable, event_type: EventType) -> bool:
        """Remove only this plugin's hook; return False when absent."""
        plugin_id = self._component_plugin_id()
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

    def get_default_embedding_client(self) -> EmbeddingModelClient | None:
        client = self.provider_mgr.get_default_embedding()
        if isinstance(client, EmbeddingModelClient):
            return client

    def get_embedding_client(
        self, model_uuid: str, default: bool = False
    ) -> EmbeddingModelClient | None:
        if default:
            client = self.provider_mgr.get_default_embedding()
            if isinstance(client, EmbeddingModelClient):
                return client
            return
        try:
            parts = model_uuid.split(":")
            provider_id = parts[0]
            model_id = ":".join(parts[1:])
            client = self.provider_mgr.get_model_client(
                provider_id, model_id, ModelType.EMBEDDING
            )
        except Exception:
            return
        if isinstance(client, EmbeddingModelClient):
            return client
        return

    async def emit_custom_event(self, event_name: str, payload: dict | None = None):
        from core.chat.message_utils import KiraCustomEvent

        plugin_id = None
        frame = inspect.currentframe().f_back
        if frame and self.plugin_mgr:
            module_name = frame.f_globals.get("__name__", "")
            plugin_id = self.plugin_mgr.get_plugin_id_for_module(module_name)

        event = KiraCustomEvent(
            event_name=event_name,
            source_plugin=plugin_id or "unknown",
            payload=payload or {},
            timestamp=int(time.time()),
        )

        await self.event_bus.publish(event)
        return event

    async def publish_notice(
        self,
        session: Session | str,
        chain: MessageChain,
        is_mentioned: bool = True,
        *,
        extra: dict | None = None,
    ):
        """Publish an IM system notice, preserving internal extra metadata through batching."""
        target = await self.session_mgr.resolve_session(session)
        adapter = self.adapter_mgr.get_adapter(target.adapter_name)
        if adapter is None:
            raise ValueError(f"Failed to get adapter: {target.adapter_name}")
        try:
            im = adapter.get_capability(IMCapability)
        except ValueError:
            supported_elements = []
        else:
            supported_elements = list(
                (await im.get_message_metadata()).supported_elements
            )
        now = int(time.time())
        event = KiraMessageEvent(
            adapter=adapter.info,
            supported_elements=supported_elements,
            message=KiraIMMessage(
                timestamp=now,
                sender=User(
                    user_id=target.session_id
                    if target.session_type == "dm"
                    else "unknown",
                    nickname="system",
                ),
                group=Group(group_id=target.session_id)
                if target.session_type == "gm"
                else None,
                message_id="system_message",
                self_id=adapter.config.get("self_id"),
                is_notice=True,
                is_mentioned=is_mentioned,
                extra=dict(extra) if extra is not None else None,
                chain=chain,
            ),
            timestamp=now,
        )
        event.session = target
        await self.event_bus.publish(event)

    async def send_message_chain(
        self, session: Session | str, chain: MessageChain, *, bot: User | None = None
    ) -> KiraIMSentResult:
        """
        Send a message chain to the specified session.
        :param session: Full Session object, stored internal ID, or routing SID.
        :param chain: MessageChain object
        :param bot: Bot identity to include in outgoing history.
        :return: KiraIMSentResult object
        """
        target = await self.session_mgr.resolve_session(session)
        return await self.message_router.send_message_chain(
            target,
            chain,
            bot=bot,
        )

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
