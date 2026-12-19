import asyncio
import base64
import json
import multiprocessing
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


@pytest.mark.parametrize(
    "model,beijing,singapore",
    [
        ("cosyvoice-v2", True, False),
        ("cosyvoice-v3-flash", True, True),
        ("cosyvoice-v3-plus", True, True),
        ("cosyvoice-v3.5-flash", True, False),
        ("cosyvoice-v3.5-plus", True, False),
        ("cosyvoice-v1", False, False),
        ("cosyvoice-unknown", False, False),
    ],
)
async def test_regions_and_workspace_urls(client, model, beijing, singapore):
    client.model.model_name = model
    for region, location, enabled in (
        ("beijing", "cn-beijing", beijing),
        ("singapore", "ap-southeast-1", singapore),
    ):
        client.model.provider_config["region"] = region
        assert client.streaming_enabled is enabled
        options = client._synthesis_options("你好")["options"]
        assert (
            options["url"]
            == f"wss://ws-test.{location}.maas.aliyuncs.com/api-ws/v1/inference"
        )
        assert options["workspace"] == "ws-test"
        assert options["model"] == model
        if model == "cosyvoice-v1":
            assert "language_hints" not in options


@asynccontextmanager
async def local_synthesis(monkeypatch, *, fail=False):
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


@pytest.mark.parametrize("mode", ["stream", "disabled", "record"])
async def test_sdk_delivery_and_parameters(client, monkeypatch, mode):
    client.model.provider_config["region"] = "singapore"
    client.model.model_config.update(
        streaming=mode != "disabled",
        volume=0,
        speech_rate=1.2,
        pitch_rate=0.9,
        dialect="四川话",
        instruction="请用四川话表达。",
        section_advanced={"timeout": 15, "enable_markdown_filter": True},
    )
    text = "  你好。再见。  "
    tail = b"\x00\xff" * 65536
    async with local_synthesis(monkeypatch) as (release, requests):
        if mode == "stream":
            async with aclosing(client.text_to_speech_stream(text)) as stream:
                assert await anext(stream) == b"RIFF"
                release.set()
                assert [chunk async for chunk in stream] == [tail]
        else:
            release.set()
            if mode == "disabled":
                assert [
                    chunk async for chunk in client.text_to_speech_stream(text)
                ] == [b"RIFF" + tail]
            else:
                record = await client.text_to_speech(text)
                assert record.mime == "audio/wav"
                assert base64.b64decode(await record.to_base64()) == b"RIFF" + tail

    ((start, content, finish),) = requests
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


@pytest.mark.parametrize("streaming", [True, False])
async def test_partial_failure_is_not_retried_or_sent_as_a_clip(
    client, monkeypatch, streaming
):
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
    lock = asyncio.Lock()
    monkeypatch.setattr(model_clients, "_COSYVOICE_LOCK", lock)
    async with lock:
        with patch.object(multiprocessing, "get_context") as context:
            task = asyncio.create_task(anext(client.text_to_speech_stream("hi")))
            await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            context.assert_not_called()
        assert lock.locked()
    assert not lock.locked()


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
        patch("dashscope.audio.tts_v2.SpeechSynthesizer") as sdk,
    ):

        def synthesize(*args, **kwargs):
            if failure == "invalid voice":
                raise ValueError(failure)
            callback = sdk.call_args.kwargs["callback"]
            if failure == "closed":
                callback.on_close()
                return
            callback.on_data(b"" if failure == "empty" else "bad")
            callback.on_complete()

        sdk.return_value.call.side_effect = synthesize
        model_clients.synthesize_cosyvoice(client._synthesis_options("hi"), sender)
        sdk.return_value.call.assert_called_once()
        sender.send.assert_called_once()
        expected = "before completion" if failure == "closed" else "invalid"
        assert expected in sender.send.call_args.args[0]
        sender.close.assert_called_once()
