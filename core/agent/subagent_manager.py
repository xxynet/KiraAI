from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import Literal
from weakref import WeakValueDictionary

from core.chat.message_elements import Image, Text
from core.chat.message_history import MessageHistoryService, _deserialize_message_chain
from core.chat.message_utils import (
    KiraCustomEvent,
    KiraIMMessage,
    KiraMessageBatchEvent,
    MessageChain,
)
from core.chat.session import Session, User
from core.chat.session_manager import SessionManager
from core.config import DEFAULT_CONFIG, KiraConfig
from core.event_bus import EventBus
from core.logging_manager import get_logger
from core.persona.persona_manager import PersonaManager
from core.provider import (
    LLMModelClient,
    LLMRequest,
    LLMResponse,
    ModelType,
    ProviderManager,
)
from core.utils.media_refs import MEDIA_REF_TYPE
from core.utils.path_utils import get_data_path

from .base_agent_executor import AgentStepResult, AgentStreamDelta
from .config import AgentExecutionConfig, SubAgentConfig, ToolExecutionConfig
from .message import OpenAIMessage
from .skills_mgr import SkillsManager
from .subagent_event import SubAgentEvent
from .subagent_executor import (
    SubAgentConcurrency,
    SubAgentExecutionContext,
    SubAgentExecutionHooks,
    SubAgentExecutor,
)
from .subagent_presets import SubAgentPresetStore
from .tool import ToolSet

logger = get_logger("subagent", "cyan")
SUBAGENT_TOOL_NAMES = frozenset(
    {
        "spawn_agent",
        "list_agents",
        "send_message",
        "followup_task",
        "interrupt_agent",
    }
)
SUBAGENT_COMPLETED_EVENT = "subagent_completed"


def validate_subagent_config(config: dict) -> None:
    if not isinstance(config, dict):
        raise ValueError("subagent must be an object")
    for key, minimum in (
        ("session_retention_hours", 0),
        ("max_concurrent_per_session", 1),
    ):
        if key in config and (type(config[key]) is not int or config[key] < minimum):
            raise ValueError(
                f"subagent.{key} must be an integer greater than or equal to {minimum}"
            )


@dataclass(slots=True)
class _Agent:
    session: Session
    config: SubAgentConfig
    parent_tools: ToolSet
    custom_tools: ToolSet
    executor: SubAgentExecutor | None = None
    task: asyncio.Task | None = None
    step: AgentStepResult | None = None
    status: str = "queued"
    result: str = ""
    error: str = ""
    turn: int = 0
    pending: dict[str, OpenAIMessage] = field(default_factory=dict)
    partial: OpenAIMessage | None = None
    tool_response: LLMResponse | None = None
    partial_step: int = 0
    tool_message_start: int = 0


class SubAgentManager:
    """Own isolated agent sessions and background tasks without a main tool registry."""

    def __init__(
        self,
        session_manager: SessionManager,
        provider_manager: ProviderManager,
        *,
        message_history: MessageHistoryService,
        event_bus: EventBus,
        persona_manager: PersonaManager | None = None,
        skills_manager: SkillsManager | None = None,
        max_concurrent: int | None = None,
        max_agents: int = 128,
    ) -> None:
        limits = (
            (max_agents,) if max_concurrent is None else (max_agents, max_concurrent)
        )
        if any(
            not isinstance(value, int) or isinstance(value, bool) or value < 1
            for value in limits
        ):
            raise ValueError("Subagent limits must be positive")
        self.session_manager = session_manager
        self.provider_manager = provider_manager
        self.message_history = message_history
        self.event_bus = event_bus
        self.persona_manager = persona_manager
        self.skills_manager = skills_manager
        self.presets = SubAgentPresetStore()
        self._max_concurrent_override = max_concurrent
        self._standalone_semaphore = SubAgentConcurrency(self._get_max_concurrent)
        self._parent_semaphores: WeakValueDictionary[str, SubAgentConcurrency] = (
            WeakValueDictionary()
        )
        self.max_agents = max_agents
        self._agents: dict[str, _Agent] = {}
        self._closing = False
        self._creation_lock = asyncio.Lock()
        self.updates = asyncio.Event()

    async def initialize(self) -> None:
        """Retain history after restart without replaying unfinished external calls."""
        await self.presets.initialize()
        for session in await self.session_manager.get_sessions(include_content=False):
            if session.kind != "subagent":
                continue
            if not isinstance(session.data, dict) or not isinstance(
                session.data.get("subagent", {}), dict
            ):
                logger.error(
                    "Malformed subagent session %s data: %r", session.sid, session.data
                )
                continue
            state = session.data.get("subagent", {})
            if state.get("status") in {"queued", "running", "stopping"}:
                state = dict(state, status="interrupted")
                await self.session_manager.update_session(
                    session.sid,
                    data={**session.data, "subagent": state},
                )

    async def run_session_cleanup(self, config: KiraConfig) -> None:
        """Periodically apply the current retention setting."""
        while not self._closing:
            try:
                await self.cleanup_expired_sessions(config)
            except Exception:
                logger.exception("Unable to clean up expired subagent sessions")
            await asyncio.sleep(3600)

    async def cleanup_expired_sessions(self, config: KiraConfig) -> None:
        """Delete idle subagent sessions that have reached their retention limit."""
        if self._closing:
            return
        for session in await self.session_manager.get_sessions(
            include_content=False, kind="subagent"
        ):
            if session.updated_at is None:
                continue
            metadata = (
                session.data.get("subagent") if isinstance(session.data, dict) else None
            )
            override = (
                metadata.get("session_retention_hours")
                if isinstance(metadata, dict)
                else None
            )
            async with self._creation_lock:
                if self._closing:
                    return
                hours = override
                if hours is None:
                    subagent_config = config.get("bot_config", {}).get("subagent", {})
                    hours = subagent_config.get(
                        "session_retention_hours",
                        DEFAULT_CONFIG["bot_config"]["subagent"][
                            "session_retention_hours"
                        ],
                    )
                if type(hours) is not int or hours < 0:
                    logger.warning(
                        "Invalid retention hours for subagent session %s: %r",
                        session.sid,
                        hours,
                    )
                    continue
                if not hours or session.updated_at > int(time.time()) - hours * 3600:
                    continue
                agent = self._agents.get(session.internal_id)
                if (
                    agent is not None
                    and agent.task is not None
                    and not agent.task.done()
                ):
                    continue
                await self.session_manager.delete_session(session.sid)

    @staticmethod
    def _settings(config: SubAgentConfig) -> dict:
        return {
            "tool_mode": config.tool_mode,
            "tool_names": list(config.tool_names),
            "excluded_tools": list(config.excluded_tools),
            "skill_names": list(config.skill_names),
            "instruction": config.instruction,
            "instruction_source": config.instruction_source,
            "persona_id": config.persona_id,
            "max_steps": config.execution.max_steps,
            "final_step_hint": config.execution.final_step_hint,
            "tool_config": vars(config.execution.tool_config).copy(),
        }

    @staticmethod
    def _restore_settings(settings: dict) -> SubAgentConfig:
        return SubAgentConfig(
            execution=AgentExecutionConfig(
                max_steps=settings.get(
                    "max_steps", SubAgentConfig().execution.max_steps
                ),
                tool_config=ToolExecutionConfig(**settings.get("tool_config", {})),
                final_step_hint=settings.get("final_step_hint"),
            ),
            tool_mode=settings.get("tool_mode", "inherit"),
            tool_names=tuple(settings.get("tool_names", ())),
            excluded_tools=tuple(settings.get("excluded_tools", ())),
            skill_names=tuple(settings.get("skill_names", ())),
            instruction=settings.get("instruction", SubAgentConfig().instruction),
            instruction_source=settings.get("instruction_source", "custom"),
            persona_id=settings.get("persona_id"),
        )

    @staticmethod
    def _copy_tools(tools: ToolSet | None) -> ToolSet:
        return (
            ToolSet(
                [tool for tool in tools.tools if tool.name not in SUBAGENT_TOOL_NAMES]
            )
            if tools is not None
            else ToolSet()
        )

    def _tools(
        self,
        config: SubAgentConfig,
        parent_tools: ToolSet,
        custom_tools: ToolSet,
        preset_id: str | None = None,
    ) -> ToolSet:
        pool = custom_tools if config.tool_mode == "custom" else parent_tools
        merged = ToolSet(list(pool.tools))
        merged.add(*self.presets.get_plugin_tools(preset_id))
        tools = merged.tools
        if config.tool_mode == "custom" and (
            config.tool_names or preset_id is not None
        ):
            tools = [tool for tool in tools if tool.name in config.tool_names]
        blocked = SUBAGENT_TOOL_NAMES | set(config.excluded_tools)
        return ToolSet([tool for tool in tools if tool.name not in blocked])

    def _get_max_concurrent(self) -> int:
        if self._max_concurrent_override is not None:
            return self._max_concurrent_override
        subagent_config = self.session_manager.kira_config.get("bot_config", {}).get(
            "subagent", {}
        )
        limit = subagent_config.get(
            "max_concurrent_per_session",
            DEFAULT_CONFIG["bot_config"]["subagent"]["max_concurrent_per_session"],
        )
        if type(limit) is not int or limit < 1:
            raise ValueError(
                "subagent.max_concurrent_per_session must be a positive integer"
            )
        return limit

    def _semaphore_for(self, parent_id: str | None) -> SubAgentConcurrency:
        if parent_id is None:
            return self._standalone_semaphore
        semaphore = self._parent_semaphores.get(parent_id)
        if semaphore is None:
            semaphore = SubAgentConcurrency(self._get_max_concurrent)
            self._parent_semaphores[parent_id] = semaphore
        return semaphore

    def _reserve(self) -> None:
        if self._closing:
            raise RuntimeError("Subagent manager is shutting down")
        if len(self._agents) >= self.max_agents:
            for identity, agent in tuple(self._agents.items()):
                if agent.task is None or agent.task.done():
                    del self._agents[identity]
                    break
            else:
                raise RuntimeError("Subagent capacity reached")

    async def spawn(
        self,
        task: str | OpenAIMessage | None,
        *,
        parent_id: str | None = None,
        permission_session: Session | str | None = None,
        title: str = "",
        config: SubAgentConfig | None = None,
        parent_tools: ToolSet | None = None,
        tools: ToolSet | None = None,
        model_group: list[LLMModelClient] | None = None,
        preset_id: str | None = None,
        source_event: KiraMessageBatchEvent | None = None,
        session_retention_hours: int | None = None,
        source: Literal["agent", "user"] = "agent",
    ) -> dict:
        if session_retention_hours is not None and (
            type(session_retention_hours) is not int or session_retention_hours < 0
        ):
            raise ValueError("session_retention_hours must be a non-negative integer")
        async with self._creation_lock:
            return await self._spawn(
                task,
                parent_id=parent_id,
                permission_session=permission_session,
                title=title,
                config=config,
                parent_tools=parent_tools,
                tools=tools,
                model_group=model_group,
                preset_id=preset_id,
                source_event=source_event,
                session_retention_hours=session_retention_hours,
                source=source,
            )

    async def _spawn(
        self,
        task,
        **options,
    ) -> dict:
        """Create a durable conversation and optionally submit its first turn."""
        parent_id = options["parent_id"]
        permission_session = options["permission_session"]
        config = options["config"]
        parent_tools = options["parent_tools"]
        tools = options["tools"]
        model_group = options["model_group"]
        preset_id = options["preset_id"]
        title = options["title"]
        if task is not None:
            SubAgentExecutor._copy_user_message(task)
        self._reserve()
        if permission_session is None and parent_id is not None:
            permission_session = parent_id
        scope = (
            await self.session_manager.resolve_session(permission_session)
            if permission_session is not None
            else None
        )
        if scope is not None and scope.internal_id is None:
            raise ValueError("Permission session must already be stored")
        if preset_id is not None and not self.presets.is_preset_allowed(
            preset_id,
            scope.sid if scope else None,
        ):
            raise PermissionError(
                "Subagent preset is not allowed for the calling session"
            )
        title = title or (task if isinstance(task, str) else "Subagent")[:100]
        task = (
            self._input_message(task, options["source"]) if task is not None else None
        )
        config = config or SubAgentConfig()
        parent_tools = self._copy_tools(parent_tools)
        custom_tools = self._copy_tools(tools if tools is not None else parent_tools)
        selected = self._tools(config, parent_tools, custom_tools, preset_id)
        if preset_id is not None and model_group is not None:
            raise ValueError("A subagent preset supplies its own model configuration")
        models = (
            self._preset_models(preset_id)
            if preset_id is not None
            else self._models(model_group)
        )
        metadata = {
            "status": "queued" if task is not None else "idle",
            "scope_id": scope.internal_id if scope else None,
            "scope_sid": scope.sid if scope else None,
            "settings": self._settings(config),
            "resolved_tools": [tool.name for tool in selected.tools],
            "result": "",
            "error": "",
            "turn": 0,
        }
        if preset_id is not None:
            metadata["preset_id"] = preset_id
        session_retention_hours = options["session_retention_hours"]
        if session_retention_hours is not None:
            metadata["session_retention_hours"] = session_retention_hours
        session = await self.session_manager.create_subagent_session(
            title=title,
            parent_id=parent_id,
            data={"subagent": metadata},
        )
        agent = _Agent(
            session=session,
            config=config,
            parent_tools=parent_tools,
            custom_tools=custom_tools,
            status=metadata["status"],
        )
        self._build_executor(agent, scope or agent.session, models)
        agent.executor.context.event.set_source_batch(options["source_event"])
        self._agents[agent.session.internal_id] = agent
        if task is not None:
            agent.pending[task.extra["llm_message_id"]] = task
            self._track(agent, agent.executor.queue(task))
        self._changed()
        return self._info(agent.session, agent)

    def _changed(self) -> None:
        self.updates.set()
        self.updates = asyncio.Event()

    def _track(self, agent: _Agent, task: asyncio.Task | None) -> None:
        if task is None or task is agent.task:
            return
        agent.task = task

        def finished(completed) -> None:
            if completed is not agent.task:
                return
            if completed.cancelled():
                agent.status = "interrupted"
                agent.error = "CancelledError"
            elif completed.exception() is not None:
                agent.status = "error"
                agent.error = str(completed.exception())
            elif agent.status == "stopping":
                agent.status = "stopped"

            agent.pending.clear()
            self._changed()

        task.add_done_callback(finished)

    def _models(self, models: list[LLMModelClient] | None) -> list[LLMModelClient]:
        if models is not None:
            if not models:
                raise ValueError("A subagent requires at least one model")
            return models
        default = self.provider_manager.get_default_llm()
        if default is None:
            raise ValueError("No default LLM is available for subagent execution")
        return [default]

    def _preset_models(self, preset_id: str) -> list[LLMModelClient]:
        try:
            preset = self.presets.get(preset_id)
        except KeyError as exc:
            raise ValueError(f"Subagent preset is unavailable: {preset_id}") from exc
        if preset.model is None:
            return self._models(None)
        provider_id, model_id = preset.model.split(":", 1)
        model = self.provider_manager.get_model_client(
            provider_id,
            model_id,
            ModelType.LLM,
        )
        if model is None:
            raise ValueError(f"Subagent preset model is unavailable: {preset.model}")
        return [model]

    def _build_executor(
        self, agent: _Agent, scope: Session, models: list[LLMModelClient]
    ) -> None:
        event = SubAgentEvent(
            session=scope,
            agent_session=agent.session,
            source_session=scope
            if scope.internal_id != agent.session.internal_id
            else None,
            content="",
        )
        ctx = SubAgentExecutionContext(event=event)

        def selected_tools() -> ToolSet:
            preset_id = agent.session.data.get("subagent", {}).get("preset_id")
            return self._tools(
                agent.config, agent.parent_tools, agent.custom_tools, preset_id
            )

        request = LLMRequest(tool_set=selected_tools())
        instruction = None
        if agent.config.instruction_source == "custom" and agent.config.instruction:
            instruction = OpenAIMessage(
                role="system",
                content=agent.config.instruction,
            )

        async def begin() -> list[LLMModelClient] | None:
            current_scope = await self.session_manager.get_session(
                ctx.event.session.sid, include_content=False
            )
            if current_scope is None:
                raise PermissionError(
                    "The subagent permission session no longer exists"
                )
            stored_session = await self.session_manager.get_session(
                agent.session.sid, include_content=False
            )
            if (
                stored_session is None
                or stored_session.internal_id != agent.session.internal_id
            ):
                raise ValueError("The subagent session no longer exists")
            ctx.event.session = current_scope
            if ctx.event.source_session is not None:
                ctx.event.source_session = current_scope
            agent.status = "running"
            agent.partial = None
            agent.tool_response = None
            agent.partial_step = 0
            agent.step = None
            agent.result = ""
            agent.error = ""
            agent.turn += 1
            ctx.event.extra["turn"] = agent.turn
            metadata = dict(stored_session.data["subagent"])
            metadata.update(
                status="running",
                result="",
                error="",
                turn=agent.turn,
                step_index=0,
                updated_at=int(time.time()),
            )
            saved = await self.session_manager.update_memory(
                agent.session.sid,
                [],
                metadata={"subagent": metadata},
                require_existing=True,
                truncate=False,
            )
            if not saved:
                raise ValueError("The subagent session no longer exists")
            agent.session = await self.session_manager.resolve_session(
                agent.session.internal_id
            )
            ctx.event.agent_session = agent.session
            request.tool_set = selected_tools()
            request.tool_choice = "auto" if request.tool_set.tools else "none"
            ctx.messages[:] = [
                OpenAIMessage(**message) for message in agent.session.flatten_content()
            ]
            if instruction is not None:
                ctx.messages.insert(0, instruction)
            self._changed()
            preset_id = metadata.get("preset_id")
            return self._preset_models(preset_id) if preset_id is not None else None

        async def delta(item: AgentStreamDelta) -> None:
            if agent.partial is None or agent.partial_step != item.step_index:
                agent.partial = OpenAIMessage(role="assistant", content="")
                agent.partial.extra["subagent_turn"] = agent.turn
                agent.partial.extra["status"] = "streaming"
                agent.partial.to_memory_dict()
                agent.partial_step = item.step_index
            agent.partial.content += item.chunk.delta_text
            agent.partial.reasoning_content += item.chunk.delta_reasoning
            self._changed()

        async def tool_updated(response, call_id, status) -> None:
            if call_id is None:
                agent.tool_message_start = len(ctx.new_messages)
            if agent.partial is None:
                agent.partial = OpenAIMessage(
                    role="assistant",
                    content=response.text_response or "",
                    reasoning_content=response.reasoning_content or "",
                )
                agent.partial.extra["subagent_turn"] = agent.turn
                agent.partial.to_memory_dict()
            agent.partial.tool_calls = response.tool_calls
            agent.partial.extra["status"] = "complete"
            statuses = agent.partial.extra.setdefault(
                "tool_status", {call["id"]: "pending" for call in response.tool_calls}
            )
            if call_id is not None:
                statuses[call_id] = status
            agent.tool_response = response
            self._changed()

        def settle_partial(message) -> None:
            message.extra["llm_message_id"] = agent.partial.extra["llm_message_id"]
            if statuses := agent.partial.extra.get("tool_status"):
                for call_id, status in statuses.items():
                    if status in {"pending", "running"}:
                        statuses[call_id] = (
                            "error" if agent.status == "error" else "stopped"
                        )
                message.tool_calls = agent.partial.tool_calls
                message.extra["tool_status"] = statuses
            agent.partial = None
            agent.tool_response = None

        async def result(step: AgentStepResult) -> None:
            if step.assistant_message is not None and agent.partial is not None:
                settle_partial(step.assistant_message)
            agent.step = step
            self._changed()
            if step.assistant_message is not None and step.assistant_message.content:
                agent.result = step.assistant_message.content
            if step.err:
                agent.error = step.err
            response = step.llm_response
            if response is not None:
                try:
                    await self.session_manager.db.add_telemetry_llm_usage(
                        timestamp=int(time.time()),
                        model=step.model.model_name,
                        source="subagent",
                        input_tokens=response.input_tokens or 0,
                        output_tokens=response.output_tokens or 0,
                        cached_tokens=response.cached_tokens,
                        response_time_ms=int((response.time_consumed or 0) * 1000),
                        success=step.state != "error",
                    )
                except Exception:
                    logger.exception(
                        "Unable to record subagent usage for %s",
                        agent.session.internal_id,
                    )

        async def finish(
            context: SubAgentExecutionContext, error: BaseException | None
        ) -> None:
            if error is not None:
                agent.status = (
                    "interrupted"
                    if isinstance(error, asyncio.CancelledError)
                    else "error"
                )
                agent.error = str(error) or type(error).__name__
            elif agent.executor.state == "stopping" or (
                agent.step and agent.step.state == "stopped"
            ):
                agent.status = "stopped"
            elif agent.step and agent.step.state == "error":
                agent.status = "error"
            else:
                agent.status = "done"
            if agent.partial is not None:
                calls = {call["id"] for call in agent.partial.tool_calls or []}
                committed = next(
                    (
                        message
                        for message in reversed(
                            context.new_messages[agent.tool_message_start :]
                        )
                        if message.role == "assistant"
                        and calls.intersection(
                            call["id"] for call in message.tool_calls or []
                        )
                    ),
                    None,
                )
                if committed is not None:
                    settle_partial(committed)
                else:
                    partial = agent.partial
                    tool_results = (
                        agent.executor._build_tool_messages(
                            agent.tool_response.tool_results
                        )
                        if agent.tool_response is not None
                        else []
                    )
                    partial.extra["status"] = (
                        "error" if agent.status == "error" else "stopped"
                    )
                    settle_partial(partial)
                    context.append_messages(partial, *tool_results)
            for message in context.new_messages:
                agent.pending.pop(message.extra.get("llm_message_id"), None)
            metadata = dict(agent.session.data["subagent"])
            metadata.update(
                status=agent.status,
                result=agent.result,
                error=agent.error,
                turn=agent.turn,
                step_index=max(
                    agent.partial_step, agent.step.step_index if agent.step else 0
                ),
                resolved_tools=[tool.name for tool in selected_tools().tools],
                updated_at=int(time.time()),
            )
            saved = await self.session_manager.update_memory(
                agent.session.sid,
                list(context.new_messages),
                metadata={"subagent": metadata},
                require_existing=True,
                truncate=False,
            )
            if saved:
                await self._archive(agent, context)
            agent.session.data["subagent"] = metadata
            self._changed()
            if error is not None and not isinstance(error, asyncio.CancelledError):
                logger.error(
                    "Subagent %s failed",
                    agent.session.internal_id,
                    exc_info=(type(error), error, error.__traceback__),
                )
            if saved and not self._closing and agent.status != "interrupted":
                current = await self.session_manager.get_session(
                    agent.session.sid, include_content=False
                )
                notify = any(
                    message.role == "user"
                    and isinstance(origin := message.extra.get("subagent_input"), dict)
                    and origin.get("source") == "agent"
                    for message in context.new_messages
                )
                target = (
                    current.parent_id
                    or current.data.get("subagent", {}).get("scope_id")
                    if current is not None
                    else None
                )
                if notify and target is not None:
                    try:
                        await self.event_bus.publish(
                            KiraCustomEvent(
                                event_name=SUBAGENT_COMPLETED_EVENT,
                                source_plugin="subagents",
                                payload=self._info(current, agent),
                                timestamp=int(time.time()),
                            )
                        )
                    except Exception:
                        logger.exception(
                            "Unable to publish subagent completion for %s",
                            agent.session.internal_id,
                        )

        agent.executor = SubAgentExecutor(
            models,
            context=ctx,
            request=request,
            config=agent.config.execution,
            hooks=SubAgentExecutionHooks(
                config=agent.config,
                persona_manager=self.persona_manager,
                skills_manager=self.skills_manager,
            ),
            semaphore=self._semaphore_for(agent.session.parent_id),
            on_turn_start=begin,
            on_turn_end=finish,
            on_result=result,
            on_delta=delta if scope.sid == "webchat:dm:admin" else None,
            on_tool_update=tool_updated if scope.sid == "webchat:dm:admin" else None,
        )

    async def _archive(self, agent: _Agent, context: SubAgentExecutionContext) -> None:
        """Record visible inputs and outputs using the existing history service."""
        for message in context.new_messages:
            if message.role not in {"user", "assistant"} or not message.content:
                continue
            try:
                content = message.content
                elements = []
                if "attachments" in message.extra:
                    chain = await asyncio.to_thread(
                        _deserialize_message_chain, message.extra["attachments"]
                    )
                    elements.extend(chain)
                    if message.extra.get("display_text"):
                        elements.insert(0, Text(message.extra["display_text"]))
                elif isinstance(content, str):
                    elements.append(Text(content))
                else:
                    parts = [content] if isinstance(content, dict) else content
                    for part in parts:
                        if part.get("type") == "text":
                            elements.append(Text(part.get("text", "")))
                        elif part.get("type") == "image_url":
                            elements.append(Image(image=part["image_url"]["url"]))
                        elif part.get("type") == MEDIA_REF_TYPE:
                            elements.append(
                                Image(image=str(get_data_path() / part["path"]))
                            )
                        else:
                            elements.append(Text(json.dumps(part, ensure_ascii=False)))
                chain = MessageChain(elements)
                identity = message.to_memory_dict()["_extra"]["llm_message_id"]
                if message.role == "user":
                    record = await self.message_history.record_incoming(
                        KiraIMMessage(
                            message_id=identity,
                            self_id=agent.session.internal_id,
                            chain=chain,
                            timestamp=int(time.time()),
                            sender=User(
                                context.event.session.internal_id or "system",
                                "Delegating agent",
                            ),
                        ),
                        agent.session.sid,
                        "subagent",
                    )
                    await self.message_history.link_incoming_messages(
                        agent.session.sid, identity, [record]
                    )
                else:
                    record = await self.message_history.record_outgoing(
                        agent.session.sid,
                        chain,
                        platform="subagent",
                        self_id=agent.session.internal_id,
                        llm_message_id=identity,
                        sender_name=agent.session.session_title,
                    )
                    await self.message_history.finish_outgoing(record, status="sent")
            except Exception:
                logger.exception(
                    "Unable to archive subagent message for %s",
                    agent.session.internal_id,
                )

    async def _session(
        self, target: str | Session, caller_id: str | None = None
    ) -> Session:
        if isinstance(target, Session):
            target = target.internal_id or target.sid
        session = await self.session_manager.resolve_session(target)
        if session.kind != "subagent" or session.internal_id is None:
            raise ValueError("Target is not a stored subagent session")
        if not isinstance(session.data.get("subagent", {}), dict):
            raise TypeError("Subagent session metadata must be an object")
        if not self._can_manage(session, caller_id):
            raise PermissionError("Subagent does not belong to the calling session")
        return session

    @staticmethod
    def _can_manage(session: Session, caller_id: str | None) -> bool:
        return caller_id is None or caller_id in {
            session.parent_id,
            session.data.get("subagent", {}).get("scope_id"),
        }

    @staticmethod
    def _info(session: Session, agent: _Agent | None = None) -> dict:
        state = session.data.get("subagent", {})
        return {
            "id": session.internal_id,
            "sid": session.sid,
            "kind": session.kind,
            "parent_id": session.parent_id,
            "title": session.session_title,
            "permission_sid": state.get("scope_sid"),
            "status": agent.status if agent else state.get("status", "done"),
            "step_index": max(
                agent.partial_step, agent.step.step_index if agent.step else 0
            )
            if agent
            else state.get("step_index", 0),
            "turn": agent.turn if agent else state.get("turn", 0),
            "result": agent.result if agent else state.get("result", ""),
            "error": agent.error if agent else state.get("error", ""),
        }

    async def get(self, target: str | Session, *, caller_id: str | None = None) -> dict:
        session = await self._session(target, caller_id)
        return self._info(session, self._agents.get(session.internal_id))

    async def _manageable_sessions(self, caller_id: str | None) -> Iterator[Session]:
        sessions = await self.session_manager.get_sessions(
            kind="subagent", include_content=False
        )
        return (
            session
            for session in sessions
            if isinstance(session.data, dict)
            and isinstance(session.data.get("subagent", {}), dict)
            and self._can_manage(session, caller_id)
        )

    async def has_manageable_agents(self, caller_id: str) -> bool:
        sessions = await self._manageable_sessions(caller_id)
        return next(sessions, None) is not None

    async def list_agents(self, *, caller_id: str | None = None) -> list[dict]:
        sessions = await self._manageable_sessions(caller_id)
        return [
            self._info(session, self._agents.get(session.internal_id))
            for session in sessions
        ]

    async def conversation(self, target: str, *, caller_id: str) -> dict:
        session = await self._session(target, caller_id)
        agent = self._agents.get(session.internal_id)
        messages = [OpenAIMessage(**item) for item in session.flatten_content()]
        if agent is not None:
            messages.extend(agent.executor.context.new_messages)
            if agent.partial is not None:
                messages.append(agent.partial)
                if agent.tool_response is not None:
                    messages.extend(
                        OpenAIMessage(**item)
                        for item in agent.tool_response.tool_results
                    )
            included = {message.extra.get("llm_message_id") for message in messages}
            messages.extend(
                message
                for identity, message in agent.pending.items()
                if identity not in included
            )
        visible = {}
        for message in messages:
            if message.role not in {"user", "assistant", "tool"}:
                continue
            if (
                not message.content
                and not message.reasoning_content
                and not message.tool_calls
                and message.role != "tool"
            ):
                continue
            value = message.to_memory_dict()
            identity = value["_extra"]["llm_message_id"]
            visible[identity] = value
        state = (agent.session if agent else session).data.get("subagent", {})
        return {
            **self._info(session, agent),
            "preset_id": state.get("preset_id"),
            "context_usage": state.get("context_usage"),
            "messages": list(visible.values()),
        }

    @staticmethod
    def _input_message(message, source: Literal["agent", "user"]) -> OpenAIMessage:
        if source not in {"agent", "user"}:
            raise ValueError("Unknown subagent input source")
        message = SubAgentExecutor._copy_user_message(message)
        message.extra["subagent_input"] = {"source": source}
        message.to_memory_dict()
        return message

    async def followup(
        self,
        target: str | Session,
        message: str | OpenAIMessage,
        *,
        caller_id: str | None = None,
        parent_tools: ToolSet | None = None,
        tools: ToolSet | None = None,
        steer: bool = False,
        source: Literal["agent", "user"] = "agent",
        source_event: KiraMessageBatchEvent | None = None,
    ) -> dict:
        async with self._creation_lock:
            return await self._followup(
                target,
                message,
                caller_id=caller_id,
                parent_tools=parent_tools,
                tools=tools,
                steer=steer,
                source=source,
                source_event=source_event,
            )

    async def _followup(
        self,
        target,
        message,
        *,
        caller_id,
        parent_tools,
        tools,
        steer,
        source,
        source_event,
    ) -> dict:
        if self._closing:
            raise RuntimeError("Subagent manager is shutting down")
        session = await self._session(target, caller_id)
        message = self._input_message(message, source)
        agent = self._agents.get(session.internal_id)
        if agent is None:
            self._reserve()
            state = session.data.get("subagent", {})
            config = self._restore_settings(state.get("settings", {}))
            if state.get("resolved_tools") and parent_tools is None and tools is None:
                raise ValueError("Resuming this agent requires an explicit tool set")
            scope_id = state.get("scope_id") or state.get("scope_sid")
            scope = (
                await self.session_manager.resolve_session(scope_id)
                if scope_id
                else session
            )
            agent = _Agent(
                session=session,
                config=config,
                parent_tools=self._copy_tools(parent_tools),
                custom_tools=self._copy_tools(
                    tools if tools is not None else parent_tools
                ),
                turn=state.get("turn", 0),
            )
            models = [] if state.get("preset_id") is not None else self._models(None)
            self._build_executor(agent, scope, models)
            self._agents[session.internal_id] = agent
        selection = replace(
            agent,
            parent_tools=self._copy_tools(parent_tools)
            if parent_tools is not None
            else agent.parent_tools,
            custom_tools=self._copy_tools(tools)
            if tools is not None
            else agent.custom_tools,
        )
        selected = self._tools(
            selection.config,
            selection.parent_tools,
            selection.custom_tools,
            session.data.get("subagent", {}).get("preset_id"),
        )
        agent.parent_tools = selection.parent_tools
        agent.custom_tools = selection.custom_tools
        agent.executor.request.tool_set = selected
        agent.executor.request.tool_choice = "auto" if selected.tools else "none"
        agent.executor.context.event.set_source_batch(source_event)
        agent.executor.semaphore = self._semaphore_for(session.parent_id)
        if steer and agent.executor.steer(message):
            self._changed()
            return self._info(session, agent)
        agent.error = ""
        task = agent.executor.queue(message)
        agent.pending[message.extra["llm_message_id"]] = message
        self._track(agent, task)
        if agent.executor.state != "running" or agent.status in {
            "done",
            "stopped",
            "error",
            "interrupted",
        }:
            agent.status = "queued"
        self._changed()
        return self._info(session, agent)

    async def delete_agent(self, agent_id: str, *, caller_id: str) -> None:
        session = await self._session(agent_id, caller_id)
        await self.session_manager.delete_session(session.sid)

    async def interrupt(
        self, target: str | Session, *, caller_id: str | None = None
    ) -> dict:
        session = await self._session(target, caller_id)
        agent = self._agents.get(session.internal_id)
        if agent is not None and agent.executor.abort():
            agent.status = "stopping"
            self._changed()
        return self._info(session, agent)

    async def wait(
        self,
        target: str | Session,
        *,
        timeout: float = 0,
        caller_id: str | None = None,
    ) -> dict:
        if (
            not isinstance(timeout, (int, float))
            or isinstance(timeout, bool)
            or not 0 <= timeout <= 30
        ):
            raise ValueError("Wait timeout must be between 0 and 30 seconds")
        session = await self._session(target, caller_id)
        agent = self._agents.get(session.internal_id)
        if timeout and agent and agent.task:
            await asyncio.wait({agent.task}, timeout=timeout)
        return await self.get(session, caller_id=caller_id)

    async def on_session_deleted(self, event) -> None:
        sid = event.payload["session"]
        async with self._creation_lock:
            agents = [
                agent for agent in self._agents.values() if agent.session.sid == sid
            ]
            for agent in agents:
                del self._agents[agent.session.internal_id]
        for agent in agents:
            agent.executor.abort()
            if agent.task is not None:
                if agent.status != "interrupted":
                    agent.status = "interrupted"
                    agent.task.cancel()
                await asyncio.gather(agent.task, return_exceptions=True)
        await self.presets.remove_session_from_scopes(sid)
        self._changed()

    async def shutdown(self, timeout: float = 5) -> None:
        async with self._creation_lock:
            self._closing = True
            agents = list(self._agents.values())
        tasks = []
        for agent in agents:
            agent.executor.abort()
            if agent.task is not None and not agent.task.done():
                tasks.append(agent.task)
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=timeout)
            for agent in agents:
                if agent.task in pending and agent.status != "interrupted":
                    agent.status = "interrupted"
                    agent.task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
