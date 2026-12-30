from collections.abc import AsyncGenerator
from contextlib import aclosing

from openai import NOT_GIVEN, AsyncOpenAI, DefaultAsyncHttpxClient

from core.provider import ProviderAPIError
from core.provider.llm_model import LLMRequest, LLMResponse, LLMStreamChunk
from core.provider.openai_compatible import proxy_url
from core.provider.openai_responses import OpenAICompatibleResponsesClient

from .oauth import RESOURCE, access_token
from .request_options import model_headers


class ChatGPTLLMClient(OpenAICompatibleResponsesClient):
    """ChatGPT plan inference requires stateless, streamed Responses requests."""

    async def initialize(self) -> None:
        config = self.model.provider_config
        proxy = proxy_url(config)
        self.client = AsyncOpenAI(
            api_key=await access_token(config),
            default_headers=model_headers(config),
            http_client=DefaultAsyncHttpxClient(proxy=proxy) if proxy else None,
            base_url=RESOURCE,
            max_retries=0,
        )

    def _responses_kwargs(self, request: LLMRequest, **kwargs) -> dict:
        params = super()._responses_kwargs(request, **kwargs)
        allowed = {
            "model",
            "input",
            "tools",
            "tool_choice",
            "include",
            "reasoning",
            "instructions",
            "timeout",
            "text",
            "parallel_tool_calls",
        }
        params = {
            k: v for k, v in params.items() if k in allowed and v is not NOT_GIVEN
        }
        params.update(stream=True, store=False)
        for item in params["input"]:
            if item.get("role") == "system":
                item["role"] = "developer"
            if item.get("type") == "function_call":
                item["namespace"] = "kiraai"
        if params.get("tools"):
            if any(tool["type"] != "function" for tool in params["tools"]):
                raise ProviderAPIError("ChatGPT supports only KiraAI function tools")
            params["tools"] = [
                {
                    "type": "namespace",
                    "name": "kiraai",
                    "description": "KiraAI tools",
                    "tools": params["tools"],
                }
            ]
        return params

    async def chat_stream(
        self, request: LLMRequest, **kwargs
    ) -> AsyncGenerator[LLMStreamChunk, None]:
        # Already-open streams keep the headers sent when their request started.
        self.client.api_key = await access_token(self.model.provider_config)
        async with aclosing(super().chat_stream(request, **kwargs)) as stream:
            async for chunk in stream:
                yield chunk

    async def chat(self, request: LLMRequest, **kwargs) -> LLMResponse:
        async with aclosing(self.chat_stream(request, **kwargs)) as stream:
            async for chunk in stream:
                if chunk.is_final and chunk.response is not None:
                    return chunk.response
        raise ProviderAPIError("ChatGPT stream ended without a response")
