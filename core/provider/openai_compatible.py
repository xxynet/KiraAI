import time
from collections.abc import AsyncGenerator
from copy import deepcopy
from pathlib import Path

from openai import (
    NOT_GIVEN,
    AsyncOpenAI,
    DefaultAsyncHttpxClient,
)

from core.agent.message import provider_message_dict
from core.chat.message_elements import Record
from core.config.default import VERSION
from core.provider import (
    LLMModelClient,
    ModelInfo,
    ProviderAPIError,
    StreamingTTSModelClient,
    STTModelClient,
)
from core.provider.llm_model import LLMRequest, LLMResponse, LLMStreamChunk
from core.provider.token_usage import (
    TokenUsage,
    extract_openai_usage,
)

DEFAULT_USER_AGENT = f"kira-ai/{VERSION.removeprefix('v')}"


def proxy_url(config: dict | None) -> str | None:
    """Return the provider instance's explicit proxy URL, if configured."""
    advanced = (config or {}).get("section_advanced")
    proxy = advanced.get("proxy") if isinstance(advanced, dict) else None
    return (proxy.strip() or None) if isinstance(proxy, str) else None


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


class OpenAILLMClientBase(LLMModelClient):
    """Share SDK lifecycle and request defaults across OpenAI protocols."""

    def __init__(self, model: ModelInfo) -> None:
        super().__init__(model)
        self.client: AsyncOpenAI | None = None

    async def initialize(self) -> None:
        self.client = self._build_client()

    async def terminate(self) -> None:
        if self.client is not None:
            client, self.client = self.client, None
            await client.close()

    def _build_client(self) -> AsyncOpenAI:
        """Create an AsyncOpenAI client from provider config."""
        proxy = proxy_url(self.model.provider_config)
        return AsyncOpenAI(
            http_client=DefaultAsyncHttpxClient(proxy=proxy) if proxy else None,
            api_key=self.model.provider_config.get("api_key", ""),
            base_url=self.model.provider_config.get("base_url", "").strip(),
            default_headers=build_llm_default_headers(self.model.provider_config),
        )

    def _build_request_kwargs(self, request: LLMRequest, **overrides) -> dict:
        """Build shared request parameters before protocol-specific conversion.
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
        effort = model_config.get("reasoning_effort")
        if effort and effort != "default":
            kwargs["reasoning_effort"] = effort
        if extra_body:
            kwargs["extra_body"] = extra_body
        kwargs.update(overrides)
        return kwargs


class OpenAICompatibleLLMClient(OpenAILLMClientBase):
    async def chat(self, request: LLMRequest, **kwargs) -> LLMResponse:
        request_kwargs = self._build_request_kwargs(request, **kwargs)
        start_time = time.perf_counter()
        # APIStatusError: HTTP errors, e.g. unsupported function calling,
        # invalid API keys (401), or missing permissions (403).
        # APITimeoutError: the request timed out.
        # APIConnectionError: connection failure, e.g. an unreachable base_url.
        response = await self.client.chat.completions.create(**request_kwargs)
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

            llm_resp.usage = extract_openai_usage(getattr(response, "usage", None))
        return llm_resp

    async def chat_stream(
        self, request: LLMRequest, **kwargs
    ) -> AsyncGenerator[LLMStreamChunk, None]:
        request_kwargs = self._build_request_kwargs(request, stream=True, **kwargs)
        request_kwargs.setdefault("stream_options", {"include_usage": True})

        # APIStatusError: HTTP errors, e.g. unsupported function calling,
        # invalid API keys (401), or missing permissions (403).
        # APITimeoutError: the request timed out.
        # APIConnectionError: connection failure, e.g. an unreachable base_url.
        stream = await self.client.chat.completions.create(**request_kwargs)
        if not hasattr(stream, "__aiter__"):
            raise ProviderAPIError(
                f"Invalid OpenAI-compatible API response ({type(stream).__name__}): {stream!r}"
            )
        async with stream:
            usage = TokenUsage()
            emitted_usage = usage
            async for event in stream:
                if not isinstance(getattr(event, "choices", None), list):
                    raise ProviderAPIError(
                        f"Invalid OpenAI-compatible API response ({type(event).__name__}): {event!r}"
                    )
                event_usage = extract_openai_usage(getattr(event, "usage", None))
                if event_usage is not None:
                    usage = usage.merge(event_usage)

                # Usage-only event (sent by OpenAI API after the final choice chunk)
                if not event.choices:
                    if event_usage is not None:
                        emitted_usage = usage
                        yield LLMStreamChunk(
                            is_final=True,
                            usage=usage,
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
                    if usage.has_counts:
                        chunk.usage = usage
                        emitted_usage = usage

                yield chunk

            if usage != emitted_usage:
                yield LLMStreamChunk(usage=usage)


class OpenAICompatibleTTSClient(StreamingTTSModelClient):
    def __init__(self, model: ModelInfo) -> None:
        super().__init__(model)
        self.client: AsyncOpenAI | None = None

    async def initialize(self) -> None:
        self.client = self._build_client()

    async def terminate(self) -> None:
        if self.client is not None:
            client, self.client = self.client, None
            await client.close()

    @property
    def _send_stream_parameter(self) -> bool:
        return (self.model.model_config or {}).get("send_stream_parameter") is True

    def _build_request_kwargs(
        self, text: str, stream_request: bool = False, /, **overrides
    ) -> dict:
        """Replace the common extra body for full clips; shallow-merge for streams.

        Per-call extra_body takes precedence over common config for streams. The SDK
        applies the resulting extra_body over named body fields.
        """
        if "streaming" in overrides:
            raise TypeError(
                "Use text_to_speech_stream() for streaming; 'streaming' is not a speech argument"
            )
        model_config = self.model.model_config or {}
        section_advanced = model_config.get("section_advanced")
        if not isinstance(section_advanced, dict):
            section_advanced = {}
        extra_body = section_advanced.get("extra_body")
        if stream_request:
            per_call = overrides.pop("extra_body", None)
            extra_body = extra_body.copy() if isinstance(extra_body, dict) else {}
            if isinstance(per_call, dict):
                extra_body.update(per_call)
            if self._send_stream_parameter:
                extra_body.setdefault("stream", True)

        request_kwargs = {
            "model": self.model.model_name,
            "voice": model_config.get("voice_name", ""),
            "input": text,
            "response_format": model_config.get("response_format") or "mp3",
        }
        if isinstance(extra_body, dict) and extra_body:
            request_kwargs["extra_body"] = extra_body
        request_kwargs.update(overrides)
        if isinstance(request_kwargs.get("extra_body"), dict):
            request_kwargs["extra_body"] = deepcopy(request_kwargs["extra_body"])
        return request_kwargs

    def _build_client(self) -> AsyncOpenAI:
        section_advanced = self.model.provider_config.get("section_advanced")
        default_headers = (
            section_advanced.get("headers", {})
            if isinstance(section_advanced, dict)
            else {}
        )
        if not isinstance(default_headers, dict) or not default_headers:
            default_headers = None
        proxy = proxy_url(self.model.provider_config)
        return AsyncOpenAI(
            http_client=DefaultAsyncHttpxClient(proxy=proxy) if proxy else None,
            api_key=self.model.provider_config.get("api_key", ""),
            base_url=self.model.provider_config.get("base_url", "").strip(),
            default_headers=default_headers,
        )

    async def _iter_audio_bytes(self, request: dict) -> AsyncGenerator[bytes, None]:
        """Read raw audio bytes; SSE and JSON-framed responses are not supported."""
        async with self.client.audio.speech.with_streaming_response.create(
            **request
        ) as response:
            headers = getattr(response, "headers", None) or {}
            content_type = headers.get("content-type", "")
            media_type = content_type.partition(";")[0].strip().lower()
            if media_type in {
                "text/event-stream",
                "application/json",
            } or media_type.endswith("+json"):
                raise ValueError(
                    f"Expected raw audio from speech synthesis, got {media_type}"
                )
            async for chunk in response.iter_bytes():
                if chunk:
                    yield chunk

    async def text_to_speech(self, text: str, **kwargs) -> Record:
        """Buffer raw audio bytes into a base64 Record; reject an empty response.

        SSE and JSON responses are not supported. Per-call kwargs override configured
        request fields. A per-call extra_body replaces the configured extra_body,
        and the SDK applies it over named fields.
        """
        request = self._build_request_kwargs(text, **kwargs)
        return await self._audio_record(self._iter_audio_bytes(request))

    def _stream_audio(self, text: str, **kwargs) -> AsyncGenerator[bytes, None]:
        """Yield nonempty raw audio byte chunks, or no chunks for an empty response.

        SSE and JSON responses are not supported. Per-call kwargs override configured
        request fields. A per-call extra_body dict shallow-merges over the configured
        extra_body; the SDK applies the merged body over named fields.
        """
        request = self._build_request_kwargs(text, True, **kwargs)
        return self._iter_audio_bytes(request)


class OpenAICompatibleSTTClient(STTModelClient):
    """Speech-to-text client for OpenAI-compatible transcription APIs."""

    def __init__(self, model: ModelInfo) -> None:
        super().__init__(model)
        self.client: AsyncOpenAI | None = None

    async def initialize(self) -> None:
        self.client = self._build_client()

    async def terminate(self) -> None:
        if self.client is not None:
            client, self.client = self.client, None
            await client.close()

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
        proxy = proxy_url(self.model.provider_config)
        return AsyncOpenAI(
            http_client=DefaultAsyncHttpxClient(proxy=proxy) if proxy else None,
            api_key=provider_config.get("api_key", ""),
            base_url=provider_config.get("base_url", "").strip(),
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

        response = await self.client.audio.transcriptions.create(
            **self._build_request_kwargs(record_path, **kwargs)
        )
        if not hasattr(response, "text"):
            raise ProviderAPIError(
                f"Invalid OpenAI-compatible API response ({type(response).__name__}): {response!r}"
            )
        return response.text or ""
