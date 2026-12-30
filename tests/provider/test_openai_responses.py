import json

import httpx
import pytest
from openai import AsyncOpenAI

from core.agent.base_agent_executor import (
    AgentStepResult,
    BaseAgentExecutionContext,
    BaseAgentExecutor,
)
from core.agent.message import OpenAIMessage, provider_message_dict
from core.agent.tool import ToolSet
from core.provider import LLMRequest, ModelInfo, ModelType, ProviderAPIError
from core.provider.openai_compatible import OpenAICompatibleLLMClient
from core.provider.openai_responses import OpenAICompatibleResponsesClient
from core.provider.src.openai.model_clients import OpenAILLMModelClient
from core.provider.src.openai.provider import OpenAIProvider
from tests.agent.test_base_agent_executor import ProbeTool


@pytest.fixture
def make_client():
    def create(config, handler, provider_config=None, *, client_type=None):
        model = ModelInfo(
            model_type=ModelType.LLM,
            model_id="test",
            model_name="test",
            provider_id="openai",
            provider_name="OpenAI",
            provider_config=provider_config or {},
            model_config=config,
        )
        client = (client_type or OpenAIProvider.models[ModelType.LLM])(model)
        client.client = AsyncOpenAI(
            api_key="test",
            base_url="https://example.org/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
            max_retries=0,
        )
        return client

    return create


@pytest.mark.parametrize(
    "client_type, endpoint, path",
    [
        (OpenAICompatibleLLMClient, "v1/responses", "/v1/chat/completions"),
        (OpenAICompatibleResponsesClient, "v1/chat", "/v1/responses"),
    ],
)
@pytest.mark.asyncio
async def test_standalone_clients_use_their_own_protocol(
    make_client, client_type, endpoint, path
):
    def handler(req):
        assert req.url.path == path
        body = RESPONSE if path == "/v1/responses" else {"choices": []}
        return httpx.Response(200, json=body)

    client = make_client({"endpoint": endpoint}, handler, client_type=client_type)
    try:
        await client.chat(LLMRequest(messages=[{"role": "user", "content": "ping"}]))
    finally:
        await client.terminate()


@pytest.mark.parametrize(
    "endpoint, protocol",
    [
        ("v1/chat", OpenAICompatibleLLMClient),
        ("v1/responses", OpenAICompatibleResponsesClient),
    ],
)
@pytest.mark.asyncio
async def test_aggregate_closes_selected_stream(
    make_client, monkeypatch, endpoint, protocol
):
    closed = False

    async def stream(self, request, **kwargs):
        nonlocal closed
        assert self.client is sdk
        try:
            yield "first"
        finally:
            closed = True

    monkeypatch.setattr(protocol, "chat_stream", stream)
    client = make_client({"endpoint": "inherit"}, None, {"endpoint": endpoint})
    sdk = client.client
    result = client.chat_stream(LLMRequest())
    try:
        assert await anext(result) == "first"
        await result.aclose()
        assert closed
    finally:
        await client.terminate()


@pytest.mark.asyncio
async def test_compatible_provider_can_customize_both_endpoints(make_client):
    class CustomClient(OpenAILLMModelClient):
        def _build_request_kwargs(self, request, **overrides):
            return super()._build_request_kwargs(request, temperature=0.25, **overrides)

    paths = []

    def handler(req):
        paths.append(req.url.path)
        assert json.loads(req.content)["temperature"] == 0.25
        if req.url.path == "/v1/responses":
            return httpx.Response(200, json=RESPONSE)
        return httpx.Response(200, json={"choices": []})

    client = make_client({}, handler, client_type=CustomClient)
    try:
        request = LLMRequest(messages=[{"role": "user", "content": "hi"}])
        await client.chat(request)
        client.model.provider_config["endpoint"] = "v1/responses"
        await client.chat(request)
        assert paths == ["/v1/chat/completions", "/v1/responses"]
    finally:
        await client.terminate()


@pytest.mark.parametrize(
    "provider, model, expected",
    [
        ({}, {"endpoint": "inherit"}, False),
        ({"endpoint": "v1/chat"}, {"endpoint": "inherit"}, False),
        ({"endpoint": "v1/responses"}, {}, True),
        ({"endpoint": "v1/responses"}, {"endpoint": "inherit"}, True),
        ({"endpoint": "v1/responses"}, {"endpoint": "v1/chat"}, False),
        ({"endpoint": "v1/chat"}, {"endpoint": "v1/responses"}, True),
    ],
)
@pytest.mark.asyncio
async def test_endpoint_priority(make_client, provider, model, expected):
    def handler(req):
        if expected:
            assert req.url.path == "/v1/responses"
            return httpx.Response(200, json=RESPONSE)
        assert req.url.path == "/v1/chat/completions"
        return httpx.Response(200, json={"choices": []})

    client = make_client(model, handler, provider)
    try:
        await client.chat(LLMRequest(messages=[{"role": "user", "content": "hi"}]))
    finally:
        await client.terminate()


@pytest.mark.asyncio
@pytest.mark.parametrize("config", [{}, {"endpoint": "v1/chat"}])
async def test_chat_endpoint(make_client, config):
    def handler(req):
        assert req.url.path == "/v1/chat/completions"
        assert json.loads(req.content)["messages"][0]["content"] == "ping"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "pong"}}]},
        )

    client = make_client(config, handler)
    try:
        result = await client.chat(
            LLMRequest(messages=[{"role": "user", "content": "ping"}])
        )
        assert result.text_response == "pong"
    finally:
        await client.terminate()


CALL = {
    "id": "call_1",
    "type": "function",
    "function": {"name": "lookup", "arguments": "{}"},
}


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("full_text", [False, True])
async def test_reasoning_tool_round_trip(make_client, streaming, full_text):
    requests = []
    reasoning = {
        "type": "reasoning",
        "id": "rs_1",
        "encrypted_content": "opaque-state",
        "summary": [{"type": "summary_text", "text": "summary"}],
    }
    if full_text:
        reasoning["content"] = [{"type": "reasoning_text", "text": "provider text"}]
    call = {
        "type": "function_call",
        "id": "fc_1",
        "name": "probe",
        "call_id": "call_1",
        "arguments": '{"value":"input"}',
    }

    def handler(req):
        requests.append(json.loads(req.content))
        output = [reasoning, call] if len(requests) == 1 else [RESPONSE["output"][1]]
        response = {"status": "completed", "output": output, "usage": RESPONSE["usage"]}
        if not streaming:
            return httpx.Response(200, json=response)
        event = {"type": "response.completed", "response": response}
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=f"data: {json.dumps(event)}\n\n",
        )

    client = make_client({"endpoint": "v1/responses"}, handler)
    try:
        runner = BaseAgentExecutor(
            [client],
            context=BaseAgentExecutionContext(
                messages=[OpenAIMessage(role="user", content="hi")]
            ),
            request=LLMRequest(tool_set=ToolSet([ProbeTool()])),
        )
        events = runner.run_stream() if streaming else runner.run()
        steps = [step async for step in events if isinstance(step, AgentStepResult)]
        assert len(requests) == len(steps) == 2
        assert requests[0]["include"] == ["reasoning.encrypted_content"]
        assert requests[0]["store"] is False
        assert requests[1]["input"][-3:] == [
            reasoning,
            {k: v for k, v in call.items() if k != "id"},
            {
                "type": "function_call_output",
                "call_id": "call_1",
                "output": "result: input",
            },
        ]
        saved = steps[0].assistant_message.to_memory_dict()
        assert saved["reasoning_content"] == (
            "provider text" if full_text else "summary"
        )
        assert saved["_extra"]["openai_responses"]["reasoning"] == [reasoning]
        assert "opaque-state" not in str(provider_message_dict(saved))
        replay = LLMRequest(messages=[saved])
        assert client._responses_kwargs(replay)["input"][0] == reasoning
        client.model.provider_id = "another-provider"
        assert "opaque-state" not in str(client._responses_kwargs(replay))
    finally:
        await client.terminate()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["reasoning_text", "reasoning_summary_text"])
async def test_stream_preserves_delta_only_reasoning(make_client, kind):
    def handler(req):
        body = json.loads(req.content)
        assert body["reasoning"]["summary"] == "auto"
        events = [
            {"type": f"response.{kind}.delta", "delta": "visible"},
            {"type": "response.output_text.delta", "delta": "answer"},
            {
                "type": "response.completed",
                "response": {
                    "status": "completed",
                    "output": [],
                    "usage": RESPONSE["usage"],
                },
            },
        ]
        data = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"}, content=data
        )

    client = make_client(
        {
            "endpoint": "v1/responses",
            "section_advanced": {"extra_body": {"reasoning": {"summary": "auto"}}},
        },
        handler,
    )
    try:
        runner = BaseAgentExecutor(
            [client],
            context=BaseAgentExecutionContext(
                messages=[OpenAIMessage(role="user", content="hi")]
            ),
        )
        steps = [
            event
            async for event in runner.run_stream()
            if isinstance(event, AgentStepResult)
        ]
        saved = steps[0].assistant_message.to_memory_dict()
        assert saved["reasoning_content"] == "visible"
        assert saved["content"] == "answer"
    finally:
        await client.terminate()


RESPONSE = {
    "status": "completed",
    "output": [
        {
            "type": "reasoning",
            "summary": [{"type": "summary_text", "text": "thinking"}],
        },
        {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "ok"}],
        },
        {
            "type": "function_call",
            "id": "fc_1",
            "call_id": "call_1",
            "name": "lookup",
            "arguments": "{}",
        },
    ],
    "usage": {
        "input_tokens": 10,
        "input_tokens_details": {"cached_tokens": 4},
        "output_tokens": 2,
    },
}


@pytest.mark.asyncio
async def test_responses_request_and_tool_history(make_client):
    def handler(req):
        assert req.url.path == "/v1/responses"
        body = json.loads(req.content)
        assert "messages" not in body and "max_tokens" not in body
        assert body["max_output_tokens"] == 80 and body["store"] is False
        assert body["reasoning"] == {"effort": "low"}
        assert body["temperature"] == 0.5 and body["custom"] == 1
        assert body["tools"] == [
            {"type": "function", "name": "lookup", "strict": False}
        ]
        assert body["input"] == [
            {"role": "system", "content": "system"},
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": "hi"},
                    {
                        "type": "input_image",
                        "image_url": "https://example.org/img",
                        "detail": "low",
                    },
                ],
            },
            {
                "type": "function_call",
                "call_id": "call_1",
                "name": "lookup",
                "arguments": "{}",
            },
            {"type": "function_call_output", "call_id": "call_1", "output": "done"},
        ]
        return httpx.Response(200, json=RESPONSE)

    client = make_client(
        {
            "endpoint": "v1/responses",
            "reasoning_effort": "low",
            "section_advanced": {"temperature": 0.5, "extra_body": {"custom": 1}},
        },
        handler,
    )
    request = LLMRequest(
        messages=[
            {"role": "system", "content": "system", "_extra": {"private": True}},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "hi"},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "https://example.org/img",
                            "detail": "low",
                        },
                    },
                ],
            },
            {"role": "assistant", "tool_calls": [CALL]},
            {"role": "tool", "tool_call_id": "call_1", "content": "done"},
        ],
        tool_choice="auto",
    )
    request.tools = [{"type": "function", "function": {"name": "lookup"}}]
    try:
        result = await client.chat(request, max_tokens=80)
        assert result.text_response == "ok" and result.reasoning_content == "thinking"
        assert result.tool_calls == [CALL]
        assert (result.input_tokens, result.cached_tokens, result.output_tokens) == (
            10,
            4,
            2,
        )
    finally:
        await client.terminate()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "end", ["response.completed", "response.failed", "response.incomplete", None]
)
async def test_responses_stream(make_client, end):
    def handler(req):
        body = json.loads(req.content)
        assert req.url.path == "/v1/responses" and body["stream"] is True
        assert "stream_options" not in body and "tools" not in body
        events = [
            {"type": "response.reasoning_summary_text.delta", "delta": "thinking"},
            {"type": "response.output_text.delta", "delta": "ok"},
        ]
        if end:
            events.append({"type": end, "response": RESPONSE})
        data = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"}, content=data
        )

    client = make_client({"endpoint": "v1/responses"}, handler)
    try:
        stream = client.chat_stream(
            LLMRequest(messages=[{"role": "user", "content": "hi"}])
        )
        if end != "response.completed":
            with pytest.raises(ProviderAPIError):
                _ = [chunk async for chunk in stream]
            return
        reasoning, text, final = [chunk async for chunk in stream]
        assert reasoning.delta_reasoning == "thinking" and text.delta_text == "ok"
        assert final.is_final and final.finish_reason == "tool_calls"
        assert final.tool_calls_delta == [CALL] and final.usage.cached_tokens == 4
    finally:
        await client.terminate()
