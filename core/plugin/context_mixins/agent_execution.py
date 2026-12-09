from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from core.agent.base_agent_executor import (
    AgentStepResult,
    BaseAgentExecutionContext,
)
from core.agent.config import AgentExecutionConfig, ToolExecutionConfig
from core.agent.hooks import AgentExecutionHooks
from core.agent.main_agent_runs import MainAgentRuns
from core.agent.message import OpenAIMessage
from core.agent.tool import ToolSet
from core.agent.tool_executor import ToolExecutor
from core.chat import Session
from core.provider import (
    LLMModelClient,
    LLMRequest,
    LLMResponse,
)
from core.utils.tool_utils import BaseTool

from ..plugin_agent_executor import PluginAgentExecutor
from .model_client import ModelClientMixin


class AgentExecutionMixin(ModelClientMixin):
    _main_agent_runs: MainAgentRuns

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
