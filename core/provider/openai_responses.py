import json
import time
from collections.abc import AsyncGenerator
from contextlib import aclosing

from openai import NOT_GIVEN

from core.provider import ProviderAPIError
from core.provider.llm_model import LLMRequest, LLMResponse, LLMStreamChunk
from core.provider.openai_compatible import OpenAICompatibleLLMClient
from core.provider.token_usage import extract_openai_usage


def _content_part(part: dict) -> dict:
    if part["type"] == "text":
        return {"type": "input_text", "text": part["text"]}
    if part["type"] == "image_url":
        image = part["image_url"]
        if isinstance(image, str):
            image = {"url": image}
        return {
            "type": "input_image",
            "image_url": image["url"],
            "detail": image.get("detail", "auto"),
        }
    return part


def _response_input(messages: list[dict]) -> list[dict]:
    items = []
    for message in messages:
        role = message["role"]
        content = message.get("content")
        if isinstance(content, list):
            content = [_content_part(part) for part in content]
        elif not isinstance(content, str):
            content = (
                json.dumps(content, ensure_ascii=False) if content is not None else ""
            )
        if role == "tool":
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": message["tool_call_id"],
                    "output": content,
                }
            )
            continue
        calls = message.get("tool_calls") or []
        if content or not calls:
            items.append({"role": role, "content": content})
        for call in calls:
            function = call["function"]
            items.append(
                {
                    "type": "function_call",
                    "call_id": call["id"],
                    "name": function["name"],
                    "arguments": function["arguments"],
                }
            )
    return items


def _parse_response(response) -> LLMResponse:
    if getattr(response, "status", None) != "completed" or not isinstance(
        getattr(response, "output", None), list
    ):
        raise ProviderAPIError(f"Invalid or unfinished OpenAI response: {response!r}")
    result = LLMResponse("")
    result.usage = extract_openai_usage(response.usage)
    for item in response.output:
        if item.type == "message":
            for part in item.content:
                if part.type == "output_text":
                    result.text_response += part.text
                elif part.type == "refusal":
                    result.text_response += part.refusal
        elif item.type == "reasoning":
            result.reasoning_content += "".join(s.text for s in item.summary)
        elif item.type == "function_call":
            result.tool_calls.append(
                {
                    "id": item.call_id,
                    "type": "function",
                    "function": {"name": item.name, "arguments": item.arguments},
                }
            )
    return result


class OpenAICompatibleResponsesClient(OpenAICompatibleLLMClient):
    """Opt in to Chat Completions and Responses with provider and model endpoint settings.

    Set endpoint to v1/responses on the provider or model. Models with no
    endpoint or with inherit use the provider setting, defaulting to v1/chat.
    """

    @property
    def _use_responses(self) -> bool:
        endpoint = (self.model.model_config or {}).get("endpoint")
        if not endpoint or endpoint == "inherit":
            endpoint = (self.model.provider_config or {}).get("endpoint", "v1/chat")
        return endpoint == "v1/responses"

    def _responses_kwargs(self, request: LLMRequest, **kwargs) -> dict:
        params = self._build_request_kwargs(request, **kwargs)
        params["input"] = _response_input(params.pop("messages"))
        params.setdefault("store", False)
        if params["tools"] is not NOT_GIVEN:
            params["tools"] = [
                {"type": "function", "strict": False, **tool["function"]}
                if tool["type"] == "function"
                else tool
                for tool in params["tools"]
            ]
            if params["tool_choice"] is NOT_GIVEN:
                params["tool_choice"] = request.tool_choice
        if "reasoning_effort" in params:
            effort = params.pop("reasoning_effort")
            params["reasoning"] = {"effort": effort, **(params.get("reasoning") or {})}
        for key in ("max_completion_tokens", "max_tokens"):
            if key in params:
                params.setdefault("max_output_tokens", params.pop(key))
        return params

    async def chat(self, request: LLMRequest, **kwargs) -> LLMResponse:
        if not self._use_responses:
            return await super().chat(request, **kwargs)
        params = self._responses_kwargs(request, **kwargs)
        start = time.perf_counter()
        response = await self.client.responses.create(**params)
        result = _parse_response(response)
        result.time_consumed = round(time.perf_counter() - start, 2)
        return result

    async def chat_stream(
        self, request: LLMRequest, **kwargs
    ) -> AsyncGenerator[LLMStreamChunk, None]:
        if not self._use_responses:
            async with aclosing(super().chat_stream(request, **kwargs)) as stream:
                async for chunk in stream:
                    yield chunk
            return
        params = self._responses_kwargs(request, stream=True, **kwargs)
        stream = await self.client.responses.create(**params)
        if not hasattr(stream, "__aiter__"):
            raise ProviderAPIError(f"Invalid OpenAI response stream: {stream!r}")
        async with stream:
            async for event in stream:
                if event.type in (
                    "response.output_text.delta",
                    "response.refusal.delta",
                ):
                    yield LLMStreamChunk(delta_text=event.delta)
                elif event.type == "response.reasoning_summary_text.delta":
                    yield LLMStreamChunk(delta_reasoning=event.delta)
                elif event.type == "response.completed":
                    result = _parse_response(event.response)
                    yield LLMStreamChunk(
                        tool_calls_delta=result.tool_calls,
                        usage=result.usage,
                        is_final=True,
                        finish_reason="tool_calls" if result.tool_calls else "stop",
                    )
                    return
                elif event.type in ("error", "response.failed", "response.incomplete"):
                    raise ProviderAPIError(f"OpenAI response stream failed: {event!r}")
        raise ProviderAPIError("OpenAI response stream ended before completion")
