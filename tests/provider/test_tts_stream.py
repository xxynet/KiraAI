import asyncio
import base64
import json
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from openai import APIStatusError, AsyncOpenAI

from core.chat.message_elements import Record
from core.provider import ModelInfo, ModelType, StreamingTTSModelClient, TTSModelClient
from core.provider.openai_compatible import OpenAICompatibleTTSClient
from core.provider.src.siliconflow_cn.model_clients import SiliconflowTTSClient


@pytest.fixture
def model():
    return ModelInfo(
        model_type=ModelType.TTS,
        model_id="speech",
        provider_id="test",
        provider_name="Test",
    )


def test_openai_has_no_service_specific_defaults(model):
    client = OpenAICompatibleTTSClient(model)
    assert client._build_request_kwargs("hi", True) == client._build_request_kwargs(
        "hi"
    )


@pytest.mark.parametrize(
    "settings, enabled",
    [
        ({}, True),
        ({"streaming": True}, True),
        ({"streaming": False}, False),
        ({"streaming": "false"}, False),
        ({"streaming": None}, True),
        ({"streaming": 0}, False),
        ({"streaming": "0"}, False),
        ({"streaming": " OFF "}, False),
        ({"streaming": "no"}, False),
        ({"streaming": "true"}, True),
    ],
)
def test_streaming_switch(model, settings, enabled):
    model.model_config = settings
    assert OpenAICompatibleTTSClient(model).streaming_enabled is enabled


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_siliconflow_streaming_switch_controls_wire_and_delivery(model, enabled):
    model.model_name = "FunAudioLLM/CosyVoice2-0.5B"
    model.model_config = {
        "voice_name": f"{model.model_name}:alex",
        "streaming": enabled,
        "section_advanced": {"extra_body": {"speed": 1.1}},
    }
    received = []
    release = asyncio.Event()

    class Audio(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"ID3first"
            if enabled:
                await release.wait()
            yield b"second"

    def respond(request):
        assert request.url.path == "/v1/audio/speech"
        received.append(json.loads(request.content))
        return httpx.Response(
            200, headers={"Content-Type": "audio/mpeg"}, stream=Audio()
        )

    client = SiliconflowTTSClient(model)
    client.client = AsyncOpenAI(
        api_key="test",
        base_url="https://example.test/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    )
    try:
        stream = client.text_to_speech_stream("hi")
        first = await asyncio.wait_for(anext(stream), 2)
        assert first == (b"ID3first" if enabled else b"ID3firstsecond")
        release.set()
        assert [chunk async for chunk in stream] == ([b"second"] if enabled else [])
    finally:
        await client.terminate()
    assert received == [
        {
            "model": model.model_name,
            "voice": f"{model.model_name}:alex",
            "input": "hi",
            "response_format": "mp3",
            "speed": 1.1,
            "stream": enabled,
        }
    ]
    assert model.model_config["section_advanced"]["extra_body"] == {"speed": 1.1}
    assert client._build_request_kwargs("hi")["extra_body"] == {"speed": 1.1}
    request = client._build_request_kwargs(
        "hi", True, extra_body={"stream": not enabled}
    )
    assert request["extra_body"]["stream"] is not enabled


@pytest.mark.asyncio
async def test_stream_only_client_provides_full_clips_and_health_check(model):
    class StreamOnlyClient(StreamingTTSModelClient):
        async def _stream_audio(self, text, **kwargs):
            yield b"RIFF"
            yield text.encode()

    client = StreamOnlyClient(model)
    record = await client.text_to_speech("hi")
    assert base64.b64decode(await record.to_base64()) == b"RIFFhi"
    await client.health_check()


def test_streaming_body_precedence_and_isolation(model):
    common = {"response_format": "wav", "speed": 1, "options": {"common": True}}
    model.model_config = {"section_advanced": {"extra_body": common}}
    client = OpenAICompatibleTTSClient(model)
    request = client._build_request_kwargs
    per_call = {"speed": 3, "options": {"per_call": True}}
    assert request("hi", True, extra_body=per_call)["extra_body"] == {
        "response_format": "wav",
        "speed": 3,
        "options": {"per_call": True},
    }
    assert request("hi", True)["extra_body"] == common
    assert request("hi", True, extra_body={})["extra_body"] == common
    assert request("hi", True, extra_body=None)["extra_body"] == common
    assert request("hi")["extra_body"] == common
    assert request("hi", extra_body=per_call)["extra_body"] == per_call
    for args, overrides, original in (
        ((), {}, common),
        ((True,), {}, common),
        ((), {"extra_body": per_call}, per_call),
        ((True,), {"extra_body": per_call}, per_call),
    ):
        result = request("hi", *args, **overrides)["extra_body"]
        assert result["options"] == original["options"]
        result["options"].clear()
        result["speed"] = 0
        assert original["options"]
        assert (
            request("hi", *args, **overrides)["extra_body"]["speed"]
            == original["speed"]
        )
    assert request("hi", extra_body={})["extra_body"] == {}
    assert request("hi", extra_body=None)["extra_body"] is None


@pytest.mark.parametrize("section", [None, [], "invalid", {"extra_body": {}}])
def test_malformed_or_empty_advanced_section_is_ignored(model, section):
    model.model_config = {"section_advanced": section}
    request = OpenAICompatibleTTSClient(model)._build_request_kwargs
    for streaming in (False, True):
        assert "extra_body" not in request("hi", streaming)
        assert request("hi", streaming, extra_body={"speed": 2})["extra_body"] == {
            "speed": 2
        }


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [True, False])
async def test_public_calls_reject_internal_streaming_kwarg(model, value):
    client = OpenAICompatibleTTSClient(model)
    client._build_client = Mock()
    with pytest.raises(TypeError, match="text_to_speech_stream"):
        await client.text_to_speech("hi", streaming=value)
    with pytest.raises(TypeError, match="text_to_speech_stream"):
        await anext(client.text_to_speech_stream("hi", streaming=value))
    client._build_client.assert_not_called()


@pytest.mark.asyncio
async def test_single_clip_fallback(model):
    client = TTSModelClient(model)
    client.text_to_speech = AsyncMock(
        return_value=Record("data:audio/mpeg;base64,AP8=")
    )
    assert [c async for c in client.text_to_speech_stream("hi", speed=2)] == [
        b"\x00\xff"
    ]
    client.text_to_speech.assert_awaited_once_with("hi", speed=2)


def fake_speech(
    model, fragments, headers=None, *, client_cls=OpenAICompatibleTTSClient
):
    response = AsyncMock()
    response.__aenter__.return_value = SimpleNamespace(iter_bytes=fragments)
    if headers is not None:
        response.__aenter__.return_value.headers = httpx.Headers(headers)
    sdk = AsyncMock()
    create = Mock(return_value=response)
    sdk.audio.speech.with_streaming_response.create = create
    client = client_cls(model)
    client.client = sdk
    return client, sdk, response, create


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "client_cls", [OpenAICompatibleTTSClient, SiliconflowTTSClient]
)
async def test_disabled_stream_keeps_per_call_merge_and_full_clip_replacement(
    model, client_cls
):
    async def fragments():
        yield b"abc"
        yield b"def"

    common = {"voice": "custom", "response_format": "wav", "speed": 1}
    if client_cls is SiliconflowTTSClient:
        common["stream"] = True
    model.model_config = {
        "streaming": False,
        "section_advanced": {"extra_body": common},
    }
    client, _, _, create = fake_speech(model, fragments, client_cls=client_cls)
    stream = client.text_to_speech_stream("hi", extra_body={"speed": 1.2})
    assert [c async for c in stream] == [b"abcdef"]
    assert create.call_args.kwargs["extra_body"] == {**common, "speed": 1.2}
    record = await client.text_to_speech("hi", extra_body={"speed": 1.2})
    assert base64.b64decode(await record.to_base64()) == b"abcdef"
    assert create.call_args.kwargs["extra_body"] == {"speed": 1.2}


@pytest.mark.asyncio
async def test_first_bytes_precede_eof_and_full_clip_preserves_order(model):
    release = asyncio.Event()

    async def fragments():
        yield b""
        yield b"abc"
        await release.wait()
        yield b"\xff"

    client, _, _, create = fake_speech(model, fragments)
    stream = client.text_to_speech_stream("hi")
    assert await asyncio.wait_for(anext(stream), 2) == b"abc"
    assert "extra_body" not in create.call_args.kwargs
    release.set()
    assert [c async for c in stream] == [b"\xff"]
    record = await client.text_to_speech("hi")
    assert base64.b64decode(await record.to_base64()) == b"abc\xff"
    assert "extra_body" not in create.call_args.kwargs


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content_type", "media_type"),
    [
        ("TEXT/Event-Stream; charset=utf-8", "text/event-stream"),
        ("Application/JSON ; charset=utf-8", "application/json"),
        ("application/problem+JSON; charset=utf-8", "application/problem+json"),
    ],
)
async def test_speech_rejects_framed_response_before_reading(
    model, content_type, media_type
):
    fragments = Mock()
    client, sdk, response, _ = fake_speech(
        model, fragments, {"Content-Type": content_type}
    )

    with pytest.raises(
        ValueError, match=f"Expected raw audio.*{re.escape(media_type)}"
    ):
        await anext(client.text_to_speech_stream("hi"))

    with pytest.raises(
        ValueError, match=f"Expected raw audio.*{re.escape(media_type)}"
    ):
        await client.text_to_speech("hi")

    fragments.assert_not_called()
    assert response.__aexit__.await_count == 2
    sdk.close.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers",
    [{}, {"content-type": "audio/mpeg"}, {"content-type": "Application/Octet-Stream"}],
)
async def test_speech_accepts_raw_audio_content_types(model, headers):
    async def fragments():
        yield b"audio"

    client, _, _, _ = fake_speech(model, fragments, headers)
    assert [chunk async for chunk in client.text_to_speech_stream("hi")] == [b"audio"]
    record = await client.text_to_speech("hi")
    assert base64.b64decode(await record.to_base64()) == b"audio"


@pytest.mark.asyncio
async def test_empty_speech_response(model):
    async def fragments():
        yield b""

    client, sdk, response, create = fake_speech(model, fragments)
    assert [
        chunk async for chunk in client.text_to_speech_stream("hi", extra_body={})
    ] == []
    assert "extra_body" not in create.call_args.kwargs
    with pytest.raises(ValueError, match="^Speech synthesis returned no audio$"):
        await client.text_to_speech("hi")
    assert response.__aexit__.await_count == 2
    sdk.close.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_speech_http_error_propagates_and_closes_client(model, streaming):
    class ErrorBody(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b'{"error":{"message":"bad input"}}'

        async def aclose(self):
            self.closed = True

    body = ErrorBody()
    http_client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                400, headers={"Content-Type": "application/json"}, stream=body
            )
        )
    )
    client = OpenAICompatibleTTSClient(model)
    client._build_client = Mock(
        return_value=AsyncOpenAI(api_key="test", http_client=http_client)
    )

    await client.initialize()
    with pytest.raises(APIStatusError, match="bad input") as exc:
        if streaming:
            await anext(client.text_to_speech_stream("hi"))
        else:
            await client.text_to_speech("hi")

    assert exc.value.status_code == 400
    assert body.closed
    assert not http_client.is_closed
    await client.terminate()
    assert http_client.is_closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("format_config", "expected_format"),
    [
        ({"response_format": "flac"}, "flac"),
        ({}, "mp3"),
        ({"response_format": None}, "mp3"),
        ({"response_format": ""}, "mp3"),
    ],
    ids=["configured", "missing", "null", "empty"],
)
async def test_real_sdk_sends_expected_speech_json(
    start_client, model, format_config, expected_format
):
    requests = []
    request_headers = []
    audio = b"\x00\xff"

    async def respond(reader, writer):
        try:
            request_line, *headers = (await reader.readuntil(b"\r\n\r\n")).splitlines()
            length = next(
                int(header.split(b":", 1)[1])
                for header in headers
                if header.lower().startswith(b"content-length:")
            )
            requests.append(
                (request_line, json.loads(await reader.readexactly(length)))
            )
            request_headers.append([header.lower() for header in headers])
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: audio/mpeg\r\n"
                b"Content-Length: 2\r\nConnection: close\r\n\r\n" + audio
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(respond, "127.0.0.1", 0)
    async with server:
        port = server.sockets[0].getsockname()[1]
        model.provider_config = {
            "api_key": "test",
            "base_url": f"http://127.0.0.1:{port}/v1",
            "section_advanced": {"headers": {"X-Speech-Default": "provider"}},
        }
        model.model_config = {
            "voice_name": "custom/provider-voice",
            **format_config,
        }
        client = await start_client(OpenAICompatibleTTSClient(model))
        record = await client.text_to_speech("hi", timeout=2)
        assert base64.b64decode(await record.to_base64()) == audio
        stream = client.text_to_speech_stream(
            "hi", extra_headers={"X-Speech-Call": "stream"}, timeout=2
        )
        assert b"".join([c async for c in stream]) == audio
        await asyncio.wait_for(client.health_check(), 2)

        common = {"response_format": "wav", "speed": 1, "common": True}
        model.model_config["section_advanced"] = {"extra_body": common}
        await client.text_to_speech("hi", response_format="opus", timeout=2)
        stream = client.text_to_speech_stream("hi", timeout=2)
        assert b"".join([c async for c in stream]) == audio
        plugin_extras = {
            "response_format": "pcm",
            "speed": 1.5,
            "stream": True,
            "custom": "value",
            "voice": "body-voice",
        }
        stream = client.text_to_speech_stream(
            "hi",
            voice="named-voice",
            response_format="opus",
            speed=2,
            extra_body=plugin_extras,
            timeout=2,
        )
        assert b"".join([c async for c in stream]) == audio
        await asyncio.wait_for(client.health_check(), 2)
        await client.text_to_speech(
            "hi",
            voice="named-voice",
            response_format="opus",
            extra_body={"speed": 2},
            timeout=2,
        )

    assert [line for line, _ in requests] == [b"POST /v1/audio/speech HTTP/1.1"] * 8
    assert all(b"x-speech-default: provider" in headers for headers in request_headers)
    assert b"x-speech-call: stream" in request_headers[1]
    base = {"model": model.model_name, "voice": "custom/provider-voice"}
    assert [body for _, body in requests] == [
        {**base, "input": "hi", "response_format": expected_format},
        {**base, "input": "hi", "response_format": expected_format},
        {**base, "input": "ping", "response_format": expected_format},
        {**base, "input": "hi", **common},
        {**base, "input": "hi", **common},
        {**base, "input": "hi", **common, **plugin_extras},
        {**base, "input": "ping", **common},
        {
            **base,
            "input": "hi",
            "voice": "named-voice",
            "response_format": "opus",
            "speed": 2,
        },
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("exit_mode", ["close", "error", "cancel"])
async def test_stream_releases_response_and_client(model, exit_mode):
    waiting = asyncio.Event()

    async def fragments():
        yield b"first"
        if exit_mode == "cancel":
            waiting.set()
            await asyncio.Event().wait()
        raise OSError("disconnected")

    client, sdk, response, create = fake_speech(model, fragments)
    stream = client.text_to_speech_stream("hi")
    assert await anext(stream) == b"first"
    if exit_mode == "close":
        await stream.aclose()
    elif exit_mode == "cancel":
        task = asyncio.create_task(anext(stream))
        await asyncio.wait_for(waiting.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(OSError, match="disconnected"):
            await anext(stream)
    create.assert_called_once()
    response.__aexit__.assert_awaited_once()
    sdk.close.assert_not_awaited()
