import base64
import time
from collections.abc import AsyncGenerator
from pathlib import Path

from openai import (
    NOT_GIVEN,
    AsyncOpenAI,
)

from core.agent.message import provider_message_dict
from core.chat.message_elements import Record
from core.config.default import VERSION
from core.provider import (
    LLMModelClient,
    ModelInfo,
    ProviderAPIError,
    STTModelClient,
    TTSModelClient,
    get_provider_base_url,
)
from core.provider.llm_model import LLMRequest, LLMResponse, LLMStreamChunk
from core.utils.media_refs import resolve_media_references

DEFAULT_USER_AGENT = f"kira-ai/{VERSION.removeprefix('v')}"


def build_llm_default_headers(provider_config: dict | None) -> dict[str, str]:
    """Return configured LLM headers with KiraAI's default user agent."""
    config = provider_config or {}
    advanced = config.get("section_advanced") or {}
    configured_headers = advanced.get("headers") if isinstance(advanced, dict) else None
    headers = (
        {
            str(key): str(value)
            for key, value in configured_headers.items()
            if value is not None
        }
        if isinstance(configured_headers, dict)
        else {}
    )
    for key in list(headers):
        if key.lower() == "user-agent" and not headers[key].strip():
            del headers[key]
    has_user_agent = any(key.lower() == "user-agent" for key in headers)
    if not has_user_agent:
        headers["User-Agent"] = DEFAULT_USER_AGENT
    return headers


class OpenAICompatibleLLMClient(LLMModelClient):
    DEFAULT_BASE_URL: str | None = None

    def __init__(self, model: ModelInfo):
        super().__init__(model)

    def _build_client(self) -> AsyncOpenAI:
        """Create an AsyncOpenAI client from provider config."""
        return AsyncOpenAI(
            api_key=self.model.provider_config.get("api_key", ""),
            base_url=get_provider_base_url(
                self.model.provider_config, default=self.DEFAULT_BASE_URL
            ),
            default_headers=build_llm_default_headers(self.model.provider_config),
        )

    def _build_request_kwargs(self, request: LLMRequest, **overrides) -> dict:
        """Build the common kwargs dict for chat.completions.create().
        **overrides are merged on top, allowing callers to set/override
        parameters like temperature, timeout, stream, etc.
        """
        model_config = self.model.model_config if self.model.model_config else {}
        section_advanced = model_config.get("section_advanced") or {}
        temperature = section_advanced.get("temperature")
        timeout = model_config.get("timeout")
        extra_body = section_advanced.get("extra_body")
        if not isinstance(extra_body, dict) or not extra_body:
            extra_body = None
        kwargs = {
            "model": self.model.model_name,
            "messages": [provider_message_dict(m) for m in request.messages],
            "tools": request.tools if request.tools else NOT_GIVEN,
            "tool_choice": request.tool_choice
            if request.tool_choice != "none"
            else NOT_GIVEN,
            "temperature": temperature if temperature is not None else NOT_GIVEN,
            "timeout": timeout if timeout is not None else NOT_GIVEN,
        }
        if extra_body:
            kwargs["extra_body"] = extra_body
        kwargs.update(overrides)
        return kwargs

    async def chat(self, request: LLMRequest, **kwargs) -> LLMResponse:
        async with self._build_client() as client:
            messages = await resolve_media_references(request.messages)
            request_kwargs = self._build_request_kwargs(
                request, messages=messages, **kwargs
            )
            start_time = time.perf_counter()
            # APIStatusError: HTTP errors, e.g. unsupported function calling,
            # invalid API keys (401), or missing permissions (403).
            # APITimeoutError: the request timed out.
            # APIConnectionError: connection failure, e.g. an unreachable base_url.
            response = await client.chat.completions.create(**request_kwargs)
            if not isinstance(getattr(response, "choices", None), list):
                raise ProviderAPIError(
                    f"Invalid OpenAI-compatible API response ({type(response).__name__}): {response!r}"
                )
            end_time = time.perf_counter()
        llm_resp = LLMResponse("")
        llm_resp.time_consumed = round(end_time - start_time, 2)
        if response.choices:
            message = response.choices[0].message

            if message.tool_calls:
                for tool_call in message.tool_calls:
                    name = tool_call.function.name

                    llm_resp.tool_calls.append(
                        {
                            "id": tool_call.id,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": tool_call.function.arguments,
                            },
                        }
                    )

            content = message.content if message.content else ""
            reasoning_content = getattr(message, "reasoning_content", "")
            llm_resp.text_response = content
            llm_resp.reasoning_content = reasoning_content

            if response.usage:
                llm_resp.input_tokens = response.usage.prompt_tokens
                llm_resp.output_tokens = response.usage.completion_tokens
                # cached tokens (prompt_tokens_details.cached_tokens)
                prompt_details = getattr(response.usage, "prompt_tokens_details", None)
                if prompt_details:
                    llm_resp.cached_tokens = getattr(
                        prompt_details, "cached_tokens", None
                    )
        return llm_resp

    async def chat_stream(
        self, request: LLMRequest, **kwargs
    ) -> AsyncGenerator[LLMStreamChunk, None]:
        async with self._build_client() as client:
            messages = await resolve_media_references(request.messages)
            request_kwargs = self._build_request_kwargs(
                request, messages=messages, stream=True, **kwargs
            )
            request_kwargs["stream_options"] = {"include_usage": True}

            # APIStatusError: HTTP errors, e.g. unsupported function calling,
            # invalid API keys (401), or missing permissions (403).
            # APITimeoutError: the request timed out.
            # APIConnectionError: connection failure, e.g. an unreachable base_url.
            stream = await client.chat.completions.create(**request_kwargs)
            if not hasattr(stream, "__aiter__"):
                raise ProviderAPIError(
                    f"Invalid OpenAI-compatible API response ({type(stream).__name__}): {stream!r}"
                )
            async for event in stream:
                if not isinstance(getattr(event, "choices", None), list):
                    raise ProviderAPIError(
                        f"Invalid OpenAI-compatible API response ({type(event).__name__}): {event!r}"
                    )
                # Usage-only event (sent by OpenAI API after the final choice chunk)
                if not event.choices:
                    if event.usage:
                        prompt_details = getattr(
                            event.usage, "prompt_tokens_details", None
                        )
                        cached = (
                            getattr(prompt_details, "cached_tokens", None)
                            if prompt_details
                            else None
                        )
                        yield LLMStreamChunk(
                            is_final=True,
                            usage={
                                "input_tokens": event.usage.prompt_tokens,
                                "output_tokens": event.usage.completion_tokens,
                                "cached_tokens": cached,
                            },
                        )
                    continue

                choice = event.choices[0]
                delta = choice.delta

                chunk = LLMStreamChunk()

                # Text content
                if delta.content:
                    chunk.delta_text = delta.content

                # Reasoning content (DeepSeek / extended models)
                reasoning = getattr(delta, "reasoning_content", "") or ""
                if reasoning:
                    chunk.delta_reasoning = reasoning

                # Tool calls — pass through raw incremental deltas from SDK
                if delta.tool_calls:
                    for tc in delta.tool_calls:
                        fragment = {
                            "index": tc.index,
                            "id": tc.id or "",
                            "type": "function",
                            "function": {
                                "name": tc.function.name
                                if tc.function and tc.function.name
                                else "",
                                "arguments": tc.function.arguments
                                if tc.function and tc.function.arguments
                                else "",
                            },
                        }
                        chunk.tool_calls_delta.append(fragment)

                # Finish reason
                finish_reason = choice.finish_reason
                if finish_reason:
                    chunk.is_final = True
                    chunk.finish_reason = finish_reason

                yield chunk


class OpenAICompatibleTTSClient(TTSModelClient):
    DEFAULT_BASE_URL: str | None = None

    def __init__(self, model: ModelInfo):
        super().__init__(model)

    def _build_request_kwargs(self, text: str, **overrides) -> dict:
        model_config = self.model.model_config or {}
        section_advanced = model_config.get("section_advanced") or {}
        extra_body = section_advanced.get("extra_body")

        request_kwargs = {
            "model": self.model.model_name,
            "voice": model_config.get("voice_name", ""),
            "input": text,
            "response_format": "mp3",
        }
        if isinstance(extra_body, dict) and extra_body:
            request_kwargs["extra_body"] = extra_body
        request_kwargs.update(overrides)
        return request_kwargs

    def _build_client(self) -> AsyncOpenAI:
        provider_config = self.model.provider_config or {}
        section_advanced = provider_config.get("section_advanced")
        default_headers = (
            section_advanced.get("headers", {})
            if isinstance(section_advanced, dict)
            else {}
        )
        if not isinstance(default_headers, dict) or not default_headers:
            default_headers = None
        return AsyncOpenAI(
            api_key=provider_config.get("api_key", ""),
            base_url=get_provider_base_url(
                provider_config, default=self.DEFAULT_BASE_URL
            ),
            default_headers=default_headers,
        )

    async def text_to_speech(self, text: str, **kwargs) -> Record:
        async with (
            self._build_client() as client,
            client.audio.speech.with_streaming_response.create(
                **self._build_request_kwargs(text, **kwargs)
            ) as response,
        ):
            audio_bytes = b""
            async for chunk in response.iter_bytes():
                audio_bytes += chunk

        b64_str = base64.b64encode(audio_bytes).decode("utf-8")
        return Record(record=b64_str)


class OpenAICompatibleSTTClient(STTModelClient):
    """Speech-to-text client for OpenAI-compatible transcription APIs."""

    DEFAULT_BASE_URL: str | None = None

    def __init__(self, model: ModelInfo):
        super().__init__(model)

    def _build_client(self) -> AsyncOpenAI:
        provider_config = self.model.provider_config or {}
        model_config = self.model.model_config or {}
        section_advanced = provider_config.get("section_advanced")
        default_headers = (
            section_advanced.get("headers", {})
            if isinstance(section_advanced, dict)
            else {}
        )
        if not isinstance(default_headers, dict) or not default_headers:
            default_headers = None
        timeout = model_config.get("timeout", 120)
        return AsyncOpenAI(
            api_key=provider_config.get("api_key", ""),
            base_url=get_provider_base_url(
                provider_config, default=self.DEFAULT_BASE_URL
            ),
            default_headers=default_headers,
            timeout=timeout,
        )

    def _build_request_kwargs(self, record_path: str, **overrides) -> dict:
        model_config = self.model.model_config or {}
        request_kwargs = {
            "model": self.model.model_name,
            "file": Path(record_path),
        }
        for field in ("language", "prompt"):
            value = model_config.get(field)
            if value:
                request_kwargs[field] = value
        request_kwargs.update(overrides)
        return request_kwargs

    async def speech_to_text(self, record: Record, **kwargs) -> str:
        if record is None:
            return ""

        record_path = await record.to_path()
        if not record_path:
            raise ValueError("Speech recognition received an empty audio record")

        async with self._build_client() as client:
            response = await client.audio.transcriptions.create(
                **self._build_request_kwargs(record_path, **kwargs)
            )
        if not hasattr(response, "text"):
            raise ProviderAPIError(
                f"Invalid OpenAI-compatible API response ({type(response).__name__}): {response!r}"
            )
        return response.text or ""
