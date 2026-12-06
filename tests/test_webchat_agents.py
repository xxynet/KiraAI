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
from tests.test_agent_stream import model as stream_model
from tests.test_subagents import agents, RecordingTool  # noqa: F401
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
        kira_config=Mock(get_config=Mock(return_value=None)),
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
async def test_preset_and_tool_permissions_use_webchat_scope(web_agents):
    routes, manager, _, scope, preset, _ = web_agents
    await manager.presets.replace_scopes({preset["id"]: {"deny": [scope.sid]}})
    routes.app.dependency_overrides[require_auth] = lambda: "admin"
    async with AsyncClient(transport=ASGITransport(routes.app), base_url="http://test") as client:
        assert (await client.get("/api/webchat/agents/presets")).json() == {"presets": []}
        assert (await client.post("/api/webchat/agents", json={"title": "Denied", "preset_id": preset["id"]})).status_code == 403
    allowed, blocked, disabled = RecordingTool(), RecordingTool(), RecordingTool()
    allowed.name, blocked.name, disabled.name = "allowed", "blocked", "disabled"
    routes.lifecycle.tool_manager.build_tool_set = lambda: ToolSet([allowed, blocked, disabled])
    routes.lifecycle.plugin_context.get_plugin_inst = lambda _: SimpleNamespace(get_disabled_tool_names=lambda: {"disabled"})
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
