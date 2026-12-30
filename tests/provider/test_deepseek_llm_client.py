import httpx
import pytest
from openai import NOT_GIVEN, AsyncOpenAI

from core.provider import LLMRequest, ModelInfo, ModelType
from core.provider.src.deepseek.model_clients import DeepSeekLLMClient


def _make_llm_client(model_config: dict | None = None) -> DeepSeekLLMClient:
    return DeepSeekLLMClient(
        ModelInfo(
            model_type=ModelType.LLM,
            model_id="deepseek-chat",
            model_name="deepseek-chat",
            provider_id="deepseek",
            provider_name="DeepSeek",
            provider_config={"api_key": "test-key"},
            model_config=model_config if model_config is not None else {},
        )
    )


def test_deepseek_request_kwargs_forwards_configured_timeout():
    client = _make_llm_client({"timeout": 45})
    assert client._build_request_kwargs(LLMRequest())["timeout"] == 45
    assert client._build_request_kwargs(LLMRequest(), timeout=15)["timeout"] == 15
    assert _make_llm_client({})._build_request_kwargs(LLMRequest())["timeout"] is NOT_GIVEN
    assert _make_llm_client({"timeout": None})._build_request_kwargs(LLMRequest())["timeout"] is NOT_GIVEN


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_deepseek_chat_and_stream_apply_configured_timeout(start_client, monkeypatch, streaming):
    seen_timeouts: list[dict] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen_timeouts.append(request.extensions["timeout"])
        if streaming:
            sse = (
                'data: {"id":"cmpl-1","object":"chat.completion.chunk","created":0,'
                '"model":"deepseek-chat","choices":[{"index":0,"delta":{"content":"ok"},'
                '"finish_reason":"stop"}]}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, content=sse.encode(), headers={"Content-Type": "text/event-stream"})
        return httpx.Response(
            200,
            json={
                "id": "cmpl-1",
                "object": "chat.completion",
                "created": 0,
                "model": "deepseek-chat",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
            },
        )

    client = _make_llm_client({"timeout": 45})
    monkeypatch.setattr(
        client,
        "_build_client",
        lambda: AsyncOpenAI(
            api_key="test-key",
            base_url="https://api.deepseek.com",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
        ),
    )
    await start_client(client)

    for call_kwargs, expected in (({}, 45), ({"timeout": 15}, 15)):
        if streaming:
            chunks = [chunk async for chunk in client.chat_stream(LLMRequest(), **call_kwargs)]
            assert any(chunk.delta_text == "ok" for chunk in chunks)
        else:
            resp = await client.chat(LLMRequest(), **call_kwargs)
            assert resp.text_response == "ok"
        assert seen_timeouts[-1]["read"] == expected
