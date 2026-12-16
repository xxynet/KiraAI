import json
from pathlib import Path

import httpx
import pytest

from core.config.config_field import build_fields
from core.provider import ModelInfo, ModelType
from core.provider.src.volcengine import model_clients as volc_mod
from core.provider.src.volcengine.model_clients import VolcengineVideoClient

SCHEMA_PATH = Path(volc_mod.__file__).with_name("schema.json")


def _client(model_config: dict | None = None) -> VolcengineVideoClient:
    return VolcengineVideoClient(
        ModelInfo(
            model_type=ModelType.VIDEO, model_id="seedance-1", model_name="seedance-1",
            provider_id="volcengine", provider_name="Volcengine",
            provider_config={"api_key": "test-key"}, model_config=model_config or {},
        )
    )


def test_volcengine_video_schema_and_resolve_timeout():
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    video_timeout = schema["model_config"]["video"]["timeout"]
    field = {f.key: f.to_dict() for f in build_fields(schema["model_config"]["video"])}["timeout"]
    assert (field["type"], field["default"], video_timeout["min"]) == ("integer", 300, 1)
    assert field["locales"]["en"]["name"] == "Timeout"

    for cfg, override, expected in [
        ({}, None, 300.0), ({"timeout": 180}, None, 180.0), ({"video": {"timeout": 420}}, None, 420.0),
        ({"timeout": 180}, 90, 90.0), ({"timeout": None}, None, 300.0), ({"timeout": 0}, None, 300.0),
        ({"timeout": -5}, None, 300.0), ({"timeout": True}, None, 300.0),
        ({"timeout": "bad"}, None, 300.0), ({"timeout": float("inf")}, None, 300.0),
        ({"timeout": 10**400}, None, 300.0),
    ]:
        assert _client(cfg)._resolve_timeout(override) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(("cfg", "succeed_after", "expect_timeout"), [({}, 45.0, False), ({"timeout": 5}, 10.0, True)])
async def test_volcengine_video_polling_respects_timeout(start_client, monkeypatch, cfg, succeed_after, expect_timeout):
    now, slept, client_timeouts, real_client = 0.0, [], [], httpx.AsyncClient

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            return httpx.Response(200, json={"id": "task-1"})
        if now >= succeed_after:
            return httpx.Response(200, json={"status": "succeeded", "content": {"video_url": "https://v.test/a.mp4"}})
        return httpx.Response(200, json={"status": "running"})

    async def fake_sleep(seconds: float) -> None:
        nonlocal now
        slept.append(seconds)
        now += seconds

    def make_client(**kw):
        client_timeouts.append(kw.get("timeout"))
        return real_client(transport=httpx.MockTransport(handler), **kw)

    monkeypatch.setattr(volc_mod.time, "monotonic", lambda: now)
    monkeypatch.setattr(volc_mod.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(volc_mod.httpx, "AsyncClient", make_client)

    client = await start_client(_client(cfg))
    if expect_timeout:
        with pytest.raises(TimeoutError, match="timed out after 5.0s"):
            await client.generate_video("prompt")
        assert sum(slept) == 5.0 and client_timeouts == [5.0]
    else:
        assert (await client.generate_video("prompt")).file == "https://v.test/a.mp4"
        assert now >= 45.0 and client_timeouts == [30.0]


@pytest.mark.asyncio
async def test_volcengine_video_polling_bounds_slow_get_by_remaining_deadline(start_client, monkeypatch):
    now, real_client = 0.0, httpx.AsyncClient
    wait_timeouts: list[float] = []

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal now
        if req.method == "POST":
            return httpx.Response(200, json={"id": "task-1"})
        now += 6.0
        return httpx.Response(200, json={"status": "running"})

    async def fake_wait_for(coro, timeout):
        wait_timeouts.append(timeout)
        return await coro

    monkeypatch.setattr(volc_mod.time, "monotonic", lambda: now)
    monkeypatch.setattr(volc_mod.asyncio, "wait_for", fake_wait_for)
    monkeypatch.setattr(volc_mod.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))

    client = await start_client(_client({"timeout": 5}))
    with pytest.raises(TimeoutError, match="timed out after 5.0s"):
        await client.generate_video("prompt")
    assert wait_timeouts == [5.0]


@pytest.mark.asyncio
async def test_video_timeout_override_is_confined_to_one_call(start_client, monkeypatch):
    timeouts = []
    real_client = httpx.AsyncClient

    def handler(request):
        timeouts.append(request.extensions["timeout"]["read"])
        if request.method == "POST":
            return httpx.Response(200, json={"id": "task"})
        return httpx.Response(200, json={
            "status": "succeeded", "content": {"video_url": "https://v.test/a.mp4"},
        })

    monkeypatch.setattr(
        volc_mod.httpx, "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    client = await start_client(_client({"timeout": 15}))
    transport = client.client
    await client.generate_video("first", timeout=3)
    await client.generate_video("second")
    assert client.client is transport
    assert timeouts == [3, 3, 15, 15]
