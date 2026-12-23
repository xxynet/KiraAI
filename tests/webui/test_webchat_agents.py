import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
from core.agent.tool import ToolSet
from core.provider import LLMStreamChunk
from tests.agent.test_agent_stream import model as stream_model
from tests.agent.test_subagents import agents, RecordingTool  # noqa: F401
from webui.routes.auth import require_auth
from webui.routes.webchat_agents import WebChatAgentRoutes


@pytest.fixture
async def web_agents(agents, tmp_path):
    manager, sessions, _, _ = agents
    scope = await sessions.get_session("webchat:dm:admin", ensure_session=True)
    client = stream_model()

    async def stream(request):
        yield LLMStreamChunk(delta_reasoning="Thinking")
        yield LLMStreamChunk(delta_text="Answer", is_final=True)

    client.chat_stream = stream
    manager.provider_manager = SimpleNamespace(get_default_llm=lambda: client)
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    preset = await manager.presets.save(SubAgentPreset(name="Helper", instruction="Help", instruction_source="custom"))
    lifecycle = SimpleNamespace(
        subagent_manager=manager,
        webchat=SimpleNamespace(adapter=SimpleNamespace(SID=scope.sid)),
        tool_manager=SimpleNamespace(build_tool_set=lambda: ToolSet()),
        plugin_context=SimpleNamespace(get_plugin_inst=lambda _: None),
        mcp_manager=None,
        kira_config=Mock(get=Mock(return_value={}), get_config=Mock(return_value=None)),
    )
    routes = WebChatAgentRoutes(FastAPI(), lifecycle)
    routes.register()
    return routes, manager, sessions, scope, preset, client


@pytest.mark.anyio
async def test_authenticated_scoped_routes_create_empty_chat_send_restore_and_delete(web_agents):
    routes, manager, sessions, scope, preset, model = web_agents
    async with AsyncClient(transport=ASGITransport(routes.app), base_url="http://test") as client:
        assert (await client.get("/api/webchat/agents")).status_code == 401
        routes.app.dependency_overrides[require_auth] = lambda: "admin"
        response = await client.post("/api/webchat/agents", json={"title": "Chat", "preset_id": preset["id"]})
        assert response.status_code == 200
        identity = response.json()["id"]
        assert response.json()["status"] == "idle"
        assert response.json()["parent_id"] == scope.internal_id
        assert not manager._can_manage(await sessions.resolve_session(identity), "foreign")
        assert (await client.get(f"/api/webchat/agents/{identity}")).json()["messages"] == []
        assert manager._agents[identity].task is None
        assert (await client.post(f"/api/webchat/agents/{identity}/messages", json={"text": "Hi", "source": "agent"})).status_code == 422
        assert (await client.post(f"/api/webchat/agents/{identity}/messages", json={"text": "Hi"})).status_code == 200
        assert (await manager.wait(identity, timeout=2))["status"] == "done"
        snapshot = (await client.get(f"/api/webchat/agents/{identity}")).json()
        assert [message["content"] for message in snapshot["messages"]] == ["Hi", "Answer"]
        assert snapshot["messages"][0]["_extra"]["subagent_input"] == {"source": "user"}
        assert snapshot["messages"][1]["reasoning_content"] == "Thinking"
        manager.event_bus.publish.assert_not_awaited()
        manager._agents.clear()
        restored = (await client.get(f"/api/webchat/agents/{identity}")).json()
        assert restored == snapshot
        assert (await client.post(f"/api/webchat/agents/{identity}/messages", json={"text": "Again"})).status_code == 200
        await manager.wait(identity, timeout=2)
        assert len((await client.get(f"/api/webchat/agents/{identity}")).json()["messages"]) == 4
        other = await sessions.get_session("test:dm:other", ensure_session=True)
        foreign = await manager.spawn(None, permission_session=other, title="Private")
        for method, path in [("GET", ""), ("DELETE", ""), ("POST", "/interrupt"), ("POST", "/messages")]:
            assert (await client.request(method, f"/api/webchat/agents/{foreign['id']}{path}", json={"text": "Intrude"})).status_code == 404
        assert {item["id"] for item in (await client.get("/api/webchat/agents")).json()["agents"]} == {identity}
        assert (await client.delete(f"/api/webchat/agents/{identity}")).status_code == 200
        assert (await client.get(f"/api/webchat/agents/{identity}")).status_code == 404
    model.chat.assert_not_awaited()


@pytest.mark.anyio
async def test_live_snapshots_stable_ids_queued_user_input_and_agent_notification(web_agents):
    routes, manager, _, scope, _, model = web_agents
    arrived, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def stream(request):
        nonlocal calls
        calls += 1
        yield LLMStreamChunk(delta_text="First")
        if calls == 1:
            arrived.set()
            await release.wait()
        yield LLMStreamChunk(delta_text=" second", is_final=True)

    model.chat_stream = stream
    info = await manager.spawn("Delegated", parent_id=scope.internal_id)
    await asyncio.wait_for(arrived.wait(), 2)
    snapshot = await manager.conversation(info["id"], caller_id=scope.internal_id)
    partial = snapshot["messages"][-1]
    assert partial["content"] == "First"
    assert partial["_extra"]["status"] == "streaming"
    response = await routes.events(Mock(is_disconnected=AsyncMock(return_value=False)), info["id"])
    first = await anext(response.body_iterator)
    assert json.loads(first.removeprefix("data: "))["conversation"]["id"] == info["id"]
    await manager.followup(info["id"], "User followup", caller_id=scope.internal_id, source="user")
    second = await asyncio.wait_for(anext(response.body_iterator), 2)
    snapshot = json.loads(second.removeprefix("data: "))["conversation"]
    assert [message["content"] for message in snapshot["messages"]] == ["Delegated", "First", "User followup"]
    await response.body_iterator.aclose()
    release.set()
    assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
    snapshot = await manager.conversation(info["id"], caller_id=scope.internal_id)
    messages = snapshot["messages"]
    assert [message["content"] for message in messages] == ["Delegated", "First second", "User followup", "First second"]
    assert messages[1]["_extra"]["llm_message_id"] == partial["_extra"]["llm_message_id"]
    assert messages[1]["_extra"].get("status") != "streaming"
    assert len({message["_extra"]["llm_message_id"] for message in messages}) == 4
    assert manager.event_bus.publish.await_count == 1


@pytest.mark.anyio
@pytest.mark.parametrize("memory_limit", [1, 10])
async def test_followup_preserves_message_order_during_and_after_reply(web_agents, memory_limit):
    _, manager, sessions, scope, _, model = web_agents
    sessions.kira_config["bot_config"]["bot"]["max_memory_length"] = memory_limit
    arrived, release = asyncio.Event(), asyncio.Event()
    calls = 0
    requests = []

    async def stream(request):
        nonlocal calls
        calls += 1
        requests.append([message.content for message in request.messages if message.role != "system"])
        yield LLMStreamChunk(delta_text=f"Reply {calls}")
        if calls == 2:
            arrived.set()
            await release.wait()
        yield LLMStreamChunk(is_final=True)

    model.chat_stream = stream
    info = await manager.spawn("First", parent_id=scope.internal_id, source="user")
    await manager.wait(info["id"], timeout=2)
    first = await manager.conversation(info["id"], caller_id=scope.internal_id)
    await manager.followup(info["id"], "Second", caller_id=scope.internal_id, source="user")
    await asyncio.wait_for(arrived.wait(), 2)
    live = await manager.conversation(info["id"], caller_id=scope.internal_id)
    assert [message["content"] for message in live["messages"]] == ["First", "Reply 1", "Second", "Reply 2"]
    assert live["messages"][:2] == first["messages"]
    release.set()
    await manager.wait(info["id"], timeout=2)
    complete = await manager.conversation(info["id"], caller_id=scope.internal_id)
    expected = ["First", "Reply 1", "Second", "Reply 2"]
    assert [message["content"] for message in complete["messages"]] == expected
    assert complete["messages"][-1]["_extra"]["llm_message_id"] == live["messages"][-1]["_extra"]["llm_message_id"]
    manager._agents.clear()
    assert await manager.conversation(info["id"], caller_id=scope.internal_id) == complete
    await manager.followup(info["id"], "Third", caller_id=scope.internal_id, source="user")
    await manager.wait(info["id"], timeout=2)
    assert requests[-1] == expected + ["Third"]
    complete = await manager.conversation(info["id"], caller_id=scope.internal_id)
    assert [message["content"] for message in complete["messages"]] == expected + ["Third", "Reply 3"]
    manager._agents.clear()
    assert await manager.conversation(info["id"], caller_id=scope.internal_id) == complete


@pytest.mark.anyio
@pytest.mark.parametrize("fail", [False, True])
async def test_partial_output_survives_stop_or_stream_read_error(web_agents, fail):
    _, manager, _, scope, _, model = web_agents
    arrived, release = asyncio.Event(), asyncio.Event()

    async def stream(request):
        yield LLMStreamChunk(delta_text="Retained partial", delta_reasoning="Reasoning")
        arrived.set()
        await release.wait()
        if fail:
            raise RuntimeError("response body failed")
        yield LLMStreamChunk(delta_text="discard", is_final=True)

    model.chat_stream = stream
    info = await manager.spawn("Question", permission_session=scope, source="user")
    await asyncio.wait_for(arrived.wait(), 2)
    if not fail:
        await manager.interrupt(info["id"], caller_id=scope.internal_id)
    release.set()
    result = await manager.wait(info["id"], timeout=2)
    assert result["status"] == ("error" if fail else "stopped")
    if fail:
        assert result["error"] == "response body failed"
    manager._agents.clear()
    snapshot = await manager.conversation(info["id"], caller_id=scope.internal_id)
    assert snapshot["messages"][-1]["content"] == "Retained partial"
    assert snapshot["messages"][-1]["reasoning_content"] == "Reasoning"
    assert snapshot["messages"][-1]["_extra"]["status"] == ("error" if fail else "stopped")
    manager.event_bus.publish.assert_not_awaited()


@pytest.mark.anyio
async def test_agent_presets_include_configured_model_names(web_agents):
    routes, manager, _, _, default, _ = web_agents
    routes.lifecycle.kira_config.get.return_value = {
        "provider": {
            "model_config_version": 2,
            "model_config": {
                "llm": {
                    "stable-id": {"model_name": "gpt-test", "legacy_ids": ["legacy-id"]}
                }
            },
        }
    }
    routes.app.dependency_overrides[require_auth] = lambda: "admin"
    references = {
        "provider:stable-id": "gpt-test",
        "provider:legacy-id": "gpt-test",
        "provider:removed-id": None,
    }
    for reference in references:
        await manager.presets.save(SubAgentPreset(name=reference, model=reference))

    async with AsyncClient(
        transport=ASGITransport(routes.app), base_url="http://test"
    ) as client:
        response = await client.get("/api/webchat/agents/presets")
    assert response.status_code == 200
    names = {item["model"]: item["model_name"] for item in response.json()["presets"]}
    assert names == {default["model"]: None, **references}


@pytest.mark.anyio
async def test_preset_and_tool_permissions_use_webchat_scope(web_agents):
    routes, manager, _, scope, preset, _ = web_agents
    await manager.presets.replace_scopes({preset["id"]: {"deny": [scope.sid]}})
    routes.app.dependency_overrides[require_auth] = lambda: "admin"
    async with AsyncClient(transport=ASGITransport(routes.app), base_url="http://test") as client:
        assert (await client.get("/api/webchat/agents/presets")).json() == {"presets": []}
        assert (await client.post("/api/webchat/agents", json={"title": "Denied", "preset_id": preset["id"]})).status_code == 403
    from core.agent.func_tool_manager import FuncToolManager

    allowed, blocked, disabled = RecordingTool(), RecordingTool(), RecordingTool()
    allowed.name, blocked.name, disabled.name = "allowed", "blocked", "disabled"
    routes.lifecycle.tool_manager = FuncToolManager()
    routes.lifecycle.tool_manager.tool_set.add(allowed, blocked, disabled)
    routes.lifecycle.tool_manager.unregister_tool("disabled")
    routes.lifecycle.mcp_manager = SimpleNamespace(
        get_tool_server_map=lambda: {"blocked": "private"}, is_server_allowed=lambda server, sid: False,
    )
    assert [tool.name for tool in routes.tools(scope).tools] == ["allowed"]


@pytest.mark.anyio
async def test_failed_turn_initialization_keeps_the_accepted_user_input(web_agents):
    routes, manager, _, scope, preset, _ = web_agents
    from webui.routes.webchat_agents import AgentConversationCreate, AgentConversationInput

    info = await routes.create(AgentConversationCreate(title="Chat", preset_id=preset["id"]))
    manager.provider_manager.get_default_llm = lambda: None
    await routes.send(info["id"], AgentConversationInput(text="Keep my question"))
    assert (await manager.wait(info["id"], timeout=2))["status"] == "error"
    snapshot = await manager.conversation(info["id"], caller_id=scope.internal_id)
    assert [message["content"] for message in snapshot["messages"]] == ["Keep my question"]
    assert "No default LLM" in snapshot["error"]


@pytest.mark.anyio
async def test_disabled_preset_provider_returns_503_without_creating_a_session(web_agents):
    from core.provider.provider_manager import ProviderManager

    routes, manager, _, scope, preset, _ = web_agents
    disabled = object.__new__(ProviderManager)
    disabled.kira_config = {"providers": {"disabled": {"status": "disabled"}}}
    manager.provider_manager.get_model_client = disabled.get_model_client
    config = manager.presets.get(preset["id"]).model_copy(update={"model": "disabled:model"})
    await manager.presets.save(config, preset["id"])
    routes.app.dependency_overrides[require_auth] = lambda: "admin"
    async with AsyncClient(transport=ASGITransport(routes.app), base_url="http://test") as client:
        response = await client.post("/api/webchat/agents", json={"title": "Chat", "preset_id": preset["id"]})
    assert response.status_code == 503
    assert response.json()["detail"] == "Provider disabled is disabled"
    assert await manager.list_agents(caller_id=scope.internal_id) == []


@pytest.mark.anyio
async def test_disabled_default_provider_on_restore_returns_503(web_agents):
    from core.provider import ProviderAPIError

    routes, manager, _, scope, _, _ = web_agents
    info = await manager.spawn(None, permission_session=scope, source="user")
    manager._agents.clear()
    manager.provider_manager.get_default_llm = Mock(side_effect=ProviderAPIError("Provider disabled is disabled"))
    routes.app.dependency_overrides[require_auth] = lambda: "admin"
    async with AsyncClient(transport=ASGITransport(routes.app), base_url="http://test") as client:
        response = await client.post(f"/api/webchat/agents/{info['id']}/messages", json={"text": "Hi"})
    assert response.status_code == 503
    assert response.json()["detail"] == "Provider disabled is disabled"


@pytest.mark.anyio
async def test_provider_disabled_after_creation_is_visible_in_conversation(web_agents):
    from core.provider.provider_manager import ProviderManager
    from webui.routes.webchat_agents import AgentConversationCreate, AgentConversationInput

    routes, manager, _, scope, preset, _ = web_agents
    info = await routes.create(AgentConversationCreate(title="Chat", preset_id=preset["id"]))
    config = manager.presets.get(preset["id"]).model_copy(update={"model": "disabled:model"})
    await manager.presets.save(config, preset["id"])
    disabled = object.__new__(ProviderManager)
    disabled.kira_config = {"providers": {"disabled": {"status": "disabled"}}}
    manager.provider_manager.get_model_client = disabled.get_model_client
    await routes.send(info["id"], AgentConversationInput(text="Hi"))
    assert (await manager.wait(info["id"], timeout=2))["status"] == "error"
    snapshot = await manager.conversation(info["id"], caller_id=scope.internal_id)
    assert snapshot["error"] == "Provider disabled is disabled"
    assert snapshot["messages"][0]["content"] == "Hi"


@pytest.mark.anyio
@pytest.mark.parametrize("with_text", [False, True])
async def test_agent_attachments_reach_model_restore_and_scope_media(
    web_agents, tmp_path, monkeypatch, with_text
):
    import io
    import base64
    from unittest.mock import MagicMock
    from PIL import Image
    from core.chat import message_elements, message_history
    from core.provider.openai_compatible import OpenAICompatibleLLMClient
    from core.utils import media_refs
    import webui.routes.webchat_agents as route_module

    for module in (message_elements, message_history, media_refs, route_module):
        monkeypatch.setattr(module, "get_data_path", lambda: tmp_path)
    routes, manager, _, scope, preset, model = web_agents
    requests = []
    from core.provider import ModelType, ProviderManager

    providers = object.__new__(ProviderManager)
    providers.kira_config = {"providers": {}}
    providers._providers = {}
    monkeypatch.setattr(providers, "_require_provider_available", lambda _: SimpleNamespace(
        models={ModelType.LLM: OpenAICompatibleLLMClient},
    ))
    monkeypatch.setattr(providers, "get_model_info", lambda *args: model.model)
    manager.provider_manager.get_default_llm = lambda: providers.get_model_client(
        model.model.provider_id, model.model.model_id, ModelType.LLM,
    )
    sdk = MagicMock()

    async def events():
        yield SimpleNamespace(
            choices=[SimpleNamespace(
                delta=SimpleNamespace(content="Read", tool_calls=None),
                finish_reason="stop",
            )],
        )

    async def create(**payload):
        requests.append(payload["messages"])
        response = MagicMock()
        response.__aiter__.side_effect = events
        return response

    sdk.chat.completions.create = AsyncMock(side_effect=create)
    sdk.close = AsyncMock()
    monkeypatch.setattr(OpenAICompatibleLLMClient, "_build_client", lambda self: sdk)
    try:
        buffer = io.BytesIO()
        Image.new("RGB", (2, 2), "red").save(buffer, format="PNG")
        image = buffer.getvalue()
        routes.app.dependency_overrides[require_auth] = lambda: "admin"
        async with AsyncClient(
            transport=ASGITransport(routes.app), base_url="http://test"
        ) as client:
            info = (
                await client.post(
                    "/api/webchat/agents",
                    json={"title": "Files", "preset_id": preset["id"]},
                )
            ).json()
            identity = info["id"]
            upload = await client.post(
                f"/api/webchat/agents/{identity}/messages/upload",
                data={
                    "text": "Read these" if with_text else "",
                    "kinds": ["image", "file"],
                },
                files=[
                    ("files", ("sample.png", image, "image/png")),
                    ("files", ("notes.txt", b"actual file contents", "text/plain")),
                ],
            )
            assert upload.status_code == 200, upload.text
            assert (await manager.wait(identity, timeout=2))["status"] == "done"
            content = next(
                message["content"] for message in requests[0] if message["role"] == "user"
            )
            image_url = next(
                part for part in content if part["type"] == "image_url"
            )["image_url"]["url"]
            assert image_url == "data:image/png;base64," + base64.b64encode(image).decode()
            image_text = next(
                part["text"] for part in content
                if part["type"] == "text" and part["text"].startswith("[Image,")
            )
            image_path = f"data/workspaces/webchat_dm_admin/attachments/{identity}/sample.png"
            assert image_text == f"[Image, file_path: {image_path}]"
            assert (tmp_path / image_path.removeprefix("data/")).read_bytes() == image
            file_text = next(
                part["text"]
                for part in content
                if part["type"] == "text" and part["text"].startswith("[File name:")
            )
            cached_path = file_text.split("file_path: ")[1][:-1]
            assert cached_path == f"data/workspaces/webchat_dm_admin/attachments/{identity}/notes.txt"
            assert (
                tmp_path / cached_path.removeprefix("data/")
            ).read_bytes() == b"actual file contents"
            snapshot = (await client.get(f"/api/webchat/agents/{identity}")).json()
            message = snapshot["messages"][0]
            assert message["_extra"]["display_text"] == ("Read these" if with_text else "")
            assert [item["type"] for item in message["_extra"]["attachments"]] == [
                "image",
                "file",
            ]
            message_id = message["_extra"]["llm_message_id"]
            base = f"/api/webchat/agents/{identity}/messages/{message_id}/media"
            assert (await client.get(base, params={"element_path": "0"})).content == image
            assert (
                await client.get(base, params={"element_path": "1"})
            ).content == b"actual file contents"
            assert (await client.get(base, params={"element_path": "2"})).status_code == 404
            assert (
                await client.get(base, params={"element_path": "../0"})
            ).status_code == 400
            other = await manager.spawn(None, permission_session=scope)
            assert (
                await client.get(
                    base.replace(identity, other["id"]), params={"element_path": "0"}
                )
            ).status_code == 404
            manager._agents.clear()
            assert (await client.get(f"/api/webchat/agents/{identity}")).json() == snapshot
            assert (
                await client.get(base, params={"element_path": "1"})
            ).content == b"actual file contents"
        manager.event_bus.publish.assert_not_awaited()
    finally:
        await providers.terminate()
    sdk.close.assert_awaited_once()


@pytest.mark.anyio
async def test_agent_upload_validation_does_not_submit_input(web_agents, monkeypatch):
    import webui.routes.webchat_media as media

    routes, manager, sessions, scope, _, _ = web_agents
    info = await manager.spawn(None, permission_session=scope)
    other = await sessions.get_session("test:dm:private", ensure_session=True)
    foreign = await manager.spawn(None, permission_session=other)
    routes.app.dependency_overrides[require_auth] = lambda: "admin"
    async with AsyncClient(
        transport=ASGITransport(routes.app), base_url="http://test"
    ) as client:
        path = f"/api/webchat/agents/{info['id']}/messages/upload"
        files = [("files", ("a.txt", b"hello", "text/plain"))]
        assert (await client.post(path, data={"kinds": "image"}, files=files)).json()[
            "detail"
        ] == "invalid_image"
        assert (
            await client.post(path, data={"kinds": "file"}, files=files * 2)
        ).status_code == 400
        assert (
            await client.post(path, data={"kinds": "other"}, files=files)
        ).status_code == 422
        assert (
            await client.post(
                path.replace(info["id"], foreign["id"]),
                data={"kinds": "file"},
                files=files,
            )
        ).status_code == 404
        monkeypatch.setattr(media, "MAX_ATTACHMENT_BYTES", 3)
        assert (
            await client.post(path, data={"kinds": "file"}, files=files)
        ).status_code == 413
    assert (await manager.conversation(info["id"], caller_id=scope.internal_id))[
        "messages"
    ] == []


@pytest.mark.anyio
@pytest.mark.parametrize("stop", [False, True])
async def test_tool_progress_multi_call_failure_and_restore(web_agents, stop):
    routes, manager, _, scope, _, model = web_agents
    entered, release = asyncio.Event(), asyncio.Event()
    tool = RecordingTool()

    async def execute(event):
        entered.set()
        await release.wait()
        return "First result"

    tool.execute = execute
    calls = 0

    async def stream(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            yield LLMStreamChunk(
                tool_calls_delta=[
                    {
                        "id": "first-call",
                        "type": "function",
                        "function": {"name": "record", "arguments": "{}"},
                    },
                    {
                        "id": "second-call",
                        "type": "function",
                        "function": {
                            "name": "missing",
                            "arguments": '{"key": "value"}',
                        },
                    },
                ],
                is_final=True,
            )
        else:
            yield LLMStreamChunk(delta_text="Finished", is_final=True)

    model.chat_stream = stream
    info = await manager.spawn(
        "Use tools",
        parent_id=scope.internal_id,
        parent_tools=ToolSet([tool]),
        source="user",
    )
    await asyncio.wait_for(entered.wait(), 2)
    live = await manager.conversation(info["id"], caller_id=scope.internal_id)
    partial = live["messages"][-1]
    assert partial["_extra"]["tool_status"] == {
        "first-call": "running", "second-call": "pending",
    }
    assert [call["id"] for call in partial["tool_calls"]] == ["first-call", "second-call"]
    if stop:
        await manager.interrupt(info["id"], caller_id=scope.internal_id)
    else:
        release.set()
    assert (await manager.wait(info["id"], timeout=2))["status"] == (
        "stopped" if stop else "done"
    )
    snapshot = await manager.conversation(info["id"], caller_id=scope.internal_id)
    assistant = next(
        message for message in snapshot["messages"] if message["role"] == "assistant"
    )
    assert assistant["_extra"]["llm_message_id"] == partial["_extra"]["llm_message_id"]
    assert assistant["_extra"]["tool_status"] == {
        "first-call": "stopped" if stop else "complete", "second-call": "stopped" if stop else "error",
    }
    assert assistant["tool_calls"] == partial["tool_calls"]
    results = {message["tool_call_id"]: message["content"] for message in snapshot["messages"] if message["role"] == "tool"}
    if stop:
        assert results["first-call"].startswith("aborted by user after ")
        assert results["second-call"] == "aborted by user before execution"
    else:
        assert results["first-call"] == "First result"
        assert "not implemented" in results["second-call"]
    assert len(
        [message for message in snapshot["messages"] if message["role"] == "tool"]
    ) == 2
    manager._agents.clear()
    assert (
        await manager.conversation(info["id"], caller_id=scope.internal_id) == snapshot
    )
    if stop:
        requests = []

        async def resumed(request):
            requests.append(request)
            yield LLMStreamChunk(delta_text="Resumed", is_final=True)

        model.chat_stream = resumed
        await manager.followup(info["id"], "Continue", caller_id=scope.internal_id, source="user", tools=ToolSet([tool]))
        await manager.wait(info["id"], timeout=2)
        prior = next(message for message in requests[0].messages if message.role == "assistant" and message.tool_calls)
        assert [call["id"] for call in prior.tool_calls] == ["first-call", "second-call"]
        saved = await manager.conversation(info["id"], caller_id=scope.internal_id)
        original = next(message for message in saved["messages"] if message["_extra"]["llm_message_id"] == assistant["_extra"]["llm_message_id"])
        assert original["tool_calls"] == partial["tool_calls"]
    manager.event_bus.publish.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("cancel", [False, True])
async def test_tool_results_are_visible_before_batch_finishes_and_survive_cancel(web_agents, cancel):
    _, manager, _, scope, _, model = web_agents
    entered, release = asyncio.Event(), asyncio.Event()
    tool = RecordingTool()
    invocations = 0
    requests = 0

    async def execute(event):
        nonlocal invocations
        invocations += 1
        if invocations == 2:
            entered.set()
            await release.wait()
        return f"Result {invocations}"

    async def stream(request):
        nonlocal requests
        requests += 1
        if requests == 1:
            yield LLMStreamChunk(tool_calls_delta=[
                {"id": identity, "type": "function", "function": {"name": "record", "arguments": "{}"}}
                for identity in ("first", "second")
            ], is_final=True)
        else:
            yield LLMStreamChunk(delta_text="Done", is_final=True)

    tool.execute = execute
    model.chat_stream = stream
    info = await manager.spawn("Run both", parent_id=scope.internal_id, source="user", parent_tools=ToolSet([tool]))
    await asyncio.wait_for(entered.wait(), 2)
    live = await manager.conversation(info["id"], caller_id=scope.internal_id)
    assistant = next(message for message in live["messages"] if message["role"] == "assistant")
    assert assistant["_extra"]["tool_status"] == {"first": "complete", "second": "running"}
    assert [call["id"] for call in assistant["tool_calls"]] == ["first", "second"]
    results = [message for message in live["messages"] if message["role"] == "tool"]
    assert [(message["tool_call_id"], message["content"]) for message in results] == [("first", "Result 1")]
    if cancel:
        await manager.shutdown(timeout=0)
    else:
        release.set()
        await manager.wait(info["id"], timeout=2)
    complete = await manager.conversation(info["id"], caller_id=scope.internal_id)
    saved = next(message for message in complete["messages"] if message["role"] == "assistant")
    assert saved["_extra"]["tool_status"] == {"first": "complete", "second": "stopped" if cancel else "complete"}
    assert saved["tool_calls"] == assistant["tool_calls"]
    results = [message for message in complete["messages"] if message["role"] == "tool"]
    assert results[0]["content"] == "Result 1"
    assert len(results) == 2
    if cancel:
        assert results[1]["content"].startswith("aborted by user after ")
        assert results[1]["content"].endswith("s")
    else:
        assert results[1]["content"] == "Result 2"
    manager._agents.clear()
    assert await manager.conversation(info["id"], caller_id=scope.internal_id) == complete


@pytest.mark.anyio
@pytest.mark.parametrize("lexical_data_root", [False, True])
async def test_agent_attachment_workspace_names_and_deletion(web_agents, tmp_path, monkeypatch, lexical_data_root):
    from core.chat import message_elements, message_history
    from core.event_bus import EventBus
    from core.utils import media_refs
    from tests.image_samples import PNG_BYTES
    import webui.routes.webchat_agents as route_module

    for module in (message_elements, message_history, media_refs, route_module):
        monkeypatch.setattr(module, "get_data_path", lambda: tmp_path)
    if lexical_data_root:
        nested = tmp_path / "nested"
        nested.mkdir()
        monkeypatch.setattr(route_module, "get_data_path", lambda: nested / "..")
    routes, manager, sessions, scope, preset, _ = web_agents
    bus = EventBus(Mock(), asyncio.Queue())
    sessions.event_bus = bus
    bus.subscribe("session_deleted", manager.on_session_deleted)
    bus.subscribe("session_deleted", manager.message_history.on_session_deleted)
    routes.app.dependency_overrides[require_auth] = lambda: "admin"
    (tmp_path / "temp").mkdir()
    (tmp_path / "temp" / "sample.png").write_bytes(b"existing temp file")

    async def dispatch():
        await asyncio.gather(*tuple(sessions._background_tasks))
        while not bus.event_queue.empty():
            await bus._process_event(await bus.event_queue.get())

    async with AsyncClient(transport=ASGITransport(routes.app), base_url="http://test") as client:
        identities = []
        for index in range(2):
            response = await client.post("/api/webchat/agents", json={"title": str(index), "preset_id": preset["id"]})
            identities.append(response.json()["id"])
        first, second = identities
        async def upload(identity):
            return await client.post(
                f"/api/webchat/agents/{identity}/messages/upload",
                data={"text": "Inspect", "kinds": "image"},
                files=[("files", ("sample.png", PNG_BYTES, "image/png"))],
            )
        for response in await asyncio.gather(upload(first), upload(first), upload(second)):
            assert response.status_code == 200, response.text
        for identity in identities:
            assert (await manager.wait(identity, timeout=2))["status"] == "done"
        workspace = tmp_path / "workspaces/webchat_dm_admin/attachments"
        assert sorted(path.name for path in (workspace / first).iterdir()) == ["sample.png", "sample_1.png"]
        assert sorted(path.name for path in (workspace / second).iterdir()) == ["sample.png"]
        for path in workspace.glob("*/*.png"):
            assert path.read_bytes() == PNG_BYTES
        assert (tmp_path / "temp/sample.png").read_bytes() == b"existing temp file"

        response = await client.post(
            f"/api/webchat/agents/{first}/messages/upload",
            data={"kinds": "file"},
            files=[("files", ("notes.txt", b"private attachment", "text/plain"))],
        )
        assert response.status_code == 200
        await manager.wait(first, timeout=2)
        snapshot = (await client.get(f"/api/webchat/agents/{first}")).json()
        messages = [item for item in snapshot["messages"] if item["role"] == "user"]
        shared = tmp_path / messages[0]["_extra"]["attachments"][0]["file"]
        private = tmp_path / messages[-1]["_extra"]["attachments"][0]["file"]
        assert shared.is_file() and private.is_file()
        # Simulate restoration without resident upload ownership or executors.
        manager._agents.clear()
        manager.message_history._uploaded_media.clear()
        changed = Mock(wraps=manager._changed)
        monkeypatch.setattr(manager, "_changed", changed)
        assert (await client.delete(f"/api/webchat/agents/{first}")).status_code == 200
        await dispatch()
        changed.assert_called_once_with()
        assert shared.is_file()
        assert not private.exists()
        other = (await client.get(f"/api/webchat/agents/{second}")).json()
        message_id = other["messages"][0]["_extra"]["llm_message_id"]
        media = await client.get(f"/api/webchat/agents/{second}/messages/{message_id}/media", params={"element_path": "0"})
        assert media.content == PNG_BYTES
        assert (await client.delete(f"/api/webchat/agents/{second}")).status_code == 200
        await dispatch()
        assert not shared.exists()


@pytest.mark.anyio
async def test_stop_during_first_tool_approval_preserves_one_assistant_and_aborted_results(web_agents, monkeypatch):
    _, manager, _, scope, _, model = web_agents
    entered = asyncio.Event()
    clock = [10.0]
    monkeypatch.setattr("core.agent.subagent_executor.perf_counter", lambda: clock[0])
    tool = RecordingTool()

    async def stream(request):
        yield LLMStreamChunk(delta_text="Checking first", tool_calls_delta=[
            {"id": identity, "type": "function", "function": {"name": "record", "arguments": "{}"}}
            for identity in ("first", "second")
        ], is_final=True)

    async def approval(call_ctx):
        entered.set()
        await asyncio.Event().wait()

    model.chat_stream = stream
    info = await manager.spawn(None, permission_session=scope, parent_tools=ToolSet([tool]))
    agent = manager._agents[info["id"]]
    monkeypatch.setattr(agent.executor.hooks, "on_tool_call", approval)
    await manager.followup(info["id"], "Check", caller_id=scope.internal_id, source="user", tools=ToolSet([tool]))
    await asyncio.wait_for(entered.wait(), 2)
    clock[0] = 18.5
    await manager.interrupt(info["id"], caller_id=scope.internal_id)
    await manager.wait(info["id"], timeout=2)
    snapshot = await manager.conversation(info["id"], caller_id=scope.internal_id)
    assistants = [message for message in snapshot["messages"] if message["role"] == "assistant"]
    assert len(assistants) == 1
    assert assistants[0]["content"] == "Checking first"
    assert [call["id"] for call in assistants[0]["tool_calls"]] == ["first", "second"]
    assert assistants[0]["_extra"]["tool_status"] == {"first": "stopped", "second": "stopped"}
    results = [message for message in snapshot["messages"] if message["role"] == "tool"]
    assert results[0]["content"] == "aborted by user after 8.5s"
    assert results[1]["content"] == "aborted by user before execution"
    assert not tool.events


@pytest.mark.anyio
async def test_old_task_callback_leaves_new_task_state_untouched(web_agents):
    _, manager, _, _, _, _ = web_agents
    loop = asyncio.get_running_loop()
    old, new = loop.create_future(), loop.create_future()
    agent = SimpleNamespace(task=None, pending={"new-input": "keep"}, status="running", error="")
    manager._track(agent, old)
    callback = old._callbacks[0][0]
    manager._track(agent, new)
    callback(old)
    assert agent.pending == {"new-input": "keep"}
    assert agent.status == "running"
    old.set_result(None)
    new.set_result(None)
    await asyncio.sleep(0)


@pytest.mark.anyio
@pytest.mark.parametrize("deleted", [False, True])
async def test_events_recovers_only_missing_selected_session(web_agents, monkeypatch, deleted):
    routes, manager, sessions, scope, _, _ = web_agents
    info = await manager.spawn(None, permission_session=scope)
    original = manager.conversation

    async def conversation(*args, **kwargs):
        if deleted:
            await sessions.delete_session(info["sid"])
            return await original(*args, **kwargs)
        raise ValueError("unrelated failure")

    monkeypatch.setattr(manager, "conversation", conversation)
    response = await routes.events(Mock(is_disconnected=AsyncMock(return_value=False)), info["id"])
    try:
        if deleted:
            data = json.loads((await anext(response.body_iterator)).removeprefix("data: "))
            assert data == {"agents": [], "conversation": None}
        else:
            with pytest.raises(ValueError, match="unrelated failure"):
                await anext(response.body_iterator)
    finally:
        await response.body_iterator.aclose()


@pytest.mark.anyio
async def test_cancelled_tool_batch_relocates_completed_image_result(web_agents):
    from core.agent.tool import ToolResult

    _, manager, _, scope, _, model = web_agents
    entered = asyncio.Event()
    tool = RecordingTool()
    count = 0

    async def execute(event):
        nonlocal count
        count += 1
        if count == 1:
            return ToolResult("Image ready", media_refs=[{"type": "kira_image_ref", "path": "session_media/archive/" + "a" * 64, "mime_type": "image/png"}])
        entered.set()
        await asyncio.Event().wait()

    async def stream(request):
        yield LLMStreamChunk(tool_calls_delta=[
            {"id": identity, "type": "function", "function": {"name": "record", "arguments": "{}"}}
            for identity in ("first", "second")
        ], is_final=True)

    tool.execute = execute
    model.chat_stream = stream
    info = await manager.spawn("Inspect", parent_id=scope.internal_id, parent_tools=ToolSet([tool]), source="user")
    await asyncio.wait_for(entered.wait(), 2)
    await manager.shutdown(timeout=0)
    snapshot = await manager.conversation(info["id"], caller_id=scope.internal_id)
    results = [message for message in snapshot["messages"] if message["role"] == "tool"]
    assert len(results) == 2
    assert all(isinstance(message["content"], str) for message in results)
    by_call = {message["tool_call_id"]: message["content"] for message in results}
    assert by_call["first"] == "Image ready"
    assert by_call["second"].startswith("aborted by user after ")
    image_message = snapshot["messages"][-1]
    assert image_message["role"] == "user"
    assert any(part["type"] == "kira_image_ref" for part in image_message["content"])
