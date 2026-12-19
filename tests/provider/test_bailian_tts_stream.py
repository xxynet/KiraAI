import asyncio
import base64
import json
from contextlib import aclosing, asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import pytest_asyncio
import websockets

from core.provider import ModelInfo, ModelType, ProviderAPIError
from core.provider.src.aliyun_bailian import model_clients
from core.provider.src.aliyun_bailian.model_clients import (
    BailianCosyVoiceTTSClient,
    resolve_region,
)

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    ("saved_region", "expected"),
    [
        (None, "beijing"),
        ("", "beijing"),
        ("   ", "beijing"),
        (" Singapore ", "singapore"),
    ],
)
async def test_resolve_region_normalizes_blank_and_padded_values(
    saved_region, expected
):
    assert resolve_region({"region": saved_region}) == expected


@pytest_asyncio.fixture
async def client(start_client):
    client = BailianCosyVoiceTTSClient(
        ModelInfo(
            ModelType.TTS,
            "internal-id",
            "test",
            "Test",
            provider_config={"api_key": "test-key", "workspace_id": "ws-test"},
            model_config={
                "voice": "custom",
                "audio_format": "wav",
                "section_advanced": {"timeout": 15},
            },
            model_name="cosyvoice-v3-flash",
        )
    )
    return await start_client(client)


@pytest.mark.parametrize("enabled", [True, False])
async def test_unsupported_region_fails_before_connect(client, enabled):
    client.model.provider_config["region"] = "singapore"
    client.model.model_name = "cosyvoice-v3.5-plus"
    client.model.model_config["streaming"] = enabled
    with patch.object(client.client, "ws_connect") as connect:
        with pytest.raises(ProviderAPIError, match=r"cosyvoice-v3.5-plus.*singapore"):
            await anext(client.text_to_speech_stream("hi"))
        assert await client.text_to_speech("hi") is None
        connect.assert_not_called()


@pytest.mark.parametrize(
    "model,expected",
    [
        ("cosyvoice-v1", [b"RIFFtail"]),
        ("cosyvoice-v2", [b"RIFF", b"tail"]),
        ("cosyvoice-future", [b"RIFF", b"tail"]),
    ],
)
async def test_legacy_and_new_model_delivery(client, monkeypatch, model, expected):
    client.model.model_name = model
    async with local_synthesis(monkeypatch) as (release, requests):
        release.set()
        assert [chunk async for chunk in client.text_to_speech_stream("hi")] == expected
        assert requests[0][0]["payload"]["model"] == model


async def test_model_specific_options(client):
    client.model.model_config["section_advanced"]["enable_markdown_filter"] = True
    client.model.model_name = "cosyvoice-v2"
    options = client._synthesis_options("你好", "wav")
    assert "enable_markdown_filter" not in options["parameters"]
    assert (
        options["url"]
        == "wss://ws-test.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference"
    )
    client.model.model_name = "cosyvoice-v1"
    assert (
        "language_hints" not in client._synthesis_options("你好", "wav")["parameters"]
    )


@asynccontextmanager
async def local_synthesis(
    monkeypatch, *, fail=False, disconnect=False, tail=b"tail", closed=None
):
    """Exercise the WebSocket protocol without cloud credentials."""
    release = asyncio.Event()
    requests = []

    async def handle(ws, *args):
        headers = ws.request.headers if hasattr(ws, "request") else ws.request_headers
        assert headers["Authorization"] == "Bearer test-key"
        assert headers["X-DashScope-WorkSpace"] == "ws-test"
        start = json.loads(await ws.recv())
        header = {"task_id": start["header"]["task_id"]}

        async def event(name, **fields):
            await ws.send(
                json.dumps(
                    {"header": {**header, "event": name, **fields}, "payload": {}}
                )
            )

        await event("task-started")
        text = json.loads(await ws.recv())
        finish = json.loads(await ws.recv())
        for message in (start, text, finish):
            assert message["header"]["task_id"] == header["task_id"]
            assert message["header"]["streaming"] == "duplex"
        requests.append((start, text, finish))
        await event("result-generated")
        await ws.send(b"RIFF")
        if closed is not None:
            await ws.wait_closed()
            closed.set()
            return
        await release.wait()
        if disconnect:
            ws.transport.abort()
            return
        try:
            if fail:
                await event(
                    "task-failed",
                    error_code="InvalidParameter",
                    error_message="bad voice",
                )
            else:
                await ws.send(tail)
                await event("task-finished")
        except websockets.exceptions.ConnectionClosed:
            pass  # The caller hung up before the last chunk.

    monkeypatch.setenv("no_proxy", "127.0.0.1")
    async with websockets.serve(handle, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(
            model_clients, "_resolve_ws_url", lambda *_: f"ws://127.0.0.1:{port}"
        )
        try:
            yield release, requests
        finally:
            release.set()


async def test_drains_large_tail_and_releases_slot_while_playback_pauses(
    client, monkeypatch
):
    monkeypatch.setattr(model_clients, "_COSYVOICE_LOCK", asyncio.Lock())
    client.model.provider_config["region"] = "singapore"
    client.model.model_config.update(
        volume=0,
        speech_rate=1.2,
        pitch_rate=0.9,
        dialect="四川话",
        instruction="请用四川话表达。",
        section_advanced={"timeout": 15, "enable_markdown_filter": True},
    )
    text = "  你好。再见。  "
    tail = b"\x00\xff" * 65536
    options = client._synthesis_options(text, "wav")
    assert (
        options["url"]
        == "wss://ws-test.ap-southeast-1.maas.aliyuncs.com/api-ws/v1/inference"
    )
    async with (
        local_synthesis(monkeypatch, tail=tail) as (release, requests),
        aclosing(client.text_to_speech_stream(text)) as stream,
    ):
        assert await anext(stream) == b"RIFF"
        release.set()
        # The second call must finish before the first consumer reads again.
        record = await asyncio.wait_for(client.text_to_speech("second"), 10)
        assert record.mime == "audio/wav"
        assert base64.b64decode(await record.to_base64()) == b"RIFF" + tail
        assert [chunk async for chunk in stream] == [tail]

    (start, content, finish), _ = requests
    assert [msg["header"]["action"] for msg in (start, content, finish)] == [
        "run-task",
        "continue-task",
        "finish-task",
    ]
    assert content["payload"]["input"]["text"] == text.strip()
    assert finish["payload"] == {"input": {}}
    assert start["payload"]["function"] == "SpeechSynthesizer"
    assert start["payload"]["task_group"] == "audio"
    assert start["payload"]["task"] == "tts"
    assert start["payload"]["model"] == "cosyvoice-v3-flash"
    assert (
        start["payload"]["parameters"].items()
        >= {
            "voice": "custom",
            "enable_ssml": True,
            "text_type": "PlainText",
            "format": "wav",
            "sample_rate": 22050,
            "volume": 0,
            "rate": 1.2,
            "pitch": 0.9,
            "language_hints": ["zh"],
            "instruction": "请用四川话表达。",
            "enable_markdown_filter": True,
        }.items()
    )


async def test_transport_disconnect_releases_slot_before_timeout(client, monkeypatch):
    async with local_synthesis(monkeypatch, disconnect=True) as (release, requests):
        stream = client.text_to_speech_stream("hi")
        assert await anext(stream) == b"RIFF"
        release.set()
        with pytest.raises(ProviderAPIError, match="before completion"):
            await asyncio.wait_for(anext(stream), 3)
        assert not model_clients._COSYVOICE_LOCK.locked()
        assert len(requests) == 1


@pytest.mark.parametrize("streaming", [True, False])
async def test_partial_failure_is_not_retried(client, monkeypatch, streaming):
    async with local_synthesis(monkeypatch, fail=True) as (release, requests):
        release.set()
        if streaming:
            stream = client.text_to_speech_stream("hi")
            assert await anext(stream) == b"RIFF"
            with pytest.raises(ProviderAPIError, match="bad voice"):
                await anext(stream)
        else:
            assert await client.text_to_speech("hi") is None
        assert len(requests) == 1


async def test_buffered_delivery_never_returns_a_partial_clip(client, monkeypatch):
    client.model.model_config["streaming"] = False
    async with local_synthesis(monkeypatch) as (release, _):
        release.set()
        assert [chunk async for chunk in client.text_to_speech_stream("hi")] == [
            b"RIFFtail"
        ]
    monkeypatch.setattr(model_clients, "_MAX_PENDING_AUDIO_BYTES", 8)
    async with local_synthesis(monkeypatch, tail=b"oversized") as (release, _):
        release.set()
        with pytest.raises(ProviderAPIError, match="buffer"):
            await anext(client.text_to_speech_stream("hi"))
        assert await client.text_to_speech("hi") is None


@pytest.mark.parametrize("streaming", [True, False])
async def test_pcm_calls_request_wav_but_voice_messages_keep_pcm(
    client, monkeypatch, streaming
):
    client.model.model_config.update(audio_format="pcm", streaming=streaming)
    async with local_synthesis(monkeypatch) as (release, requests):
        release.set()
        chunks = [c async for c in client.text_to_speech_stream("hi")]
        assert chunks == ([b"RIFF", b"tail"] if streaming else [b"RIFFtail"])
        record = await client.text_to_speech("hi")
        assert record.mime == "audio/pcm"
    params = [start["payload"]["parameters"] for start, _, _ in requests]
    assert [(p["format"], p["sample_rate"]) for p in params] == [
        ("wav", 22050),
        ("pcm", 22050),
    ]


@pytest.mark.parametrize("cancel", [False, True])
async def test_hangup_closes_socket_and_releases_slot(client, monkeypatch, cancel):
    closed = asyncio.Event()
    async with local_synthesis(monkeypatch, closed=closed):
        stream = client.text_to_speech_stream("hi")
        assert await anext(stream) == b"RIFF"
        if cancel:
            task = asyncio.create_task(anext(stream))
            await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            await stream.aclose()
        assert not model_clients._COSYVOICE_LOCK.locked()
        await asyncio.wait_for(closed.wait(), 2)


@pytest.mark.parametrize("cancel", [True, False])
async def test_cancel_or_timeout_waiting_for_slot_never_connects(
    client, monkeypatch, cancel
):
    waiting = asyncio.Event()

    class Slot(asyncio.Lock):
        async def acquire(self):
            if self.locked():
                waiting.set()
            return await super().acquire()

    lock = Slot()
    monkeypatch.setattr(model_clients, "_COSYVOICE_LOCK", lock)
    client.model.model_config["section_advanced"]["timeout"] = 1
    with patch.object(client.client, "ws_connect") as connect:
        async with lock:
            task = asyncio.create_task(anext(client.text_to_speech_stream("hi")))
            await asyncio.wait_for(waiting.wait(), 2)
            if cancel:
                task.cancel()
            with pytest.raises(
                asyncio.CancelledError if cancel else TimeoutError,
                match=None if cancel else "timed out after 1s",
            ):
                await asyncio.wait_for(task, 2)
            assert lock.locked()
        connect.assert_not_called()


async def test_timeout_is_rechecked_after_acquiring_slot(client, monkeypatch):
    payload = client._synthesis_options("hi", "wav")
    payload["timeout"] = 1
    monkeypatch.setattr(
        model_clients,
        "time",
        SimpleNamespace(monotonic=iter([100.0, 101.1]).__next__),
    )
    with (
        patch.object(client.client, "ws_connect") as connect,
        pytest.raises(TimeoutError, match="timed out after 1s"),
    ):
        await client._produce_audio(payload, lambda _: None)
    connect.assert_not_called()


async def test_timeout_after_partial_audio_closes_socket(client, monkeypatch):
    client.model.model_config["section_advanced"]["timeout"] = 1
    closed = asyncio.Event()
    async with local_synthesis(monkeypatch, closed=closed):
        stream = client.text_to_speech_stream("hi")
        assert await anext(stream) == b"RIFF"
        with pytest.raises(TimeoutError, match="timed out after 1s"):
            await asyncio.wait_for(anext(stream), 2)
        await asyncio.wait_for(closed.wait(), 2)
        assert not model_clients._COSYVOICE_LOCK.locked()


@pytest.mark.parametrize(
    "event,expected",
    [
        ("task-failed", "bad voice"),
        ("task-finished", "empty audio"),
        ("mismatch", "ID mismatch"),
        ("malformed", "Invalid CosyVoice event"),
        ("early-audio", "invalid audio"),
    ],
)
async def test_rejects_bad_start_without_submitting_text(
    client, monkeypatch, event, expected
):
    messages = []

    async def handle(ws, *args):
        request = json.loads(await ws.recv())
        header = {"task_id": request["header"]["task_id"], "event": event}
        if event == "mismatch":
            header.update(task_id="other", event="task-started")
        if event == "task-failed":
            header["error_message"] = "bad voice"
        if event == "early-audio":
            await ws.send(b"early")
        else:
            await ws.send(
                "bad json" if event == "malformed" else json.dumps({"header": header})
            )
        messages.extend([message async for message in ws])

    async with websockets.serve(handle, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(
            model_clients, "_resolve_ws_url", lambda *_: f"ws://127.0.0.1:{port}"
        )
        with pytest.raises(ProviderAPIError, match=expected):
            await anext(client.text_to_speech_stream("hi"))
    assert not messages
