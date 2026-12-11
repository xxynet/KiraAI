import json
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
    LLMStreamChunk,
    ModelInfo,
    ModelType,
)
from core.provider.openai_compatible import (
    OpenAICompatibleLLMClient,
    extract_openai_usage,
    merge_stream_usage,
)
from core.provider.src.anthropic.model_clients import AnthropicCompatibleLLMClient
from core.provider.src.deepseek.model_clients import DeepSeekLLMClient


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
    assert extract_openai_usage(hybrid) == {
        "input_tokens": 1000,
        "output_tokens": 120,
        "cached_tokens": 640,
    }

    # Preserve genuine 0 cached tokens rather than turning into None
    zero_cache = {
        "prompt_tokens": 200,
        "completion_tokens": 30,
        "prompt_tokens_details": {"cached_tokens": 0},
    }
    assert extract_openai_usage(zero_cache) == {
        "input_tokens": 200,
        "output_tokens": 30,
        "cached_tokens": 0,
    }

    # Support Responses-style input_tokens / output_tokens and cache_read_input_tokens
    alt_fields = {
        "input_tokens": 500,
        "output_tokens": 45,
        "cache_read_input_tokens": 300,
    }
    assert extract_openai_usage(alt_fields) == {
        "input_tokens": 500,
        "output_tokens": 45,
        "cached_tokens": 300,
    }

    # MagicMock attributes must not be coerced to 1
    mock_usage = MagicMock()
    mock_usage.prompt_tokens = 42
    mock_usage.completion_tokens = 7
    assert extract_openai_usage(mock_usage) == {
        "input_tokens": 42,
        "output_tokens": 7,
        "cached_tokens": None,
    }


def test_merge_stream_usage_preserves_nonzero_counts():
    first = {"input_tokens": 1000, "output_tokens": 0, "cached_tokens": 800}
    second = {"input_tokens": 0, "output_tokens": 35, "cached_tokens": None}
    assert merge_stream_usage(first, second) == {
        "input_tokens": 1000,
        "output_tokens": 35,
        "cached_tokens": 800,
    }


@pytest.mark.asyncio
async def test_openai_stream_extracts_usage_from_final_choice_chunk(monkeypatch):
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

    chunks = [chunk async for chunk in client.chat_stream(LLMRequest())]
    assert len(chunks) == 2
    assert chunks[0].delta_text == "Hello "
    assert chunks[0].usage is None
    assert chunks[1].delta_text == "world"
    assert chunks[1].is_final is True
    assert chunks[1].finish_reason == "stop"
    assert chunks[1].usage == {
        "input_tokens": 1500,
        "output_tokens": 25,
        "cached_tokens": 1200,
    }


@pytest.mark.asyncio
async def test_openai_stream_merges_usage_across_choice_and_trailing_chunks(
    monkeypatch,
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

    chunks = [chunk async for chunk in client.chat_stream(LLMRequest())]
    assert chunks[-1].is_final is True
    assert chunks[-1].usage == {
        "input_tokens": 900,
        "output_tokens": 18,
        "cached_tokens": 700,
    }


@pytest.mark.asyncio
async def test_openai_stream_emits_usage_without_false_final_when_finish_reason_missing(
    monkeypatch,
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

    chunks = [chunk async for chunk in client.chat_stream(LLMRequest())]
    assert all(not chunk.is_final for chunk in chunks)
    assert chunks[-1].usage == {
        "input_tokens": 300,
        "output_tokens": 5,
        "cached_tokens": None,
    }


@pytest.mark.asyncio
async def test_deepseek_stream_extracts_usage_from_final_choice_chunk(monkeypatch):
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

    chunks = [chunk async for chunk in client.chat_stream(LLMRequest())]
    assert len(chunks) == 1
    assert chunks[0].delta_reasoning == "plan"
    assert chunks[0].delta_text == "answer"
    assert chunks[0].is_final is True
    assert chunks[0].usage == {
        "input_tokens": 2000,
        "output_tokens": 40,
        "cached_tokens": 1600,
    }


@pytest.mark.asyncio
async def test_anthropic_stream_merges_message_delta_input_and_cache_usage(monkeypatch):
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

    chunks = [
        chunk
        async for chunk in client.chat_stream(
            LLMRequest(messages=[{"role": "user", "content": "hi"}])
        )
    ]
    assert chunks[0].delta_text == "Hello"
    assert chunks[-1].is_final is True
    assert chunks[-1].finish_reason == "stop"
    assert chunks[-1].usage == {
        "input_tokens": 46500,
        "output_tokens": 88,
        "cached_tokens": 45000,
    }


@pytest.mark.asyncio
async def test_anthropic_stream_preserves_message_start_usage_when_delta_has_zeros_or_no_stop(
    monkeypatch,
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

    chunks = [
        chunk
        async for chunk in client.chat_stream(
            LLMRequest(messages=[{"role": "user", "content": "hi"}])
        )
    ]
    assert chunks[0].delta_text == "Done"
    assert chunks[-1].is_final is True
    assert chunks[-1].finish_reason == "stop"
    assert chunks[-1].usage == {
        "input_tokens": 1000,
        "output_tokens": 12,
        "cached_tokens": 850,
    }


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
            usage={"input_tokens": 500, "output_tokens": 0, "cached_tokens": 400},
        )
        yield LLMStreamChunk(
            usage={"input_tokens": None, "output_tokens": 15, "cached_tokens": 0}
        )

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
