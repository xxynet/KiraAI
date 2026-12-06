import asyncio
from unittest.mock import AsyncMock

import pytest

from core.agent.base_agent_executor import (
    AgentStepResult,
    AgentStreamDelta,
    BaseAgentExecutionContext,
    BaseAgentExecutor,
)
from core.agent.config import AgentExecutionConfig
from core.agent.hooks import AgentExecutionHooks
from core.agent.message import OpenAIMessage
from core.agent.tool import ToolSet
from core.provider import LLMModelClient, LLMRequest, LLMResponse, LLMStreamChunk, ModelInfo, ModelType, ProviderAPIError
from tests.test_base_agent_executor import ProbeTool


def model(name="test"):
    client = LLMModelClient(ModelInfo(
        model_type=ModelType.LLM, model_id=name, model_name=name,
        provider_id="test", provider_name="test",
    ))
    client.chat = AsyncMock(side_effect=AssertionError("non-streaming call"))
    return client


def executor(client, **kwargs):
    return BaseAgentExecutor(
        [client], context=BaseAgentExecutionContext(messages=[OpenAIMessage(role="user", content="hello")]),
        **kwargs,
    )


@pytest.mark.anyio
async def test_stream_yields_deltas_before_history_and_collects_trailing_usage():
    client = model()
    closed = []
    response_hook = AsyncMock(return_value=False)
    hooks = AgentExecutionHooks()
    hooks.on_llm_response = response_hook

    async def stream(request):
        try:
            yield LLMStreamChunk(delta_reasoning="think ")
            yield LLMStreamChunk(delta_text="hello", delta_reasoning="more")
            yield LLMStreamChunk(delta_text=" world", is_final=True, finish_reason="stop")
            yield LLMStreamChunk(usage={"input_tokens": 12, "output_tokens": 4, "cached_tokens": 2})
        finally:
            closed.append(True)

    client.chat_stream = stream
    runner = executor(client, hooks=hooks)
    iterator = runner.run_stream()
    first = await anext(iterator)
    assert isinstance(first, AgentStreamDelta)
    assert first.chunk.delta_reasoning == "think "
    assert first.model is client.model and first.step_index == 1
    assert len(runner.context.messages) == 1
    response_hook.assert_not_awaited()
    events = [event async for event in iterator]
    step = events[-1]
    assert isinstance(step, AgentStepResult) and step.is_final
    response = step.llm_response
    assert response.text_response == "hello world"
    assert response.reasoning_content == "think more"
    assert (response.input_tokens, response.output_tokens, response.cached_tokens) == (12, 4, 2)
    assert response.time_consumed >= 0
    assert response_hook.await_count == 1
    assert runner.context.messages[-1].content == "hello world"
    assert closed == [True]
    client.chat.assert_not_awaited()


@pytest.mark.anyio
async def test_stream_reassembles_interleaved_tool_arguments_before_execution():
    client = model()
    calls = []

    async def stream(request):
        calls.append(request)
        if len(calls) == 1:
            yield LLMStreamChunk(tool_calls_delta=[
                {"index": 1, "id": "second", "function": {"name": "probe", "arguments": '{"value":"'}},
                {"index": 0, "id": "first", "function": {"name": "pro", "arguments": '{"value":'}},
            ])
            yield LLMStreamChunk(tool_calls_delta=[
                {"index": 0, "function": {"name": "be", "arguments": '"one"}'}},
                {"index": 1, "function": {"arguments": 'two"}'}},
            ], is_final=True, finish_reason="tool_calls")
        else:
            yield LLMStreamChunk(delta_text="done", is_final=True)

    client.chat_stream = stream
    runner = executor(client, request=LLMRequest(tool_set=ToolSet([ProbeTool()])))
    events = [event async for event in runner.run_stream()]
    steps = [event for event in events if isinstance(event, AgentStepResult)]
    assert len(steps) == 2
    assert [tool["id"] for tool in steps[0].llm_response.tool_calls] == ["first", "second"]
    assert [tool["content"] for tool in steps[0].llm_response.tool_results] == ["result: one", "result: two"]
    assert [event.step_index for event in events if isinstance(event, AgentStreamDelta)] == [1, 1, 2]
    assert steps[-1].assistant_message.content == "done"


@pytest.mark.anyio
@pytest.mark.parametrize("incomplete", [False, True])
async def test_stream_failover_discards_failed_attempt_and_closes_provider(incomplete):
    primary, fallback = model("primary"), model("fallback")
    closed = []

    async def broken(request):
        try:
            yield LLMStreamChunk(delta_text="discard", tool_calls_delta=[{"index": 0, "function": {"name": "bad"}}])
            if not incomplete:
                raise ProviderAPIError("connection lost")
        finally:
            closed.append(True)

    async def good(request):
        yield LLMStreamChunk(delta_text="good", is_final=True)

    primary.chat_stream, fallback.chat_stream = broken, good
    runner = BaseAgentExecutor([primary, fallback], context=BaseAgentExecutionContext())
    events = [event async for event in runner.run_stream()]
    assert [event.model.model_name for event in events if isinstance(event, AgentStreamDelta)] == ["primary", "fallback"]
    assert events[-1].llm_response.text_response == "good"
    assert events[-1].llm_response.tool_calls == []
    assert runner.context.messages[-1].content == "good"
    assert closed == [True]


@pytest.mark.anyio
@pytest.mark.parametrize("stop", ["abort", "close", "cancel"])
async def test_stream_stop_closes_provider_without_committing_partial_output(stop):
    client = model()
    closed, waiting = asyncio.Event(), asyncio.Event()

    async def stream(request):
        try:
            yield LLMStreamChunk(delta_text="partial")
            waiting.set()
            await asyncio.Event().wait()
        finally:
            closed.set()

    client.chat_stream = stream
    runner = executor(client)
    iterator = runner.run_stream()
    assert isinstance(await anext(iterator), AgentStreamDelta)
    if stop == "abort":
        assert runner.abort()
        events = [event async for event in iterator]
        assert len(events) == 1 and events[0].state == "stopped"
    elif stop == "close":
        await iterator.aclose()
    else:
        task = asyncio.create_task(anext(iterator))
        await asyncio.wait_for(waiting.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert closed.is_set()
    assert len(runner.context.messages) == 1
    assert runner.state == "done"


@pytest.mark.anyio
async def test_queued_followup_keeps_streaming_mode():
    client = model()
    count = 0

    async def stream(request):
        nonlocal count
        count += 1
        yield LLMStreamChunk(delta_text=f"turn {count}", is_final=True)

    client.chat_stream = stream
    runner = executor(client)
    events = []
    async for event in runner.run_stream():
        events.append(event)
        if isinstance(event, AgentStreamDelta) and count == 1:
            runner.queue("followup")
    assert count == 2
    assert [event.assistant_message.content for event in events if isinstance(event, AgentStepResult)] == ["turn 1", "turn 2"]


@pytest.mark.anyio
@pytest.mark.parametrize("status", ["success", "error"])
async def test_stream_uses_existing_nonstreaming_provider_fallback(status):
    client = model()
    response = LLMResponse("result", status=status, output_tokens=7, time_consumed=1.5)
    client.chat = AsyncMock(return_value=response)
    runner = executor(client)
    events = [event async for event in runner.run_stream()]
    assert isinstance(events[0], AgentStreamDelta)
    assert events[-1].llm_response is response
    assert events[-1].state == status
    client.chat.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("driver", ["run", "start"])
async def test_default_drivers_do_not_call_streaming_api(driver):
    client = model()
    client.chat = AsyncMock(return_value=LLMResponse("ordinary"))
    client.chat_stream = lambda request: (_ for _ in ()).throw(AssertionError("streaming call"))
    runner = executor(client)
    if driver == "run":
        steps = [step async for step in runner.run()]
        assert len(steps) == 1
    else:
        await runner.start()
    client.chat.assert_awaited_once()


@pytest.mark.anyio
async def test_single_chunk_fallback_executes_complete_unindexed_tool_calls():
    client = model()
    client.chat = AsyncMock(side_effect=[
        LLMResponse("", tool_calls=[{
            "id": "call", "type": "function",
            "function": {"name": "probe", "arguments": '{"value":"fallback"}'},
        }]),
        LLMResponse("done"),
    ])
    runner = executor(client, request=LLMRequest(tool_set=ToolSet([ProbeTool()])))
    events = [event async for event in runner.run_stream()]
    steps = [event for event in events if isinstance(event, AgentStepResult)]
    assert steps[0].llm_response.tool_results[0]["content"] == "result: fallback"
    assert steps[-1].assistant_message.content == "done"


@pytest.mark.anyio
async def test_subagent_stream_uses_shared_loop_and_releases_concurrency():
    from unittest.mock import Mock
    from core.agent.subagent_executor import SubAgentConcurrency, SubAgentExecutionContext, SubAgentExecutor

    client = model()

    async def stream(request):
        yield LLMStreamChunk(delta_text="child", is_final=True)

    client.chat_stream = stream
    finished = AsyncMock()
    semaphore = SubAgentConcurrency(lambda: 1)
    context = SubAgentExecutionContext(event=Mock(), messages=[])
    runner = SubAgentExecutor(
        [client], context=context, hooks=AgentExecutionHooks(),
        semaphore=semaphore, on_turn_start=AsyncMock(return_value=None), on_turn_end=finished,
    )
    events = [event async for event in runner.run_stream()]
    assert isinstance(events[0], AgentStreamDelta)
    assert events[-1].assistant_message.content == "child"
    finished.assert_awaited_once_with(context, None)
    assert semaphore._running == 0


@pytest.mark.anyio
async def test_stream_programming_errors_propagate_without_failover():
    primary, fallback = model("primary"), model("fallback")
    closed = []

    async def broken(request):
        try:
            yield LLMStreamChunk(delta_text="partial")
            raise ValueError("bad delta")
        finally:
            closed.append(True)

    primary.chat_stream = broken
    runner = BaseAgentExecutor([primary, fallback], context=BaseAgentExecutionContext())
    with pytest.raises(ValueError, match="bad delta"):
        async for _ in runner.run_stream():
            pass
    assert closed == [True]
    assert runner.context.messages == []
    assert runner.state == "done"
    fallback.chat.assert_not_awaited()
