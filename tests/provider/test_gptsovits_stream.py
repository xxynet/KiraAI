import asyncio
import base64
from contextlib import aclosing
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
import pytest
from yarl import URL

from core.chat.message_elements import Record
from core.provider import ModelInfo, ModelType, ProviderAPIError
from core.provider.src.gptsovits.model_clients import GptSovitsTTSClient

pytestmark = pytest.mark.asyncio


@pytest.fixture
def client():
    return GptSovitsTTSClient(
        ModelInfo(ModelType.TTS, "speech", "test-provider", "Test Provider")
    )


@pytest.fixture
def transport(monkeypatch):
    def install(fragments, *, status=200):
        url = URL("http://gptsovits.example/tts")
        response = AsyncMock()
        response.__aenter__.return_value = response
        response.status = status
        response.request_info = aiohttp.RequestInfo(url, "POST", {}, url)
        response.history = ()
        response.headers = {}
        response.json.return_value = {"message": "synthesis failed"}
        response.content = SimpleNamespace(iter_any=fragments)
        response.raise_for_status = Mock()
        if status != 200:
            response.raise_for_status.side_effect = aiohttp.ClientResponseError(
                response.request_info, (), status=status
            )
        session = AsyncMock()
        session.post = Mock(return_value=response)
        factory = Mock(return_value=session)
        monkeypatch.setattr(aiohttp, "TCPConnector", Mock())
        monkeypatch.setattr(aiohttp, "ClientSession", factory)
        return factory, session, response

    return install


async def test_first_nonempty_fragment_precedes_eof_and_full_record_matches(
    start_client, client, transport
):
    release = asyncio.Event()

    async def fragments():
        yield b""
        yield b"RIFF\x00"
        await release.wait()
        yield b"\xff\x01"
        yield b""
        yield b"\x80"

    transport(fragments)
    await start_client(client)
    async with aclosing(client.text_to_speech_stream("hello")) as stream:
        first = await asyncio.wait_for(anext(stream), 2)
        assert first == b"RIFF\x00"
        release.set()
        chunks = [first] + [chunk async for chunk in stream]

    assert chunks == [b"RIFF\x00", b"\xff\x01", b"\x80"]
    record = await client.text_to_speech("hello")
    assert isinstance(record, Record)
    assert base64.b64decode(await record.to_base64()) == b"".join(chunks)


async def test_disabled_streaming_sends_false_and_buffers_once(
    start_client, client, transport
):
    async def fragments():
        yield b"RIFF"
        yield b"data"

    client.model.model_config["streaming"] = False
    _, session, _ = transport(fragments)
    await start_client(client)
    assert [chunk async for chunk in client.text_to_speech_stream("hello")] == [
        b"RIFFdata"
    ]
    session.post.assert_called_once()
    assert session.post.call_args.kwargs["json"]["streaming_mode"] is False


async def test_empty_success_yields_no_chunks_and_full_raises(start_client, client, transport):
    async def fragments():
        yield b""

    transport(fragments)
    await start_client(client)

    assert [chunk async for chunk in client.text_to_speech_stream("hello")] == []
    with pytest.raises(ValueError, match="^Speech synthesis returned no audio$"):
        await client.text_to_speech("hello")


@pytest.mark.parametrize("configured", [False, True], ids=["default", "configured"])
async def test_request_payload_and_timeout_match_for_stream_and_full(
    start_client, client, transport, configured
):
    async def fragments():
        yield b"audio"

    factory, session, _ = transport(fragments)
    payload = {
        "text": "hello",
        "text_lang": "auto",
        "media_type": "wav",
        "streaming_mode": True,
    }
    if configured:
        client.model.provider_config = {
            "base_url": "  https://gptsovits.example/custom/tts  ",
            "ref_audio_path": "provider.wav",
            "ref_text": "provider prompt",
        }
        client.model.model_config = {
            "text_language": "en",
            "ref_audio_path": "model.wav",
            "ref_language": "zh",
            "speed": "1.25",
            "top_k": "7",
            "top_p": "0.8",
            "temperature": "0.5",
            "section_advanced": {"timeout": 23},
        }
        url, timeout = "https://gptsovits.example/custom/tts", 23
        payload.update(
            text_lang="en",
            ref_audio_path="model.wav",
            prompt_text="provider prompt",
            prompt_lang="zh",
            speed_factor=1.25,
            top_k=7,
            top_p=0.8,
            temperature=0.5,
        )
    else:
        url, timeout = "http://127.0.0.1:9880/tts", 60

    await start_client(client)
    assert [chunk async for chunk in client.text_to_speech_stream("hello")] == [
        b"audio"
    ]
    assert isinstance(await client.text_to_speech("hello"), Record)
    assert [call.kwargs["timeout"].total for call in factory.call_args_list] == [
        timeout,
    ]
    assert len(session.post.call_args_list) == 2
    for call in session.post.call_args_list:
        assert call.args == (url,)
        assert call.kwargs["headers"] == {"Content-Type": "application/json"}
        assert call.kwargs["json"] == payload


@pytest.mark.parametrize("cancel", [False, True], ids=["close", "cancel"])
async def test_stream_releases_response_and_session(start_client, client, transport, cancel):
    waiting = asyncio.Event()

    async def fragments():
        yield b"first"
        waiting.set()
        await asyncio.Event().wait()

    _, session, response = transport(fragments)
    await start_client(client)
    async with aclosing(client.text_to_speech_stream("hello")) as stream:
        assert await asyncio.wait_for(anext(stream), 2) == b"first"
        response.__aexit__.assert_not_awaited()
        session.close.assert_not_awaited()
        if cancel:
            task = asyncio.create_task(anext(stream))
            try:
                await asyncio.wait_for(waiting.wait(), 2)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        else:
            await stream.aclose()
            assert not waiting.is_set()
        response.__aexit__.assert_awaited_once()
        session.close.assert_not_awaited()


@pytest.mark.parametrize("enabled", [True, False])
async def test_http_failure_raises_on_stream_but_full_returns_none(
    start_client, client, transport, enabled
):
    async def fragments():
        yield b"not audio"

    client.model.model_config["streaming"] = enabled
    _, session, response = transport(fragments, status=503)
    await start_client(client)
    async with aclosing(client.text_to_speech_stream("hello")) as stream:
        with pytest.raises((RuntimeError, aiohttp.ClientResponseError), match="503"):
            await anext(stream)
    assert await client.text_to_speech("hello") is None
    assert response.__aexit__.await_count == 2
    session.close.assert_not_awaited()


async def test_health_check_raises_on_http_failure(start_client, client, transport):
    async def fragments():
        yield b"not audio"

    transport(fragments, status=503)
    await start_client(client)

    with pytest.raises(ProviderAPIError, match="^Speech synthesis returned no audio$"):
        await client.health_check()


@pytest.mark.parametrize(
    "error_type",
    [aiohttp.ClientPayloadError, asyncio.TimeoutError],
    ids=["io", "timeout"],
)
async def test_midstream_failure_is_not_a_truncated_success(
    start_client, client, transport, error_type
):
    async def fragments():
        yield b"partial audio"
        raise error_type("broken stream")

    _, session, response = transport(fragments)
    await start_client(client)
    async with aclosing(client.text_to_speech_stream("hello")) as stream:
        assert await anext(stream) == b"partial audio"
        with pytest.raises(error_type, match="broken stream"):
            await anext(stream)
    assert await client.text_to_speech("hello") is None
    assert response.__aexit__.await_count == 2
    session.close.assert_not_awaited()
