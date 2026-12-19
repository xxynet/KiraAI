import asyncio
import base64
import json
import multiprocessing
import threading
from contextlib import aclosing, asynccontextmanager
from unittest.mock import Mock, patch

import pytest
import websockets

from core.provider import ModelInfo, ModelType, ProviderAPIError
from core.provider.src.aliyun_bailian import model_clients
from core.provider.src.aliyun_bailian.model_clients import BailianCosyVoiceTTSClient

pytestmark = pytest.mark.asyncio


@pytest.fixture
def client():
    return BailianCosyVoiceTTSClient(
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


@pytest.mark.parametrize("enabled", [True, False])
async def test_unsupported_region_fails_before_spawn(client, enabled):
    client.model.provider_config["region"] = "singapore"
    client.model.model_name = "cosyvoice-v3.5-plus"
    client.model.model_config["streaming"] = enabled
    with patch.object(multiprocessing, "get_context") as context:
        with pytest.raises(ProviderAPIError, match=r"cosyvoice-v3.5-plus.*singapore"):
            await anext(client.text_to_speech_stream("hi"))
        assert await client.text_to_speech("hi") is None
        context.assert_not_called()


@pytest.mark.parametrize(
    "model,expected",
    [
        ("cosyvoice-v1", [b"firstsecond"]),
        ("cosyvoice-v2", [b"first", b"second"]),
        ("cosyvoice-future", [b"first", b"second"]),
    ],
)
async def test_legacy_and_new_model_delivery(client, monkeypatch, model, expected):
    @asynccontextmanager
    async def worker(payload):
        assert payload["options"]["model"] == model
        assert payload["options"]["workspace"] == "ws-test"
        yield Mock(recv=Mock(side_effect=[b"first", b"second", None]))

    monkeypatch.setattr(client, "_synthesis_worker", worker)
    client.model.model_name = model
    assert [chunk async for chunk in client.text_to_speech_stream("hi")] == expected


async def test_model_specific_options(client):
    client.model.model_config["section_advanced"]["enable_markdown_filter"] = True
    client.model.model_name = "cosyvoice-v2"
    options = client._synthesis_options("你好")["options"]
    assert "additional_params" not in options
    assert (
        options["url"]
        == "wss://ws-test.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference"
    )
    client.model.model_name = "cosyvoice-v1"
    assert "language_hints" not in client._synthesis_options("你好")["options"]


@asynccontextmanager
async def local_synthesis(monkeypatch, *, fail=False, disconnect=False):
    """Run the actual SDK in the spawned worker against a local protocol peer."""
    release = asyncio.Event()
    requests = []

    async def handle(ws, *args):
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
        requests.append((start, text, finish))
        await ws.send(b"RIFF")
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
                await ws.send(b"\x00\xff" * 65536)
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


async def test_sdk_drains_large_tail_and_releases_slot_while_playback_pauses(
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
    options = client._synthesis_options(text)["options"]
    assert (
        options["url"]
        == "wss://ws-test.ap-southeast-1.maas.aliyuncs.com/api-ws/v1/inference"
    )
    async with (
        local_synthesis(monkeypatch) as (release, requests),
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
    assert start["payload"]["model"] == "cosyvoice-v3-flash"
    assert (
        start["payload"]["parameters"].items()
        >= {
            "voice": "custom",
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
    tail = b"tail"

    @asynccontextmanager
    async def worker(payload):
        yield Mock(recv=Mock(side_effect=[b"RIFF", tail, None]))

    monkeypatch.setattr(client, "_synthesis_worker", worker)
    client.model.model_config["streaming"] = False
    assert [chunk async for chunk in client.text_to_speech_stream("hi")] == [
        b"RIFFtail"
    ]
    tail = b"oversized"
    monkeypatch.setattr(model_clients, "_MAX_PENDING_AUDIO_BYTES", 8)
    with pytest.raises(ProviderAPIError, match="buffer"):
        await anext(client.text_to_speech_stream("hi"))
    assert await client.text_to_speech("hi") is None


@pytest.mark.parametrize("cancel", [False, True])
async def test_hangup_reaps_worker_and_releases_slot(client, monkeypatch, cancel):
    original = set(multiprocessing.active_children())
    async with local_synthesis(monkeypatch):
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
        assert not set(multiprocessing.active_children()) - original


async def test_cancel_while_waiting_for_slot_does_not_start_worker(client, monkeypatch):
    waiting = asyncio.Event()

    class Slot(asyncio.Lock):
        async def acquire(self):
            if self.locked():
                waiting.set()
            return await super().acquire()

    lock = Slot()
    monkeypatch.setattr(model_clients, "_COSYVOICE_LOCK", lock)
    async with lock:
        with patch.object(multiprocessing, "get_context") as context:
            task = asyncio.create_task(anext(client.text_to_speech_stream("hi")))
            await asyncio.wait_for(waiting.wait(), 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            context.assert_not_called()
        assert lock.locked()
    assert not lock.locked()


@pytest.mark.parametrize("timeout_first", [False, True])
async def test_cancel_during_spawn_reaps_worker(client, monkeypatch, timeout_first):
    loop = asyncio.get_running_loop()
    starting = asyncio.Event()
    release = threading.Event()
    proc = Mock()
    proc.pid = None

    def start():
        loop.call_soon_threadsafe(starting.set)
        assert release.wait(3), "process startup blocked the event loop"
        proc.pid = 123

    proc.start.side_effect = start
    proc.is_alive.side_effect = [True, False]
    ctx = multiprocessing.get_context("spawn")
    monkeypatch.setattr(ctx, "Process", Mock(return_value=proc))
    if timeout_first:
        monkeypatch.setattr(client, "_synthesis_options", lambda text: {"timeout": 0.1})
    task = asyncio.create_task(anext(client.text_to_speech_stream("hi")))
    try:
        await asyncio.wait_for(starting.wait(), 2)
        if timeout_first:
            # Expire the synthesis deadline while proc.start is still in flight.
            await asyncio.sleep(0.2)
        task.cancel()
        await asyncio.sleep(0.02)
        assert model_clients._COSYVOICE_LOCK.locked()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    proc.terminate.assert_called_once()
    proc.join.assert_called_once()
    assert not model_clients._COSYVOICE_LOCK.locked()


async def test_completed_clip_survives_cleanup_past_deadline(client, monkeypatch):
    @asynccontextmanager
    async def worker(payload):
        yield Mock(recv=Mock(side_effect=[b"clip", None]))
        await asyncio.sleep(payload["timeout"] + 0.05)

    monkeypatch.setattr(client, "_synthesis_worker", worker)
    monkeypatch.setattr(client, "_synthesis_options", lambda text: {"timeout": 0.3})
    record = await client.text_to_speech("hi")
    assert base64.b64decode(await record.to_base64()) == b"clip"


def _stall(payload, sender):
    import time

    time.sleep(10)


def _crash(payload, sender):
    sender.send(b"partial")
    sender.close()


async def test_timeout_and_unexpected_worker_exit(client, monkeypatch):
    monkeypatch.setattr(model_clients, "synthesize_cosyvoice", _stall)
    client.model.model_config["section_advanced"]["timeout"] = 1
    with pytest.raises(TimeoutError, match="timed out"):
        await anext(client.text_to_speech_stream("hi"))
    monkeypatch.setattr(model_clients, "synthesize_cosyvoice", _crash)
    client.model.model_config["section_advanced"]["timeout"] = 15
    stream = client.text_to_speech_stream("hi")
    assert await anext(stream) == b"partial"
    with pytest.raises(ProviderAPIError, match="before completion"):
        await anext(stream)


@pytest.mark.parametrize("failure", ["empty", "malformed", "invalid voice", "closed"])
async def test_worker_rejects_bad_audio_and_does_not_retry(client, failure):
    import dashscope

    sender = Mock()
    with (
        patch.object(dashscope, "api_key", None),
        patch("dashscope.audio.tts_v2.SpeechSynthesizer.call", autospec=True) as call,
    ):

        def synthesize(synthesizer, text):
            if failure == "invalid voice":
                raise ValueError(failure)
            callback = synthesizer.callback
            if failure == "closed":
                synthesizer.on_close(None, 1000, "")
                return
            callback.on_data(b"" if failure == "empty" else "bad")
            callback.on_complete()

        call.side_effect = synthesize
        model_clients.synthesize_cosyvoice(client._synthesis_options("hi"), sender)
        call.assert_called_once()
        sender.send.assert_called_once()
        expected = "before completion" if failure == "closed" else "invalid"
        assert expected in sender.send.call_args.args[0]
        sender.close.assert_called_once()
