from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from time import perf_counter
from typing import TYPE_CHECKING

from core.persona.persona_manager import PersonaManager
from core.plugin.handlers import EventType, event_handler_reg
from core.provider import LLMModelClient, LLMRequest, LLMResponse
from core.utils.media_refs import session_media_scope

from .base_agent_executor import (
    AgentStepResult,
    AgentStreamDelta,
    BaseAgentExecutionContext,
    BaseAgentExecutor,
)
from .config import SubAgentConfig
from .hook_context import ToolCallContext
from .hooks import AgentExecutionHooks
from .im_tool_executor import IMToolExecutor
from .message import OpenAIMessage
from .skills_mgr import SkillsManager
from .subagent_event import SubAgentEvent
from .workspace import build_workspace_prompt

if TYPE_CHECKING:
    from .base_agent_executor import _AgentRunState


@dataclass(kw_only=True)
class SubAgentExecutionContext(BaseAgentExecutionContext):
    """Keep one child conversation while exposing its permission-scoped event."""

    event: SubAgentEvent


class SubAgentToolExecutor(IMToolExecutor):
    """Execute inherited tools with the subagent event and retain its context."""

    event: SubAgentEvent

    def __init__(self, context: SubAgentExecutionContext) -> None:
        super().__init__(context.event)
        self.context = context


class SubAgentExecutionHooks(AgentExecutionHooks[SubAgentExecutionContext]):
    """Run shared tool approvals without broadcasting IM response hooks."""

    def __init__(
        self,
        *,
        config: SubAgentConfig | None = None,
        persona_manager: PersonaManager | None = None,
        skills_manager: SkillsManager | None = None,
    ):
        self.config = config or SubAgentConfig()
        self.persona_manager = persona_manager
        self.skills_manager = skills_manager
        self._persona_message: OpenAIMessage | None = None
        self._request_system_message: OpenAIMessage | None = None

    async def on_llm_request(
        self, ctx: SubAgentExecutionContext, request: LLMRequest
    ) -> None:
        # Preserve interrupted calls in history, but send only answered calls to models.
        answered = set()
        for index in range(len(request.messages) - 1, -1, -1):
            message = request.messages[index]
            if message.role == "tool":
                answered.add(message.tool_call_id)
                continue
            if message.tool_calls and message.extra.get("tool_status"):
                calls = [
                    call for call in message.tool_calls if call.get("id") in answered
                ]
                if len(calls) != len(message.tool_calls):
                    request.messages[index] = message.model_copy(
                        update={"tool_calls": calls}
                    )
            answered.clear()

        if self.config.instruction_source in {"persona", "mixed"}:
            original = self._persona_message
            system = await self._refresh_persona(ctx)
        else:
            system = (
                ctx.messages[0]
                if ctx.messages and ctx.messages[0].role == "system"
                else None
            )
            original = system
        skills_prompt = self._skills_prompt(ctx.event.sid)
        if skills_prompt is not None:
            instruction = system.content if system is not None else None
            content = (
                f"{instruction}\n\n{skills_prompt}" if instruction else skills_prompt
            )
            system = OpenAIMessage(role="system", content=content)

        instruction = system.content if system is not None else ""
        system = OpenAIMessage(
            role="system",
            content="\n\n".join(
                filter(None, (instruction, build_workspace_prompt(ctx.event.sid)))
            ),
        )

        # Skills and workspace instructions belong to the current request only.
        if request.messages and (
            request.messages[0] is original
            or request.messages[0] is self._request_system_message
        ):
            request.messages.pop(0)
        if system is not None:
            request.messages.insert(0, system)
        self._request_system_message = system

    async def _refresh_persona(self, ctx: SubAgentExecutionContext) -> OpenAIMessage:
        if self.persona_manager is None:
            raise ValueError("Persona manager unavailable")
        persona = await self.persona_manager.get_persona(self.config.persona_id)
        if persona is None:
            raise ValueError(
                f"Subagent persona is unavailable: {self.config.persona_id or 'active'}"
            )
        content = persona.content or ""
        if self.config.instruction_source == "mixed" and self.config.instruction:
            content = "\n\n".join(filter(None, (content, self.config.instruction)))
        message = OpenAIMessage(
            role="system",
            content=content,
        )
        ctx.messages[:] = [
            item for item in ctx.messages if item is not self._persona_message
        ]
        ctx.messages.insert(0, message)
        self._persona_message = message
        return message

    def _skills_prompt(self, session_id: str) -> str | None:
        manager = self.skills_manager
        if manager is None:
            return None

        names = set(self.config.skill_names)
        mode = self.config.tool_mode
        skills = [
            skill
            for skill in manager.skills_info
            if skill.enabled
            and manager.is_skill_allowed(skill.name, session_id)
            and (mode != "exclude" or skill.name not in names)
            and (mode != "custom" or skill.name in names)
        ]
        return manager.build_skills_prompt(skills).to_string() if skills else None

    async def on_llm_response(
        self, ctx: SubAgentExecutionContext, response: LLMResponse
    ) -> bool:
        if response.status == "success" and ctx.current_model is not None:
            # Record the latest call before an interrupted tool can skip the step result.
            usage = response.usage
            ctx.event.agent_session.data["subagent"]["context_usage"] = {
                "used": usage.total_tokens if usage else None,
                "limit": ctx.current_model.metadata.limits.context,
            }
        return False

    async def on_tool_call(self, ctx: ToolCallContext) -> None:
        for handler in event_handler_reg.get_handlers(EventType.ON_TOOL_CALL):
            await handler.exec_handler(ctx)
            if ctx.result is not None:
                return


class SubAgentConcurrency:
    """Admit turns in arrival order using the current concurrency limit."""

    def __init__(self, get_limit: Callable[[], int]) -> None:
        self._get_limit = get_limit
        self._running = 0
        self._admission = asyncio.Lock()
        self._released = asyncio.Event()

    async def acquire(self) -> bool:
        async with self._admission:
            while self._running >= self._get_limit():
                self._released.clear()
                with contextlib.suppress(asyncio.TimeoutError):
                    # Only the first waiter needs to check for a higher limit.
                    await asyncio.wait_for(self._released.wait(), timeout=1)
            self._running += 1
        return True

    def release(self) -> None:
        self._running -= 1
        self._released.set()


class SubAgentExecutor(BaseAgentExecutor[SubAgentExecutionContext]):
    """Reuse the agent loop with bounded concurrency and per-turn persistence."""

    def __init__(
        self,
        model_group,
        *,
        context: SubAgentExecutionContext,
        semaphore: asyncio.Semaphore | SubAgentConcurrency,
        on_turn_end: Callable[
            [SubAgentExecutionContext, BaseException | None], Awaitable[None]
        ],
        on_turn_start: Callable[[], Awaitable[list[LLMModelClient] | None]],
        on_delta: Callable[[AgentStreamDelta], Awaitable[None]] | None = None,
        on_tool_update: Callable[[LLMResponse, str | None, str | None], Awaitable[None]]
        | None = None,
        **kwargs,
    ):
        super().__init__(
            model_group,
            context=context,
            hooks=kwargs.pop("hooks", None) or SubAgentExecutionHooks(),
            tool_executor=kwargs.pop("tool_executor", None)
            or SubAgentToolExecutor(context),
            **kwargs,
        )
        self.on_delta = on_delta
        self.on_tool_update = on_tool_update
        self.semaphore = semaphore
        self.on_turn_end = on_turn_end
        self.on_turn_start = on_turn_start
        context.event._on_stop = self.abort

    async def _execute_tools(
        self,
        ctx: SubAgentExecutionContext,
        response: LLMResponse,
        run_state: _AgentRunState,
    ) -> None:
        """Attach subagent presentation updates to the shared tool execution."""

        started: dict[str, float] = {}

        async def updated(call_id: str, status: str) -> None:
            if status == "running":
                started[call_id] = perf_counter()
            if self.on_tool_update is not None:
                await self.on_tool_update(response, call_id, status)

        if self.on_tool_update is not None:
            await self.on_tool_update(response, None, None)
        execution = asyncio.create_task(
            self.tool_executor.execute_tools(
                response,
                tool_set=run_state.request.tool_set,
                config=run_state.config.tool_config,
                on_tool_call=partial(self._await_tool_call_hook, ctx, run_state),
                on_tool_result=partial(self.hooks.on_tool_result, ctx),
                on_tool_update=updated,
                should_stop=run_state.abort_requested.is_set,
            )
        )
        stopped = asyncio.create_task(run_state.abort_requested.wait())
        cancelled = False
        try:
            done, _ = await asyncio.wait(
                {execution, stopped}, return_when=asyncio.FIRST_COMPLETED
            )
            if stopped in done and not execution.done():
                execution.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await execution
            else:
                await execution
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            execution.cancel()
            stopped.cancel()
            await asyncio.gather(execution, stopped, return_exceptions=True)
            if cancelled or run_state.abort_requested.is_set():
                answered = {item.get("tool_call_id") for item in response.tool_results}
                for call in response.tool_calls:
                    call_id = call["id"]
                    if call_id in answered:
                        continue
                    content = (
                        f"aborted by user after {perf_counter() - started[call_id]:.1f}s"
                        if call_id in started
                        else "aborted by user before execution"
                    )
                    response.tool_results.append(
                        {
                            "role": "tool",
                            "tool_call_id": call_id,
                            "name": call["function"]["name"],
                            "content": content,
                        }
                    )
                    await updated(call_id, "stopped")

    async def _run_background(
        self, ctx: SubAgentExecutionContext, run_state: _AgentRunState
    ) -> AgentStepResult | None:
        if self.on_delta is None:
            return await super()._run_background(ctx, run_state)
        run_state.streaming = True
        iterator = self._iterate_run(ctx, run_state)
        last_step = None
        try:
            async for item in iterator:
                if isinstance(item, AgentStreamDelta):
                    await self.on_delta(item)
                else:
                    last_step = item
                    if self.on_result is not None:
                        await self.on_result(item)
            return last_step
        finally:
            try:
                await iterator.aclose()
            finally:
                self._release_run(run_state)

    @staticmethod
    def _append_messages(
        ctx: SubAgentExecutionContext,
        run_state: _AgentRunState,
        *messages: OpenAIMessage,
    ) -> None:
        if (turn := ctx.event.extra.get("turn")) is not None:
            for message in messages:
                message.extra["subagent_turn"] = turn
        BaseAgentExecutor._append_messages(ctx, run_state, *messages)
        for message in messages:
            if message.role == "user":
                ctx.event.append_input(message)

    async def _run(
        self,
        ctx: SubAgentExecutionContext,
        run_state: _AgentRunState,
    ) -> AsyncIterator[AgentStreamDelta | AgentStepResult]:
        async with session_media_scope():
            error = None
            iterator = None
            semaphore = self.semaphore
            slot = asyncio.create_task(semaphore.acquire())
            stopped = asyncio.create_task(run_state.abort_requested.wait())
            try:
                done, _ = await asyncio.wait(
                    {slot, stopped}, return_when=asyncio.FIRST_COMPLETED
                )
                if slot not in done:
                    return
                slot.result()
                if run_state.abort_requested.is_set():
                    return
                ctx.event.begin_turn()
                models = await self.on_turn_start()
                if models is not None:
                    run_state.model_group = models
                ctx.event.model_group = run_state.model_group.copy()
                run_state.request.messages = ctx.messages.copy()
                iterator = super()._run(ctx, run_state)
                async for step in iterator:
                    yield step
            except BaseException as exc:
                error = exc
                if self.on_delta is not None:
                    self._apply_steering(ctx, run_state)
                raise
            finally:
                for pending in (slot, stopped):
                    if not pending.done():
                        pending.cancel()
                await asyncio.gather(slot, stopped, return_exceptions=True)
                if not slot.cancelled() and slot.exception() is None and slot.result():
                    semaphore.release()
                if iterator is not None:
                    await iterator.aclose()
                task = asyncio.create_task(self.on_turn_end(ctx, error))
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    await task
                    raise
