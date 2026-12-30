import json
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from anthropic import AsyncAnthropic, DefaultAsyncHttpxClient
from openai import AsyncOpenAI

from core.agent.base_agent_executor import (
    AgentStepResult,
    BaseAgentExecutionContext,
    BaseAgentExecutor,
)
from core.agent.message import OpenAIMessage
from core.provider import (
    LLMModelClient,
    LLMRequest,
    LLMResponse,
    LLMStreamChunk,
    ModelInfo,
    ModelType,
)
from core.provider.openai_compatible import (
    OpenAICompatibleLLMClient,
)
from core.provider.src.anthropic.model_clients import AnthropicCompatibleLLMClient
from core.provider.src.deepseek.model_clients import DeepSeekLLMClient
from core.provider.token_usage import (
    TokenUsage,
    extract_openai_usage,
)


def _make_openai_client() -> OpenAICompatibleLLMClient:
    return OpenAICompatibleLLMClient(
        ModelInfo(
            model_type=ModelType.LLM,
            model_id="gpt-test",
            model_name="gpt-test",
            provider_id="openai-compat",
            provider_name="OpenAI Compat",
            provider_config={
                "api_key": "test-key",
                "base_url": "https://api.example.com/v1",
            },
            model_config={},
        )
    )


def _make_deepseek_client() -> DeepSeekLLMClient:
    return DeepSeekLLMClient(
        ModelInfo(
            model_type=ModelType.LLM,
            model_id="deepseek-chat",
            model_name="deepseek-chat",
            provider_id="deepseek",
            provider_name="DeepSeek",
            provider_config={"api_key": "test-key"},
            model_config={},
        )
    )


def _make_anthropic_client() -> AnthropicCompatibleLLMClient:
    return AnthropicCompatibleLLMClient(
        ModelInfo(
            model_type=ModelType.LLM,
            model_id="claude-test",
            model_name="claude-test",
            provider_id="anthropic-compat",
            provider_name="Anthropic Compat",
            provider_config={
                "api_key": "test-key",
                "base_url": "https://api.example.com",
            },
            model_config={"max_tokens": 1024},
        )
    )


def _sse_response(
    events: list[dict], *, anthropic_style: bool = False
) -> httpx.Response:
    if anthropic_style:
        body = "".join(
            f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events
        )
    else:
        body = (
            "".join(f"data: {json.dumps(event)}\n\n" for event in events)
            + "data: [DONE]\n\n"
        )
    return httpx.Response(
        200,
        content=body.encode("utf-8"),
        headers={"content-type": "text/event-stream"},
    )


def test_extract_openai_usage_supports_gateway_variants_and_ignores_mocks():
    assert extract_openai_usage(None) is None

    # Prefer positive prompt_cache_hit_tokens over a placeholder 0 in prompt_tokens_details
    hybrid = SimpleNamespace(
        prompt_tokens=1000,
        completion_tokens=120,
        prompt_tokens_details=SimpleNamespace(cached_tokens=0),
        prompt_cache_hit_tokens=640,
    )
    assert extract_openai_usage(hybrid) == TokenUsage(1000, 120, 640)

    # Preserve genuine 0 cached tokens rather than turning into None
    zero_cache = {
        "prompt_tokens": 200,
        "completion_tokens": 30,
        "prompt_tokens_details": {"cached_tokens": 0},
    }
    assert extract_openai_usage(zero_cache) == TokenUsage(200, 30, 0)

    # Support Responses-style input_tokens / output_tokens and cache_read_input_tokens
    alt_fields = {
        "input_tokens": 500,
        "output_tokens": 45,
        "cache_read_input_tokens": 300,
    }
    assert extract_openai_usage(alt_fields) == TokenUsage(500, 45, 300)

    # MagicMock attributes must not be coerced to 1
    mock_usage = MagicMock()
    mock_usage.prompt_tokens = 42
    mock_usage.completion_tokens = 7
    assert extract_openai_usage(mock_usage) == TokenUsage(42, 7, None)


def test_response_usage_keeps_existing_fields_and_serialization():
    response = LLMResponse("ok", input_tokens=10, output_tokens=2, cached_tokens=0)
    assert response.usage == TokenUsage(10, 2, 0)
    response.input_tokens = 20
    assert response.usage == TokenUsage(20, 2, 0)
    response.usage = TokenUsage(30, 4, 12)
    data = asdict(response)
    assert "usage" not in data
    assert (data["input_tokens"], data["output_tokens"], data["cached_tokens"]) == (
        30,
        4,
        12,
    )
    response.usage = None
    assert response.usage is None
    assert (
        response.input_tokens
        is response.output_tokens
        is response.cached_tokens
        is None
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "usage", [None, TokenUsage(output_tokens=7), TokenUsage(input_tokens=0)]
)
async def test_default_stream_preserves_partial_usage(usage):
    client = _make_openai_client()
    response = LLMResponse("ok")
    response.usage = usage
    client.chat = AsyncMock(return_value=response)
    chunks = [chunk async for chunk in LLMModelClient.chat_stream(client, LLMRequest())]
    assert len(chunks) == 1
    assert chunks[0].usage == usage
    assert chunks[0].response is response


def test_token_usage_add_sums_independent_calls_without_mutating_operands():
    first = TokenUsage(100, 5, 80)
    second = TokenUsage(150, 20, 100)
    total = first
    total += second
    assert total == TokenUsage(250, 25, 180)
    assert total.total_tokens == 275
    assert first == TokenUsage(100, 5, 80)
    assert first.merge(second) == second


def test_token_usage_add_preserves_unknown_and_zero():
    partial = TokenUsage(input_tokens=0, output_tokens=10)
    assert TokenUsage() + partial == partial
    assert partial + TokenUsage() == partial
    assert not TokenUsage().has_counts
    assert TokenUsage(output_tokens=0).has_counts


def test_token_usage_merge_preserves_nonzero_counts():
    first = TokenUsage(1000, 0, 800)
    second = TokenUsage(0, 35, None)
    assert first.merge(second) == TokenUsage(1000, 35, 800)
    assert first == TokenUsage(1000, 0, 800)


def test_token_usage_preserves_unknown_counts_and_includes_cache_only_once():
    assert TokenUsage(input_tokens=100).total_tokens is None
    assert TokenUsage(0, 0).total_tokens == 0
    usage = TokenUsage(100, 20, 80)
    assert usage.total_tokens == 120
    assert TokenUsage.from_dict(usage.to_dict()) == usage
    assert TokenUsage.from_dict({"output_tokens": 0}) == TokenUsage(output_tokens=0)


@pytest.mark.asyncio
async def test_openai_stream_extracts_usage_from_final_choice_chunk(start_client, monkeypatch):
    """Gateways (OneAPI/NewAPI/Gemini-compat) often attach usage on the final
    choice chunk with finish_reason='stop' instead of a trailing empty-choices event.
    """
    events = [
        {
            "id": "cmpl-1",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "gpt-test",
            "choices": [
                {"index": 0, "delta": {"content": "Hello "}, "finish_reason": None}
            ],
        },
        {
            "id": "cmpl-1",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "gpt-test",
            "choices": [
                {"index": 0, "delta": {"content": "world"}, "finish_reason": "stop"}
            ],
            "usage": {
                "prompt_tokens": 1500,
                "completion_tokens": 25,
                "total_tokens": 1525,
                "prompt_tokens_details": {"cached_tokens": 1200},
            },
        },
    ]

    client = _make_openai_client()
    monkeypatch.setattr(
        client,
        "_build_client",
        lambda: AsyncOpenAI(
            api_key="test-key",
            base_url="https://api.example.com/v1",
            http_client=httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _req: _sse_response(events))
            ),
        ),
    )
    await start_client(client)

    chunks = [chunk async for chunk in client.chat_stream(LLMRequest())]
    assert len(chunks) == 2
    assert chunks[0].delta_text == "Hello "
    assert chunks[0].usage is None
    assert chunks[1].delta_text == "world"
    assert chunks[1].is_final is True
    assert chunks[1].finish_reason == "stop"
    assert chunks[1].usage == TokenUsage(1500, 25, 1200)


@pytest.mark.asyncio
async def test_openai_stream_merges_usage_across_choice_and_trailing_chunks(
    start_client, monkeypatch,
):
    events = [
        {
            "id": "cmpl-2",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "gpt-test",
            "choices": [
                {"index": 0, "delta": {"content": "ok"}, "finish_reason": "stop"}
            ],
            "usage": {
                "prompt_tokens": 900,
                "completion_tokens": 0,
                "prompt_cache_hit_tokens": 700,
            },
        },
        {
            "id": "cmpl-2",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "gpt-test",
            "choices": [],
            "usage": {
                "prompt_tokens": 0,
                "completion_tokens": 18,
            },
        },
    ]

    client = _make_openai_client()
    monkeypatch.setattr(
        client,
        "_build_client",
        lambda: AsyncOpenAI(
            api_key="test-key",
            base_url="https://api.example.com/v1",
            http_client=httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _req: _sse_response(events))
            ),
        ),
    )
    await start_client(client)

    chunks = [chunk async for chunk in client.chat_stream(LLMRequest())]
    assert chunks[-1].is_final is True
    assert chunks[-1].usage == TokenUsage(900, 18, 700)


@pytest.mark.asyncio
async def test_openai_stream_emits_usage_without_false_final_when_finish_reason_missing(
    start_client, monkeypatch,
):
    events = [
        {
            "id": "cmpl-3",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "gpt-test",
            "choices": [
                {"index": 0, "delta": {"content": "partial"}, "finish_reason": None}
            ],
            "usage": {"prompt_tokens": 300, "completion_tokens": 5},
        },
    ]

    client = _make_openai_client()
    monkeypatch.setattr(
        client,
        "_build_client",
        lambda: AsyncOpenAI(
            api_key="test-key",
            base_url="https://api.example.com/v1",
            http_client=httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _req: _sse_response(events))
            ),
        ),
    )
    await start_client(client)

    chunks = [chunk async for chunk in client.chat_stream(LLMRequest())]
    assert all(not chunk.is_final for chunk in chunks)
    assert chunks[-1].usage == TokenUsage(300, 5, None)


@pytest.mark.asyncio
async def test_deepseek_stream_extracts_usage_from_final_choice_chunk(start_client, monkeypatch):
    events = [
        {
            "id": "ds-1",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "deepseek-chat",
            "choices": [
                {
                    "index": 0,
                    "delta": {"reasoning_content": "plan", "content": "answer"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 2000,
                "completion_tokens": 40,
                "prompt_cache_hit_tokens": 1600,
            },
        }
    ]

    client = _make_deepseek_client()
    monkeypatch.setattr(
        client,
        "_build_client",
        lambda: AsyncOpenAI(
            api_key="test-key",
            base_url="https://api.deepseek.com",
            http_client=httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _req: _sse_response(events))
            ),
        ),
    )
    await start_client(client)

    chunks = [chunk async for chunk in client.chat_stream(LLMRequest())]
    assert len(chunks) == 1
    assert chunks[0].delta_reasoning == "plan"
    assert chunks[0].delta_text == "answer"
    assert chunks[0].is_final is True
    assert chunks[0].usage == TokenUsage(2000, 40, 1600)


@pytest.mark.asyncio
async def test_anthropic_stream_merges_message_delta_input_and_cache_usage(start_client, monkeypatch):
    """Gateways that emit placeholder 0s in message_start and report real
    input/cache counts in message_delta must not lose input or cached tokens.
    """
    events = [
        {
            "type": "message_start",
            "message": {
                "id": "msg-1",
                "type": "message",
                "role": "assistant",
                "model": "claude-test",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 0, "output_tokens": 0},
            },
        },
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "text", "text": ""},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "Hello"},
        },
        {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn"},
            "usage": {
                "input_tokens": 1200,
                "cache_creation_input_tokens": 300,
                "cache_read_input_tokens": 45000,
                "output_tokens": 88,
            },
        },
        {"type": "message_stop"},
    ]

    client = _make_anthropic_client()
    sdk_client = AsyncAnthropic(
        api_key="test-key",
        base_url="https://api.example.com",
        http_client=DefaultAsyncHttpxClient(
            transport=httpx.MockTransport(
                lambda _req: _sse_response(events, anthropic_style=True)
            )
        ),
    )
    monkeypatch.setattr(client, "_build_client", lambda: sdk_client)
    await start_client(client)

    chunks = [
        chunk
        async for chunk in client.chat_stream(
            LLMRequest(messages=[{"role": "user", "content": "hi"}])
        )
    ]
    assert chunks[0].delta_text == "Hello"
    assert chunks[-1].is_final is True
    assert chunks[-1].finish_reason == "stop"
    assert chunks[-1].usage == TokenUsage(46500, 88, 45000)


@pytest.mark.asyncio
async def test_anthropic_stream_preserves_message_start_usage_when_delta_has_zeros_or_no_stop(
    start_client, monkeypatch,
):
    """When message_start provides real input/cache usage and message_delta
    carries placeholder 0s (and gateway omits message_stop), preserve usage.
    """
    events = [
        {
            "type": "message_start",
            "message": {
                "id": "msg-2",
                "type": "message",
                "role": "assistant",
                "model": "claude-test",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {
                    "input_tokens": 100,
                    "cache_creation_input_tokens": 50,
                    "cache_read_input_tokens": 850,
                    "output_tokens": 1,
                },
            },
        },
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "text", "text": "Done"},
        },
        {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn"},
            "usage": {"input_tokens": 0, "output_tokens": 12},
        },
    ]

    client = _make_anthropic_client()
    sdk_client = AsyncAnthropic(
        api_key="test-key",
        base_url="https://api.example.com",
        http_client=DefaultAsyncHttpxClient(
            transport=httpx.MockTransport(
                lambda _req: _sse_response(events, anthropic_style=True)
            )
        ),
    )
    monkeypatch.setattr(client, "_build_client", lambda: sdk_client)
    await start_client(client)

    chunks = [
        chunk
        async for chunk in client.chat_stream(
            LLMRequest(messages=[{"role": "user", "content": "hi"}])
        )
    ]
    assert chunks[0].delta_text == "Done"
    assert chunks[-1].is_final is True
    assert chunks[-1].finish_reason == "stop"
    assert chunks[-1].usage == TokenUsage(1000, 12, 850)


@pytest.mark.asyncio
async def test_base_agent_executor_stream_merges_partial_usage_chunks():
    client = LLMModelClient(
        ModelInfo(
            model_type=ModelType.LLM,
            model_id="test",
            model_name="test",
            provider_id="test",
            provider_name="test",
        )
    )
    client.chat = AsyncMock(side_effect=AssertionError("non-streaming call"))

    async def stream(_request):
        yield LLMStreamChunk(
            delta_text="hi",
            is_final=True,
            finish_reason="stop",
            usage=TokenUsage(500, 0, 400),
        )
        yield LLMStreamChunk(usage=TokenUsage(None, 15, 0))

    client.chat_stream = stream
    runner = BaseAgentExecutor(
        [client],
        context=BaseAgentExecutionContext(
            messages=[OpenAIMessage(role="user", content="hello")]
        ),
    )
    events = [event async for event in runner.run_stream()]
    step = events[-1]
    assert isinstance(step, AgentStepResult)
    resp = step.llm_response
    assert (resp.input_tokens, resp.output_tokens, resp.cached_tokens) == (500, 15, 400)
