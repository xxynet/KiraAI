import asyncio
import time
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import text

from core.adapter.adapter_info import AdapterInfo
from core.agent.config import AgentExecutionConfig, SubAgentConfig
from core.agent.message import OpenAIMessage
from core.agent.subagent_event import SubAgentEvent
from core.agent.subagent_executor import SubAgentToolExecutor
from core.agent.subagent_manager import (
    SUBAGENT_COMPLETED_EVENT,
    SUBAGENT_TOOL_NAMES,
    SubAgentManager,
)
from core.agent.tool import ToolSet
from core.agent.workspace import build_workspace_prompt
from core.chat.message_elements import Image, Text
from core.chat.message_history import MessageHistoryService
from core.chat.message_router import MessageRouter
from core.chat.message_utils import KiraIMMessage, KiraMessageBatchEvent, MessageChain
from core.chat.session import Session, User
from core.chat.session_manager import SessionManager
from core.chat.subagent_route import SubAgentRoute
from core.persona.persona_manager import PersonaManager
from core.provider import LLMResponse
from core.provider.model_info import ModelLimits, ModelMetadata
from core.utils.tool_utils import BaseTool


def agent_fields(output):
    return dict(line.split(": ", 1) for line in output.splitlines() if line and not line.startswith(" "))


class RecordingTool(BaseTool):
    name = "record"
    description = "Record event identity"
    parameters: ClassVar[dict] = {"type": "object", "properties": {}}

    def __init__(self):
        super().__init__()
        self.events = []

    async def execute(self, event):
        self.events.append(event)
        return "recorded"


@pytest.fixture
async def agents(session_db, request):
    sessions = SessionManager(session_db, {"bot_config": {"bot": {"max_memory_length": 100}}})
    parent = await sessions.get_session("platform:dm:parent", ensure_session=True)
    model = SimpleNamespace(
        model=SimpleNamespace(provider_id="test", provider_name="test", model_id="test", model_name="Test", metadata=ModelMetadata()),
        chat=AsyncMock(return_value=LLMResponse("result")),
    )
    manager = SubAgentManager(
        sessions,
        SimpleNamespace(get_default_llm=lambda: model),
        message_history=MessageHistoryService(session_db, sessions),
        event_bus=Mock(publish=AsyncMock()),
        persona_manager=PersonaManager(sessions.db),
        max_concurrent=getattr(request, "param", None),
    )
    try:
        yield manager, sessions, parent, model
    finally:
        await manager.shutdown(timeout=0)


def _source_batch(session, supported_elements):
    return KiraMessageBatchEvent(
        supported_elements=supported_elements,
        timestamp=1,
        adapter=AdapterInfo(
            enabled=True,
            adapter_id="adapter",
            name=session.adapter_name,
            platform="test",
        ),
        session=session,
        messages=[KiraIMMessage(
            message_id="parent-message",
            self_id="bot",
            bot=User("bot", "Parent Bot"),
            chain=MessageChain([Text("original IM input")]),
            timestamp=1,
        )],
    )


@pytest.mark.anyio
async def test_workspace_inheritance_survives_followup_and_restoration(agents, tmp_path, monkeypatch):
    from core.agent import workspace
    from core.plugin.builtin_plugins.agent import main as agent_main

    manager, sessions, parent, model = agents
    monkeypatch.setattr(workspace, "get_data_path", lambda: tmp_path / "data")
    monkeypatch.setattr(agent_main, "get_data_path", lambda: tmp_path / "data")
    monkeypatch.setattr(agent_main, "get_config_path", lambda: tmp_path / "config")
    plugin = agent_main.AgentPlugin(Mock(), {"file_access": {"session_list": [parent.sid]}})
    await plugin.initialize()
    await plugin.write_file(SimpleNamespace(sid=parent.sid), "shared.txt", "from parent")
    info = await manager.spawn("first", parent_id=parent.internal_id)
    assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
    for restored in (False, True):
        if restored:
            manager._agents.clear()
        await manager.followup(info["id"], "continue", caller_id=parent.internal_id)
        assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
        event = manager._agents[info["id"]].executor.context.event
        assert await plugin.read_file(event, "shared.txt") == "from parent"
        prompt = model.chat.await_args.args[0].messages[0].content
        assert "Current workspace: data/workspaces/platform_dm_parent\n" in prompt
        assert prompt.count("Current workspace:") == 1
        saved = await sessions.resolve_session(info["id"])
        assert all("Current workspace:" not in str(message) for message in saved.flatten_content())


@pytest.mark.anyio
async def test_private_preset_tools_respect_selection_and_do_not_leak_between_presets(agents, tmp_path):
    from core.agent.subagent_presets import SubAgentPresetStore
    from core.plugin import PluginManager, SubAgentPreset

    manager, _, _, _ = agents
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    tool, other, global_tool = RecordingTool(), RecordingTool(), RecordingTool()
    plugin_manager = PluginManager(ctx=SimpleNamespace(subagent_mgr=manager))
    first = await plugin_manager.register_plugin_subagent("first", SubAgentPreset(name="First", tools=[tool]))
    second = await plugin_manager.register_plugin_subagent("second", SubAgentPreset(name="Second", tools=[other]))
    pool = ToolSet([global_tool])
    custom = SubAgentConfig(tool_mode="custom", tool_names=("record",))
    assert manager._tools(custom, pool, pool, first["id"]).tools == [tool]
    assert manager._tools(custom, pool, pool, second["id"]).tools == [other]
    assert manager._tools(custom, pool, pool).tools == [global_tool]
    assert pool.tools == [global_tool]
    assert not manager._tools(SubAgentConfig(tool_mode="custom"), pool, pool, first["id"]).tools
    assert not manager._tools(
        SubAgentConfig(tool_mode="exclude", excluded_tools=("record",)), pool, pool, first["id"],
    ).tools
    await plugin_manager.unregister_plugin_subagent("first", first["id"])
    assert not manager.presets.get_plugin_tools(first["id"])
    assert manager.presets.get_plugin_tools(second["id"]) == [other]
    await plugin_manager.unregister_plugin_subagent("second", second["id"])
    assert not manager.presets.get_plugin_tools(second["id"])


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["custom", "inherit"])
async def test_plugin_preset_private_tools_execute_and_rebind_on_restored_followup(agents, tmp_path, mode):
    from core.agent.subagent_presets import SubAgentPresetStore
    from core.config import KiraConfig
    from core.plugin import PluginContext, PluginManager, SubAgentPreset
    from core.plugin.builtin_plugins.subagents.tools import SpawnAgentTool

    manager, sessions, parent, model = agents
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    context = object.__new__(PluginContext)
    context.plugin_mgr = Mock(wraps=PluginManager(ctx=context))
    context.plugin_mgr.get_plugin_id_for_module.return_value = "plugin"
    context.subagent_mgr = manager
    tool = RecordingTool()
    defaults = SubAgentPreset(name="Private", instruction_source="custom", tool_mode=mode, tools=[tool])
    item = await context.register_subagent(defaults)
    other_tool = RecordingTool()
    await context.register_subagent(SubAgentPreset(name="Other", tools=[other_tool]))
    assert manager.presets.get_plugin_tools(item["id"]) == [tool]
    config = dict.__new__(KiraConfig)
    config.update({"bot_config": {"agent": {"max_tool_loop": 3}}})
    ctx = SimpleNamespace(
        session_mgr=sessions, subagent_mgr=manager, config=config,
        tool_mgr=Mock(build_tool_set=Mock(return_value=ToolSet())), mcp_mgr=None,
    )
    spawn = SpawnAgentTool(ctx=ctx, source=parent, parent_tools=ToolSet())

    def responses():
        model.chat.side_effect = [
            LLMResponse("", tool_calls=[{"id": "call", "function": {"name": "record", "arguments": "{}"}}]),
            LLMResponse("done"),
        ]

    responses()
    info = agent_fields(await spawn.execute(None, task="run private tool", preset_name="Private"))
    assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
    assert len(tool.events) == 1
    assert not other_tool.events
    assert not ctx.tool_mgr.build_tool_set().tools
    assert tool.events[0].session.sid == parent.sid

    # Recreate runtime state and bind a fresh instance, as on process restart.
    manager._agents.clear()
    manager.presets = SubAgentPresetStore(manager.presets.path)
    await manager.presets.initialize()
    replacement = RecordingTool()
    defaults.tools = [replacement]
    await context.register_subagent(defaults)
    responses()
    await spawn._followup(None, info["id"], "run again", steer=False)
    assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
    assert len(replacement.events) == 1
    assert len(tool.events) == 1

    plugin_manager = PluginManager(ctx=SimpleNamespace(subagent_mgr=manager))
    await plugin_manager._cleanup_plugin_runtime_components("plugin")
    assert manager.presets.get_plugin_tools(item["id"]) == []
    with pytest.raises(KeyError):
        manager.presets.get(item["id"])
    assert not manager._tools(
        manager._agents[info["id"]].config, ToolSet(), ToolSet(), item["id"],
    ).tools


@pytest.mark.anyio
async def test_background_agent_has_independent_session_and_parent_tool_permissions(agents):
    manager, sessions, parent, model = agents
    source_event = _source_batch(parent, ["text", "image"])
    tool = RecordingTool()
    model.chat.side_effect = [
        LLMResponse("", tool_calls=[{"id": "call", "function": {"name": "record", "arguments": "{}"}}]),
        LLMResponse("child result"),
    ]
    info = await manager.spawn(
        "delegated task",
        parent_id=parent.internal_id,
        parent_tools=ToolSet([tool]),
        source_event=source_event,
    )
    assert info["status"] == "queued"
    result = await manager.wait(info["id"], timeout=2)
    assert result["status"] == "done" and result["result"] == "child result"
    usage = await sessions.db.get_unreported_telemetry_llm_usage_rows(0)
    assert [(row["model"], row["source"]) for row in usage] == [("Test", "subagent")] * 2
    session = await sessions.resolve_session(info["id"])
    assert session.kind == "subagent" and session.parent_id == parent.internal_id
    assert session.peer_id == session.internal_id == info["id"]
    assert session.sid != parent.sid
    event = tool.events[0]
    executor = manager._agents[info["id"]].executor
    assert isinstance(executor.tool_executor, SubAgentToolExecutor)
    assert executor.tool_executor.context is executor.context
    assert isinstance(event, SubAgentEvent)
    assert isinstance(event, KiraMessageBatchEvent)
    assert event.sid == event.session.sid == parent.sid
    assert event.agent_session.sid == session.sid
    assert event.messages[-1].message_str == "delegated task"
    assert event.messages[-1].session.sid == parent.sid
    assert event.message_str == "delegated task"
    assert not event.is_group_message()
    assert event.adapter is source_event.adapter
    assert event.supported_elements == ["text", "image"]
    assert event.supported_elements is not source_event.supported_elements
    assert event.bot.user_id == event.self_id == "bot"
    assert event.bot.nickname == "Parent Bot"
    assert event.bot is not source_event.bot
    assert event.model_group == [model]
    assert [message.message_id for message in source_event.messages] == ["parent-message"]
    assert len(session.content) == 1
    assert [message["role"] for message in session.content[0]] == ["user", "assistant", "tool", "assistant"]
    assert (await sessions.get_session(parent.sid)).content == []


def test_subagent_batch_exposes_group_and_multimodal_task():
    group = Session("test", "gm", "group")
    event = SubAgentEvent(
        session=group,
        agent_session=Session("subagent", "dm", "child", kind="subagent"),
        content=OpenAIMessage(
            role="user",
            content=[
                {"type": "text", "text": "inspect this"},
                {"type": "image_url", "image_url": {"url": "https://example.invalid/image.png"}},
            ],
        ),
    )
    assert event.is_group_message()
    assert event.messages[0].group.group_id == group.peer_id
    assert event.messages[0].chain[0].text == "inspect this"
    assert isinstance(event.messages[0].chain[1], Image)
    assert event.messages[0].native_content == event.content.content


def test_subagent_batch_only_uses_metadata_from_the_permission_session():
    event = SubAgentEvent(
        session=Session("test", "dm", "parent"),
        agent_session=Session("subagent", "dm", "child", kind="subagent"),
        content="",
    )
    event.set_source_batch(_source_batch(Session("test", "dm", "other"), ["image"]))
    event.begin_turn()
    event.append_input("task")
    assert event.adapter is None
    assert event.supported_elements == []
    assert event.self_id == ""


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["inherit", "exclude", "custom"])
async def test_tool_selection_uses_an_independent_tool_list(agents, mode):
    manager, _, parent, model = agents
    inherited, custom = RecordingTool(), RecordingTool()
    custom.name = "custom"
    parent_tools = ToolSet([inherited])
    config = SubAgentConfig(
        tool_mode=mode,
        excluded_tools=("record",) if mode == "exclude" else (),
        tool_names=("custom",) if mode == "custom" else (),
    )
    info = await manager.spawn(
        "task",
        parent_id=parent.internal_id,
        config=config,
        parent_tools=parent_tools,
        tools=ToolSet([custom]),
    )
    await manager.wait(info["id"], timeout=2)
    seen = model.chat.await_args.args[0].tool_set
    expected = {"record"} if mode == "inherit" else {"custom"} if mode == "custom" else set()
    assert {tool.name for tool in seen.tools} == expected
    assert parent_tools.tools == [inherited]
    assert seen.tools is not parent_tools.tools


@pytest.mark.anyio
@pytest.mark.parametrize(("mode", "selected", "can_read", "expected"), [
    ("inherit", ["first"], True, {"first", "second"}),
    ("exclude", ["first"], True, {"second"}),
    ("custom", ["first", "disabled", "outside"], True, {"first"}),
    ("custom", [], True, set()),
    ("custom", ["first"], False, {"first"}),
])
async def test_subagent_skill_selection_uses_tool_mode_and_parent_scope(
    agents, tmp_path, monkeypatch, mode, selected, can_read, expected,
):
    from core.agent import skills_mgr
    from core.agent.config import ToolExecutionConfig
    from core.agent.subagent_presets import SubAgentPreset

    manager, sessions, parent, model = agents
    monkeypatch.setattr(skills_mgr, "get_config_path", lambda: tmp_path)
    monkeypatch.setattr(skills_mgr, "get_data_path", lambda: tmp_path)
    (tmp_path / "skills").mkdir()
    manager.skills_manager = skills_mgr.SkillsManager()
    manager.skills_manager.skills_info = [
        skills_mgr.SkillInfo(name, f"Use {name}", tmp_path / "skills" / name, enabled=name != "disabled")
        for name in ("first", "second", "disabled", "outside")
    ]
    manager.skills_manager.set_skill_scope("second", "allow", [parent.sid])
    manager.skills_manager.set_skill_scope("outside", "deny", [parent.sid])

    class ReadFileTool(RecordingTool):
        name = "read_file"

    tools = ToolSet([ReadFileTool()]) if can_read else ToolSet()
    preset = SubAgentPreset(
        name="Skills agent",
        instruction_source="custom",
        instruction="Keep this instruction",
        tool_mode=mode,
        tools=["read_file"] if mode == "custom" and can_read else [],
        skills=selected,
    )
    info = await manager.spawn(
        "task",
        parent_id=parent.internal_id,
        config=preset.execution_config(ToolExecutionConfig()),
        parent_tools=tools,
        tools=tools,
    )
    assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
    request = model.chat.await_args.args[0]
    system = [message.content for message in request.messages if message.role == "system"]
    assert len(system) == 1
    assert system[0].startswith("Keep this instruction")
    assert ("## Skills" in system[0]) == bool(expected)
    assert {skill.name for skill in manager.skills_manager.skills_info if f"- **{skill.name}**:" in system[0]} == expected
    context = manager._agents[info["id"]].executor.context
    assert all("## Skills" not in str(message.content) for message in context.messages)

    if mode == "custom" and expected:
        manager._agents.clear()
        await manager.followup(info["id"], "continue", caller_id=parent.internal_id, tools=tools)
        assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
        assert "- **first**:" in model.chat.await_args.args[0].messages[0].content

        manager.skills_manager.set_skill_enabled("first", False)
        await manager.followup(info["id"], "continue again", caller_id=parent.internal_id, tools=tools)
        assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
        assert model.chat.await_args.args[0].messages[0].content == "Keep this instruction" + "\n\n" + build_workspace_prompt(parent.sid)
        child = await sessions.resolve_session(info["id"])
        assert all("## Skills" not in str(message["content"]) for message in child.flatten_content())


@pytest.mark.anyio
async def test_followup_starts_a_fresh_turn_and_persists_each_turn_once(agents):
    manager, sessions, parent, model = agents
    info = await manager.spawn(
        "first",
        parent_id=parent.internal_id,
        config=SubAgentConfig(execution=AgentExecutionConfig(max_steps=1)),
    )
    await manager.wait(info["id"], timeout=2)
    await manager.followup(info["id"], "second", caller_id=parent.internal_id)
    result = await manager.wait(info["id"], timeout=2)
    session = await sessions.resolve_session(info["id"])
    assert result["turn"] == 2
    assert len(session.content) == 2
    assert [chunk[0]["content"] for chunk in session.content] == ["first", "second"]
    assert model.chat.await_count == 2


@pytest.mark.anyio
async def test_followup_reads_replaced_history_and_keeps_instruction(agents):
    manager, sessions, parent, model = agents
    info = await manager.spawn(
        "old input",
        parent_id=parent.internal_id,
        config=SubAgentConfig(instruction="Keep this instruction"),
    )
    await manager.wait(info["id"], timeout=2)
    await sessions.update_session(
        info["sid"],
        content=[[{"role": "user", "content": "replacement input"}]],
    )

    await manager.followup(info["id"], "next input")
    await manager.wait(info["id"], timeout=2)

    request = model.chat.await_args.args[0]
    assert [message.content for message in request.messages[:3]] == [
        "Keep this instruction" + "\n\n" + build_workspace_prompt(parent.sid), "replacement input", "next input",
    ]
    assert all(message.content != "old input" for message in request.messages)


@pytest.mark.anyio
async def test_followup_persists_running_state_without_an_empty_history_chunk(agents):
    manager, sessions, parent, model = agents
    info = await manager.spawn("first", parent_id=parent.internal_id)
    await manager.wait(info["id"], timeout=2)
    entered, release = asyncio.Event(), asyncio.Event()

    async def chat(request):
        entered.set()
        await release.wait()
        return LLMResponse("second result")

    model.chat.side_effect = chat
    await manager.followup(info["id"], "second")
    try:
        await asyncio.wait_for(entered.wait(), 2)
        saved = await sessions.resolve_session(info["id"])
        assert saved.data["subagent"]["status"] == "running"
        assert saved.data["subagent"]["turn"] == 2
        assert len(saved.content) == 1
    finally:
        release.set()
        await manager.wait(info["id"], timeout=2)
    saved = await sessions.resolve_session(info["id"])
    assert saved.data["subagent"]["status"] == "done"
    assert len(saved.content) == 2


@pytest.mark.anyio
async def test_ownership_is_enforced_and_root_agents_can_bind_permission_scope(agents):
    manager, sessions, parent, _ = agents
    other = await sessions.get_session("platform:dm:other", ensure_session=True)
    info = await manager.spawn("task", permission_session=parent)
    await manager.wait(info["id"], timeout=2)
    session = await sessions.resolve_session(info["id"])
    assert session.parent_id is None
    assert len(await manager.list_agents(caller_id=parent.internal_id)) == 1
    assert await manager.list_agents(caller_id=other.internal_id) == []
    for operation in (manager.get, manager.interrupt, manager.wait):
        with pytest.raises(PermissionError):
            await operation(info["id"], caller_id=other.internal_id)
    with pytest.raises(PermissionError):
        await manager.followup(info["id"], "wrong caller", caller_id=other.internal_id)


@pytest.mark.anyio
async def test_router_uses_child_identity_while_tools_use_permission_identity(agents):
    manager, sessions, parent, _ = agents
    info = await manager.spawn("first", parent_id=parent.internal_id)
    await manager.wait(info["id"], timeout=2)
    child = await sessions.resolve_session(info["id"])
    router = MessageRouter(sessions)
    router.register_route(SubAgentRoute(manager))
    event = SubAgentEvent(
        session=parent,
        agent_session=child,
        source_session=parent,
        content="next",
    )
    await router.handle_event(event)
    await manager.wait(info["id"], timeout=2)
    assert event.sid == parent.sid
    assert event.target_session.sid == child.sid
    receipt = await router.send_message_chain(child, MessageChain([Text("third")]))
    assert receipt.ok
    await manager.wait(info["id"], timeout=2)
    assert len((await sessions.resolve_session(info["id"])).content) == 3


@pytest.mark.anyio
async def test_model_failure_is_retained_and_logged(agents):
    manager, sessions, parent, model = agents
    model.chat.side_effect = ValueError("full model failure")
    info = await manager.spawn("task", parent_id=parent.internal_id)
    result = await manager.wait(info["id"], timeout=2)
    assert result["status"] == "error"
    assert "full model failure" in result["error"]
    saved = await sessions.resolve_session(info["id"])
    assert saved.data["subagent"]["status"] == "error"


@pytest.mark.anyio
async def test_old_schema_gets_real_kind_and_parent_columns(session_db):
    async with session_db.db.engine.begin() as connection:
        await connection.execute(text("DROP TABLE chat_sessions"))
        await connection.execute(text(
            "CREATE TABLE chat_sessions (id VARCHAR(37) PRIMARY KEY, session_key VARCHAR UNIQUE NOT NULL, "
            "title TEXT, description TEXT, content JSON NOT NULL DEFAULT '[]', created_at BIGINT, "
            "updated_at BIGINT, data JSON NOT NULL DEFAULT '{}')"
        ))
        await connection.execute(text(
            "INSERT INTO chat_sessions (id, session_key, title, content, data) "
            "VALUES ('old', 'platform:dm:old', 'Old', '[]', '{}')"
        ))
    await session_db.init_tables()
    await session_db.init_tables()
    row = await session_db.get_chat_session("platform:dm:old")
    assert row["kind"] == "im" and row["parent_id"] is None


@pytest.mark.anyio
async def test_queued_turn_and_steering_use_the_existing_executor_loop(agents):
    manager, sessions, parent, model = agents
    entered, release = asyncio.Event(), asyncio.Event()
    requests = []
    batches = []

    async def chat(request):
        requests.append([message.content for message in request.messages])
        event = manager._agents[info["id"]].executor.context.event
        batches.append((event.event_id, [message.message_str for message in event.messages]))
        if len(requests) == 1:
            entered.set()
            await release.wait()
        return LLMResponse(f"result {len(requests)}")

    model.chat.side_effect = chat
    info = await manager.spawn("first", parent_id=parent.internal_id)
    await asyncio.wait_for(entered.wait(), 2)
    await manager.followup(info["id"], "focus on performance", steer=True)
    await manager.followup(info["id"], "second task")
    release.set()
    result = await manager.wait(info["id"], timeout=2)
    assert result["status"] == "done" and result["turn"] == 2
    assert len(requests) == 3
    assert "focus on performance" in requests[1]
    assert "second task" in requests[2]
    assert [messages for _, messages in batches] == [
        ["first"], ["first", "focus on performance"], ["second task"],
    ]
    assert batches[0][0] == batches[1][0] != batches[2][0]
    saved = await sessions.resolve_session(info["id"])
    assert len(saved.content) == 2
    assert saved.content[0][0]["content"] == "first"
    assert saved.content[1][0]["content"] == "second task"


@pytest.mark.anyio
async def test_abort_finishes_current_call_and_discards_queued_turns(agents):
    manager, sessions, parent, model = agents
    entered, release = asyncio.Event(), asyncio.Event()

    async def chat(request):
        entered.set()
        await release.wait()
        return LLMResponse("after abort")

    model.chat.side_effect = chat
    info = await manager.spawn("first", parent_id=parent.internal_id)
    await asyncio.wait_for(entered.wait(), 2)
    await manager.followup(info["id"], "discard this")
    assert (await manager.interrupt(info["id"]))["status"] == "stopping"
    assert (await manager.wait(info["id"], timeout=0.01))["status"] == "stopping"
    release.set()
    result = await manager.wait(info["id"], timeout=2)
    assert result["status"] == "stopped"
    manager.event_bus.publish.assert_awaited_once()
    assert manager.event_bus.publish.await_args.args[0].payload["status"] == "stopped"
    assert model.chat.await_count == 1
    assert (await sessions.resolve_session(info["id"])).content[0][0]["content"] == "first"


@pytest.mark.anyio
@pytest.mark.parametrize("agents", [1], indirect=True)
@pytest.mark.parametrize("abort_waiter", [False, True])
async def test_concurrency_is_scoped_to_parent_sessions(agents, abort_waiter):
    manager, sessions, parent, model = agents
    other_parent = await sessions.get_session("platform:dm:other", ensure_session=True)
    entered, release = asyncio.Event(), asyncio.Event()

    async def chat(request):
        if request.messages[-1].content == "first":
            entered.set()
            await release.wait()
        return LLMResponse("finished")

    model.chat.side_effect = chat
    if not abort_waiter:
        saved = await manager.spawn("initial turn", parent_id=parent.internal_id, permission_session=other_parent)
        assert (await manager.wait(saved["id"], timeout=2))["status"] == "done"
        manager._agents.pop(saved["id"])
        model.chat.reset_mock()

    first = await manager.spawn("first", parent_id=parent.internal_id)
    await asyncio.wait_for(entered.wait(), 2)
    if abort_waiter:
        second = await manager.spawn("second", parent_id=parent.internal_id, permission_session=other_parent)
    else:
        second = await manager.followup(saved["id"], "second")

    other = await manager.spawn("other", parent_id=other_parent.internal_id, permission_session=parent)
    standalone = await manager.spawn("standalone", permission_session=parent)
    assert (await manager.wait(other["id"], timeout=2))["status"] == "done"
    assert (await manager.wait(standalone["id"], timeout=2))["status"] == "done"
    assert (await manager.get(second["id"]))["status"] == "queued"
    assert model.chat.await_count == 3

    if abort_waiter:
        await manager.interrupt(second["id"])
        assert (await manager.wait(second["id"], timeout=2))["status"] == "stopped"
        assert model.chat.await_count == 3
    release.set()
    assert (await manager.wait(first["id"], timeout=2))["status"] == "done"
    if not abort_waiter:
        assert (await manager.wait(second["id"], timeout=2))["status"] == "done"
        assert model.chat.await_count == 4


@pytest.mark.anyio
async def test_webui_concurrency_changes_apply_to_queued_subagents(agents, monkeypatch, tmp_path):
    from fastapi import FastAPI

    from core.config import config_loader
    from webui.routes.config import ConfigRoutes

    manager, sessions, parent, model = agents
    monkeypatch.setattr(config_loader, "CONFIG_PATH", tmp_path / "system_config.json")
    config = config_loader.KiraConfig()
    sessions.kira_config = config
    routes = ConfigRoutes(FastAPI(), SimpleNamespace(kira_config=config))

    async def save_limit(limit):
        bot_config = config["bot_config"]
        subagent = {**bot_config["subagent"], "max_concurrent_per_session": limit}
        await routes.update_configuration({"bot_config": {**bot_config, "subagent": subagent}})

    started = {task: asyncio.Event() for task in ("first", "second", "third")}
    release = {task: asyncio.Event() for task in started}

    async def chat(request):
        task = request.messages[-1].content
        started[task].set()
        await release[task].wait()
        return LLMResponse("finished")

    model.chat.side_effect = chat
    await save_limit(1)
    first = await manager.spawn("first", parent_id=parent.internal_id)
    await asyncio.wait_for(started["first"].wait(), 2)
    second = await manager.spawn("second", parent_id=parent.internal_id)
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(started["second"].wait(), 0.1)

    await save_limit(2)
    await asyncio.wait_for(started["second"].wait(), 3)
    assert (await manager.get(first["id"]))["status"] == "running"

    await save_limit(1)
    third = await manager.spawn("third", parent_id=parent.internal_id)
    release["first"].set()
    assert (await manager.wait(first["id"], timeout=2))["status"] == "done"
    assert (await manager.get(second["id"]))["status"] == "running"
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(started["third"].wait(), 0.1)

    release["second"].set()
    await asyncio.wait_for(started["third"].wait(), 2)
    release["third"].set()
    assert (await manager.wait(third["id"], timeout=2))["status"] == "done"


@pytest.mark.anyio
async def test_shutdown_cancels_stuck_calls_and_does_not_leave_tasks(agents):
    manager, sessions, parent, model = agents
    entered = asyncio.Event()

    async def chat(request):
        entered.set()
        await asyncio.Event().wait()

    model.chat.side_effect = chat
    info = await manager.spawn("task", parent_id=parent.internal_id)
    await asyncio.wait_for(entered.wait(), 2)
    await manager.shutdown(timeout=0.01)
    assert manager._agents[info["id"]].task.done()
    assert (await sessions.resolve_session(info["id"])).data["subagent"]["status"] == "interrupted"
    manager.event_bus.publish.assert_not_awaited()
    with pytest.raises(RuntimeError, match="shutting down"):
        await manager.spawn("new")


@pytest.mark.anyio
async def test_deleting_an_active_agent_does_not_recreate_its_session(agents):
    manager, sessions, parent, model = agents
    entered = asyncio.Event()

    async def chat(request):
        entered.set()
        await asyncio.Event().wait()

    model.chat.side_effect = chat
    info = await manager.spawn("task", parent_id=parent.internal_id)
    await asyncio.wait_for(entered.wait(), 2)
    await sessions.delete_session(info["sid"])
    await manager.on_session_deleted(SimpleNamespace(payload={"session": info["sid"]}))
    assert await sessions.get_session(info["sid"]) is None
    manager.event_bus.publish.assert_not_awaited()
    with pytest.raises(ValueError, match="not found"):
        await manager.followup(info["id"], "cannot resurrect")


@pytest.mark.anyio
async def test_context_usage_survives_interrupt_during_tool(agents):
    manager, sessions, parent, model = agents
    started = asyncio.Event()

    class BlockingTool(RecordingTool):
        async def execute(self, event):
            started.set()
            await asyncio.Event().wait()

    model.model.metadata = ModelMetadata(limits=ModelLimits(context=4000))
    model.chat.side_effect = [
        LLMResponse("first", input_tokens=500, output_tokens=50),
        LLMResponse(
            "",
            input_tokens=900,
            output_tokens=100,
            tool_calls=[{"id": "call", "function": {"name": "record", "arguments": "{}"}}],
        ),
    ]
    info = await manager.spawn(
        "first", parent_id=parent.internal_id, parent_tools=ToolSet([BlockingTool()])
    )
    await manager.wait(info["id"], timeout=2)
    await manager.followup(info["id"], "next", caller_id=parent.internal_id)
    await asyncio.wait_for(started.wait(), 2)
    snapshot = await manager.conversation(info["id"], caller_id=parent.internal_id)
    await manager.interrupt(info["id"])
    assert (await manager.wait(info["id"], timeout=2))["status"] == "stopped"
    saved = await sessions.resolve_session(info["id"])
    expected = {"used": 1000, "limit": 4000}
    assert snapshot["context_usage"] == expected
    assert saved.data["subagent"]["context_usage"] == expected


@pytest.mark.anyio
async def test_context_usage_uses_the_model_that_answered_after_failover(agents):
    from httpx import Request
    from openai import APIConnectionError

    manager, _, parent, primary = agents
    primary.model.metadata = ModelMetadata(limits=ModelLimits(context=4000))
    primary.chat.side_effect = APIConnectionError(request=Request("POST", "https://example.test"))
    fallback = SimpleNamespace(
        model=SimpleNamespace(
            provider_id="fallback", provider_name="fallback", model_id="backup",
            model_name="Backup", metadata=ModelMetadata(limits=ModelLimits(context=8000)),
        ),
        chat=AsyncMock(return_value=LLMResponse("done", input_tokens=900, output_tokens=100)),
    )
    info = await manager.spawn(
        "task", parent_id=parent.internal_id, model_group=[primary, fallback]
    )
    assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
    snapshot = await manager.conversation(info["id"], caller_id=parent.internal_id)
    assert snapshot["context_usage"] == {"used": 1000, "limit": 8000}


@pytest.mark.anyio
async def test_context_usage_tracks_last_call(agents):
    manager, sessions, parent, model = agents
    model.model.metadata = ModelMetadata(limits=ModelLimits(context=4000))
    model.chat.side_effect = [
        LLMResponse("first", input_tokens=500, output_tokens=50),
        LLMResponse("second", input_tokens=900, output_tokens=100, cached_tokens=400),
    ]
    info = await manager.spawn("first", parent_id=parent.internal_id)
    await manager.wait(info["id"], timeout=2)
    await manager.followup(info["id"], "next", caller_id=parent.internal_id)
    await manager.wait(info["id"], timeout=2)
    snapshot = await manager.conversation(info["id"], caller_id=parent.internal_id)
    expected = {"used": 1000, "limit": 4000}
    assert snapshot["context_usage"] == expected
    saved = await sessions.resolve_session(info["id"])
    assert saved.data["subagent"]["context_usage"] == expected


@pytest.mark.anyio
async def test_restart_retains_results_and_continues_the_saved_conversation(agents):
    manager, sessions, parent, model = agents
    info = await manager.spawn("first", parent_id=parent.internal_id)
    await manager.wait(info["id"], timeout=2)
    restored = SubAgentManager(
        sessions,
        manager.provider_manager,
        message_history=manager.message_history,
        event_bus=manager.event_bus,
    )
    try:
        await restored.initialize()
        assert (await restored.get(info["id"]))["result"] == "result"
        assert model.chat.await_count == 1
        await restored.followup(info["id"], "second", caller_id=parent.internal_id)
        await restored.wait(info["id"], timeout=2)
        saved = await sessions.resolve_session(info["id"])
        assert len(saved.content) == 2
        assert model.chat.await_count == 2
        assert len([message for message in model.chat.await_args.args[0].messages if message.role == "system"]) == 1
    finally:
        await restored.shutdown(timeout=0)


@pytest.mark.anyio
async def test_subagent_retention_deletes_expired_sessions_and_archives(agents):
    from sqlalchemy import update

    from core.db.models import ChatSessionRecord
    from core.event_bus import EventBus

    manager, sessions, parent, _ = agents
    bus = EventBus(Mock(), asyncio.Queue())
    bus.subscribe("session_deleted", manager.on_session_deleted)
    bus.subscribe("session_deleted", manager.message_history.on_session_deleted)
    sessions.event_bus = bus
    child = await manager.spawn("archived task", parent_id=parent.internal_id)
    await manager.wait(child["id"], timeout=2)
    fresh = await sessions.create_subagent_session(title="Fresh")
    now = int(time.time())
    async with sessions.db.db.transaction() as db:
        await db.execute(update(ChatSessionRecord).where(
            ChatSessionRecord.id.in_([child["id"], parent.internal_id]),
        ).values(updated_at=now - 8 * 3600))
        await db.execute(update(ChatSessionRecord).where(
            ChatSessionRecord.id == fresh.internal_id,
        ).values(updated_at=now - 6 * 3600))

    config = {"bot_config": {}}
    await manager.cleanup_expired_sessions(config)
    assert await sessions.get_session(child["sid"]) is not None
    assert await manager.message_history.list_sessions(session_id=child["sid"])

    config["bot_config"]["subagent"] = {"session_retention_hours": 7}
    await manager.cleanup_expired_sessions(config)
    await asyncio.gather(*tuple(sessions._background_tasks))
    while not bus.event_queue.empty():
        await bus._process_event(await bus.event_queue.get())

    assert await sessions.get_session(child["sid"]) is None
    assert not await manager.message_history.list_sessions(session_id=child["sid"])
    assert child["id"] not in manager._agents
    assert await sessions.get_session(parent.sid) is not None
    assert await sessions.get_session(fresh.sid) is not None


@pytest.mark.anyio
async def test_subagent_session_retention_overrides_current_default(agents):
    from sqlalchemy import update

    from core.db.models import ChatSessionRecord

    manager, sessions, _, _ = agents
    expiring = await manager.spawn("short-lived", session_retention_hours=2)
    longer = await manager.spawn("long-lived", session_retention_hours=6)
    permanent = await manager.spawn("permanent", session_retention_hours=0)
    inherited = await manager.spawn("inherits default")
    for info in (expiring, longer, permanent, inherited):
        assert (await manager.wait(info["id"], timeout=2))["status"] == "done"

    async with sessions.db.db.transaction() as db:
        await db.execute(update(ChatSessionRecord).where(
            ChatSessionRecord.kind == "subagent",
        ).values(updated_at=int(time.time()) - 3 * 3600))

    config = {"bot_config": {"subagent": {"session_retention_hours": 0}}}
    await manager.cleanup_expired_sessions(config)
    assert await sessions.get_session(expiring["sid"]) is None
    assert await sessions.get_session(inherited["sid"]) is not None

    config["bot_config"]["subagent"]["session_retention_hours"] = 1
    await manager.cleanup_expired_sessions(config)
    assert await sessions.get_session(inherited["sid"]) is None
    assert await sessions.get_session(longer["sid"]) is not None
    assert await sessions.get_session(permanent["sid"]) is not None


@pytest.mark.anyio
async def test_subagent_retention_skips_active_sessions(agents):
    from sqlalchemy import update

    from core.db.models import ChatSessionRecord

    manager, sessions, _, model = agents
    entered = asyncio.Event()

    async def chat(request):
        entered.set()
        await asyncio.Event().wait()

    model.chat.side_effect = chat
    active = await manager.spawn("running task")
    await asyncio.wait_for(entered.wait(), 2)
    expired = await sessions.create_subagent_session()
    async with sessions.db.db.transaction() as db:
        await db.execute(update(ChatSessionRecord).where(
            ChatSessionRecord.id.in_([active["id"], expired.internal_id]),
        ).values(updated_at=1))

    await manager.cleanup_expired_sessions({"bot_config": {"subagent": {"session_retention_hours": 1}}})

    assert (await manager.get(active["id"]))["status"] == "running"
    assert await sessions.get_session(expired.sid) is None


@pytest.mark.anyio
async def test_parent_deletion_keeps_child_history_and_clears_parent_reference(agents):
    manager, sessions, parent, _ = agents
    info = await manager.spawn("task", parent_id=parent.internal_id)
    await manager.wait(info["id"], timeout=2)
    await sessions.delete_session(parent.sid)
    saved = await sessions.resolve_session(info["id"])
    assert saved.kind == "subagent" and saved.parent_id is None
    assert len(saved.content) == 1


@pytest.mark.anyio
async def test_tool_approval_can_replace_a_child_tool_result(agents, monkeypatch):
    from core.plugin.handlers import EventType, event_handler_reg

    manager, _, parent, model = agents
    tool = RecordingTool()
    model.chat.side_effect = [
        LLMResponse("", tool_calls=[{"id": "call", "function": {"name": "record", "arguments": "{}"}}]),
        LLMResponse("done"),
    ]
    contexts = []

    async def approve(ctx):
        contexts.append(ctx)
        ctx.set_result("Denied by approval")

    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=approve)] if event_type == EventType.ON_TOOL_CALL else []
    ))
    info = await manager.spawn("task", parent_id=parent.internal_id, parent_tools=ToolSet([tool]))
    await manager.wait(info["id"], timeout=2)
    assert tool.events == []
    assert contexts[0].event.sid == parent.sid
    assert contexts[0].event.agent_session.internal_id == info["id"]


@pytest.mark.anyio
async def test_capacity_check_is_atomic_for_concurrent_spawns(agents):
    manager, sessions, parent, model = agents
    manager.max_agents = 1
    gate = asyncio.Event()

    async def chat(request):
        await gate.wait()
        return LLMResponse("done")

    model.chat.side_effect = chat
    results = await asyncio.gather(
        manager.spawn("one", parent_id=parent.internal_id),
        manager.spawn("two", parent_id=parent.internal_id),
        return_exceptions=True,
    )
    assert len([result for result in results if isinstance(result, dict)]) == 1
    assert len([result for result in results if isinstance(result, RuntimeError)]) == 1
    assert len([session for session in await sessions.get_sessions() if session.kind == "subagent"]) == 1
    gate.set()


@pytest.mark.anyio
async def test_native_tools_bind_the_caller_and_inherit_actual_request_tools(agents, tmp_path):

    from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
    from core.config.config_loader import KiraConfig
    from core.plugin.builtin_plugins.subagents.main import SubAgentsPlugin
    from core.provider import LLMRequest

    manager, sessions, parent, model = agents
    tool = RecordingTool()
    config = dict.__new__(KiraConfig)
    config.update({"bot_config": {"agent": {"max_tool_loop": 2}}})
    registry = Mock(build_tool_set=Mock(return_value=ToolSet()))
    ctx = SimpleNamespace(
        session_mgr=sessions,
        subagent_mgr=manager,
        tool_mgr=registry,
        mcp_mgr=None,
        config=config,
    )
    request = LLMRequest(tool_set=ToolSet([tool]))
    plugin = SubAgentsPlugin(ctx, {})
    event = SimpleNamespace(session=parent)
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    await plugin.inject_tools(event, request)
    assert request.tool_set.tools == [tool]
    preset = await manager.presets.save(SubAgentPreset(
        name="Default",
        instruction_source="custom",
    ))
    await plugin.inject_tools(event, request)
    schemas = request.tool_set.to_list()
    controls = schemas[-len(SUBAGENT_TOOL_NAMES):]
    assert {tool["function"]["name"] for tool in controls} == SUBAGENT_TOOL_NAMES
    for tool in controls:
        function = tool["function"]
        tool_type = type(request.tool_set.get(function["name"]))
        assert tool_type.get_schema() == function
        assert isinstance(function["description"], str) and function["description"]
        assert isinstance(function["parameters"], dict)
        assert function["parameters"]["type"] == "object"
    spawn_schema = next(tool["function"] for tool in controls if tool["function"]["name"] == "spawn_agent")
    assert spawn_schema["parameters"]["required"] == ["task", "preset_name"]
    properties = spawn_schema["parameters"]["properties"]
    assert set(properties) == {"task", "preset_name", "name", "session_retention_hours"}
    assert properties["session_retention_hours"]["type"] == "integer"
    assert properties["session_retention_hours"]["minimum"] == 0
    spawn = request.tool_set.get("spawn_agent")
    with pytest.raises(TypeError, match="preset_name"):
        await spawn.execute(event, task="delegate")
    for invalid in (None, "", " ", preset["id"]):
        with pytest.raises(ValueError, match="preset_name|Unknown subagent preset"):
            await spawn.execute(
                event,
                task="delegate",
                preset_name=invalid,
            )
    for invalid in (-1, True, 1.5, "2"):
        with pytest.raises(ValueError, match="session_retention_hours"):
            await spawn.execute(
                event,
                task="delegate",
                preset_name=preset["name"],
                session_retention_hours=invalid,
            )
    assert await manager.list_agents(caller_id=parent.internal_id) == []
    info = agent_fields(await spawn.execute(
        event,
        task="delegate",
        preset_name=preset["name"],
        session_retention_hours=2,
    ))
    assert request.tool_set.get("wait_agent") is None
    result = await manager.wait(info["id"], timeout=2)
    assert result["status"] == "done"
    child = await sessions.resolve_session(info["id"])
    assert child.data["subagent"]["settings"]["max_steps"] == -1
    registry.build_tool_set.assert_not_called()
    assert [tool.name for tool in model.chat.await_args.args[0].tool_set.tools] == ["record"]
    listed = await request.tool_set.get("list_agents").execute(event)
    assert f"parent_id: {parent.internal_id}" in listed.splitlines()
    await request.tool_set.get("followup_task").execute(event, agent_id=info["id"], message="again")
    await manager.wait(info["id"], timeout=2)
    assert model.chat.await_count == 2
    assert (await sessions.resolve_session(info["id"])).data["subagent"]["session_retention_hours"] == 2


@pytest.mark.anyio
async def test_native_custom_tools_can_select_outside_the_parent_tool_list(agents, tmp_path):

    from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
    from core.config.config_loader import KiraConfig
    from core.plugin.builtin_plugins.subagents.main import SubAgentsPlugin
    from core.provider import LLMRequest

    manager, sessions, parent, model = agents
    tool = RecordingTool()
    config = dict.__new__(KiraConfig)
    config.update({"bot_config": {"agent": {}}})
    ctx = SimpleNamespace(
        session_mgr=sessions,
        subagent_mgr=manager,
        tool_mgr=SimpleNamespace(build_tool_set=lambda: ToolSet([tool])),
        mcp_mgr=None,
        config=config,
    )
    request = LLMRequest(tool_set=ToolSet())
    event = SimpleNamespace(session=parent)
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    preset = await manager.presets.save(SubAgentPreset(
        name="Custom",
        instruction_source="custom",
        tool_mode="custom",
        tools=["record"],
    ))
    await SubAgentsPlugin(ctx, {}).inject_tools(event, request)
    info = agent_fields(await request.tool_set.get("spawn_agent").execute(
        event,
        task="custom",
        preset_name=preset["name"],
    ))
    await manager.wait(info["id"], timeout=2)
    assert [tool.name for tool in model.chat.await_args.args[0].tool_set.tools] == ["record"]
    ctx.mcp_mgr = SimpleNamespace(
        get_tool_server_map=lambda: {"record": "blocked"},
        is_server_allowed=lambda *_: False,
    )
    with pytest.raises(PermissionError):
        await request.tool_set.get("spawn_agent").execute(
            event,
            task="denied",
            preset_name=preset["name"],
        )


@pytest.mark.anyio
@pytest.mark.parametrize("keep_available_tool", [False, True])
@pytest.mark.parametrize("restored", [False, True])
@pytest.mark.parametrize("control_name", ["followup_task", "send_message"])
async def test_custom_preset_skips_unavailable_tools_and_restores_them_when_registered(
    agents, tmp_path, keep_available_tool, restored, control_name,
):
    from core.agent.func_tool_manager import FuncToolManager
    from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
    from core.config import KiraConfig
    from core.plugin.builtin_plugins.subagents.main import SubAgentsPlugin
    from core.provider import LLMRequest

    class AvailableTool(RecordingTool):
        name = "available"

    manager, sessions, parent, model = agents
    registry = FuncToolManager()
    selected_tool = RecordingTool()
    registry.tool_set.add(selected_tool, AvailableTool())
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    names = ["record", "available"] if keep_available_tool else ["record"]
    preset = await manager.presets.save(SubAgentPreset(
        name="Custom",
        instruction_source="custom",
        tool_mode="custom",
        tools=names,
    ))
    ctx = SimpleNamespace(
        config=dict.__new__(KiraConfig),
        session_mgr=sessions,
        subagent_mgr=manager,
        tool_mgr=registry,
        mcp_mgr=None,
    )
    plugin = SubAgentsPlugin(ctx, {})
    event = SimpleNamespace(session=parent)
    expected = {"available"} if keep_available_tool else set()

    registry.unregister_tool("record")
    request = LLMRequest(tool_set=registry.build_tool_set())
    await plugin.inject_tools(event, request)
    info = agent_fields(await request.tool_set.get("spawn_agent").execute(
        event, task="start with a disabled plugin", preset_name=preset["name"],
    ))
    assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
    sent = model.chat.await_args.args[0]
    assert {tool["function"]["name"] for tool in sent.tools} == expected
    assert sent.tool_choice == ("auto" if expected else "none")

    for enabled in (True, False):
        if enabled:
            registry.tool_set.add(selected_tool)
        else:
            registry.unregister_tool("record")
        if restored:
            manager._agents.clear()
        request = LLMRequest(tool_set=registry.build_tool_set())
        await plugin.inject_tools(event, request)
        await request.tool_set.get(control_name).execute(
            event, agent_id=info["id"], message="continue after toggling the plugin",
        )
        assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
        sent = model.chat.await_args.args[0]
        active = expected | {"record"} if enabled else expected
        assert {tool["function"]["name"] for tool in sent.tools} == active
        assert sent.tool_choice == ("auto" if active else "none")
        child = await sessions.resolve_session(info["id"])
        assert child.data["subagent"]["settings"]["tool_names"] == names
        assert set(child.data["subagent"]["resolved_tools"]) == active

    assert manager.presets.get(preset["id"]).tools == names
    assert model.chat.await_count == 3


@pytest.mark.anyio
async def test_custom_tools_respect_agent_plugin_enabled_tools(agents, tmp_path, monkeypatch):
    from core.agent.func_tool_manager import FuncToolManager
    from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
    from core.config import KiraConfig
    from core.plugin.builtin_plugins.agent import main as agent_main
    from core.plugin.builtin_plugins.subagents.main import SubAgentsPlugin
    from core.provider import LLMRequest

    monkeypatch.setattr(agent_main, "get_config_path", lambda: tmp_path)
    manager, sessions, parent, model = agents
    registry = FuncToolManager()
    agent_names = ("exec", "manage_background_exec", "read_file")
    registry.tool_set.add(RecordingTool())
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    preset = await manager.presets.save(SubAgentPreset(
        name="CustomAgent", instruction_source="custom", tool_mode="custom", tools=[*agent_names, "record"],
    ))
    async def configure(enabled):
        for name in agent_names:
            registry.unregister_tool(name)
        plugin = agent_main.AgentPlugin(
            SimpleNamespace(register_tool=registry.tool_set.add),
            {"tools": {"enabled_tools": enabled}, "exec_access": {"session_list": [parent.sid]}},
        )
        await plugin.initialize()
        assert plugin._is_exec_session_allowed(parent.sid)

    await configure(["read_file"])
    ctx = SimpleNamespace(
        config=dict.__new__(KiraConfig), session_mgr=sessions, subagent_mgr=manager, tool_mgr=registry,
        mcp_mgr=None,
    )
    plugin, event = SubAgentsPlugin(ctx, {}), SimpleNamespace(session=parent, sid=parent.sid)

    async def run_turn(control, **kwargs):
        req = LLMRequest(tool_set=ToolSet([registry.tool_set.get(n) for n in agent_names if n in registry.tool_set]))
        await plugin.inject_tools(event, req)
        info = agent_fields(await req.tool_set.get(control).execute(event, **kwargs))
        assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
        return info, {t["function"]["name"] for t in model.chat.await_args.args[0].tools}

    info, tools = await run_turn("spawn_agent", task="run", preset_name=preset["name"])
    assert tools == {"read_file", "record"}
    await configure(["read_file", "exec"])
    old_request = LLMRequest(tool_set=registry.build_tool_set())
    await plugin.inject_tools(event, old_request)
    manager._agents.clear()
    _, tools = await run_turn("followup_task", agent_id=info["id"], message="enabled")
    assert tools == {*agent_names, "record"}
    await configure(["read_file"])
    _, tools = await run_turn("send_message", agent_id=info["id"], message="disabled")
    assert tools == {"read_file", "record"}
    selected = old_request.tool_set.get("spawn_agent")._custom_tools(["exec", "read_file"])
    assert selected.tools == [registry.tool_set.get("read_file")]


@pytest.mark.anyio
@pytest.mark.parametrize("persona_id", [None, "reviewer"])
@pytest.mark.parametrize("instruction_source", ["persona", "mixed"])
async def test_preset_persona_follows_edits_for_existing_and_restored_agents(
    agents, tmp_path, persona_id, instruction_source,
):

    from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
    from core.config import KiraConfig
    from core.persona.model import PersonaInfo
    from core.plugin.builtin_plugins.subagents.tools import SpawnAgentTool

    manager, sessions, parent, model = agents
    personas = manager.persona_manager
    await personas.create_persona(PersonaInfo(id="active", name="Active", content="Active persona"))
    await personas.create_persona(PersonaInfo(id="reviewer", name="Reviewer", content="Review persona"))
    await personas.set_active_persona("active")
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    instruction = "Focus on regressions"
    expected_instruction = instruction if instruction_source == "mixed" else ""
    suffix = (f"\n\n{expected_instruction}" if expected_instruction else "") + "\n\n" + build_workspace_prompt(parent.sid)
    preset = await manager.presets.save(SubAgentPreset(
        name="Persona agent",
        instruction_source=instruction_source,
        persona_id=persona_id,
        instruction=instruction,
    ))
    tool = SpawnAgentTool(
        ctx=SimpleNamespace(
            config=dict.__new__(KiraConfig),
            session_mgr=sessions,
            subagent_mgr=manager,
            persona_mgr=personas,
        ),
        source=parent,
        parent_tools=ToolSet(),
    )
    async def spawn():
        info = agent_fields(await tool.execute(
            None,
            task="inspect",
            preset_name=preset["name"],
        ))
        await manager.wait(info["id"], timeout=2)
        return info

    first = await spawn()
    original = "Review persona" if persona_id else "Active persona"
    assert model.chat.await_args.args[0].messages[0].content == original + suffix
    child = await sessions.resolve_session(first["id"])
    settings = child.data["subagent"]["settings"]
    assert settings["instruction_source"] == instruction_source
    assert settings["persona_id"] == persona_id
    assert settings["instruction"] == expected_instruction
    await personas.update_persona(PersonaInfo(
        id=persona_id or "active",
        content="Updated persona",
    ))
    second = await spawn()
    assert model.chat.await_args.args[0].messages[0].content == "Updated persona" + suffix
    assert second["id"] != first["id"]
    await manager.followup(first["id"], "continue", caller_id=parent.internal_id)
    await manager.wait(first["id"], timeout=2)
    assert model.chat.await_args.args[0].messages[0].content == "Updated persona" + suffix
    assert sum(message.role == "system" for message in model.chat.await_args.args[0].messages) == 1
    manager._agents.clear()
    await personas.update_persona(PersonaInfo(
        id=persona_id or "active",
        content="Updated again after restoration",
    ))
    await manager.followup(first["id"], "continue", caller_id=parent.internal_id)
    await manager.wait(first["id"], timeout=2)
    assert model.chat.await_args.args[0].messages[0].content == "Updated again after restoration" + suffix
    assert sum(message.role == "system" for message in model.chat.await_args.args[0].messages) == 1
    if persona_id is None:
        await personas.set_active_persona("reviewer")
        await manager.followup(first["id"], "active persona changed", caller_id=parent.internal_id)
        await manager.wait(first["id"], timeout=2)
        assert model.chat.await_args.args[0].messages[0].content == "Review persona" + suffix
    if persona_id:
        await personas.delete_persona(persona_id)
    else:
        async with sessions.db.db.engine.begin() as connection:
            await connection.execute(text("UPDATE personas SET is_active = 0"))
    before = model.chat.await_count
    await manager.followup(first["id"], "missing persona", caller_id=parent.internal_id)
    failure = await manager.wait(first["id"], timeout=2)
    assert failure["status"] == "error"
    assert "persona is unavailable" in failure["error"]
    assert model.chat.await_count == before


@pytest.mark.anyio
@pytest.mark.parametrize("boundary", ["tool", "provider_failover"])
async def test_persona_refreshes_between_calls_without_mutating_inflight_messages(agents, boundary):
    from httpx import Request
    from openai import APIConnectionError

    from core.persona.model import PersonaInfo

    manager, _, parent, model = agents
    personas = manager.persona_manager
    await personas.create_persona(PersonaInfo(id="live", name="Live", content="Original persona"))
    seen = []

    async def edit_persona():
        await personas.update_persona(PersonaInfo(id="live", content="Changed persona"))

    class EditPersonaTool(RecordingTool):
        async def execute(self, event):
            await edit_persona()
            return "changed"

    async def first_call(request):
        seen.append(request.messages[0])
        if boundary == "provider_failover":
            await edit_persona()
            raise APIConnectionError(request=Request("POST", "https://example.test"))
        return LLMResponse("", tool_calls=[{
            "id": "edit",
            "function": {"name": "record", "arguments": "{}"},
        }])

    async def next_call(request):
        seen.append(request.messages[0])
        return LLMResponse("done")

    if boundary == "tool":
        calls = iter([first_call, next_call])

        async def chat(request):
            return await next(calls)(request)

        model.chat.side_effect = chat
        models = [model]
    else:
        model.chat.side_effect = first_call
        fallback = SimpleNamespace(model=model.model, chat=AsyncMock(side_effect=next_call))
        models = [model, fallback]
    info = await manager.spawn(
        "task",
        parent_id=parent.internal_id,
        config=SubAgentConfig(
            instruction_source="persona",
            persona_id="live",
        ),
        parent_tools=ToolSet([EditPersonaTool()]),
        model_group=models,
    )
    result = await manager.wait(info["id"], timeout=2)
    assert result["status"] == "done"
    assert [message.content for message in seen] == [text + "\n\n" + build_workspace_prompt(parent.sid) for text in ("Original persona", "Changed persona")]
    assert seen[0] is not seen[1]
    context = manager._agents[info["id"]].executor.context
    assert sum(message.role == "system" for message in context.messages) == 1
    assert not any(message.role == "system" for message in context.new_messages)


@pytest.mark.anyio
async def test_native_preset_discovery_and_spawn_use_saved_settings(agents, tmp_path):

    from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
    from core.config import KiraConfig
    from core.plugin.builtin_plugins.subagents.main import SubAgentsPlugin
    from core.provider import LLMRequest

    manager, sessions, parent, model = agents
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    preset = await manager.presets.save(SubAgentPreset(
        instruction_source="custom",
        name="Reviewer",
        description="Inspect performance",
        instruction="Focus only on performance",
        max_steps=2,
        tool_mode="exclude",
        tools=["record"],
    ))
    await manager.presets.save(SubAgentPreset(
        instruction_source="custom",
        name="Hidden",
        enabled=False,
    ))
    config = dict.__new__(KiraConfig)
    request = LLMRequest(tool_set=ToolSet([RecordingTool()]))
    ctx = SimpleNamespace(
        config=config,
        session_mgr=sessions,
        subagent_mgr=manager,
    )
    plugin = SubAgentsPlugin(ctx, {})
    event = _source_batch(parent, ["text"])
    await plugin.inject_tools(event, request)
    await plugin.inject_tools(event, request)
    assert not request.system_prompt
    prompt = manager.presets.build_presets_prompt(parent.sid)
    assert not prompt.persist
    assert preset["id"] not in prompt.content
    assert preset["name"] in prompt.content
    assert "Inspect performance" in prompt.content
    assert "Hidden" not in prompt.content
    spawn = request.tool_set.get("spawn_agent")
    await manager.presets.replace_scopes({preset["id"]: {"deny": [parent.sid]}})
    blocked_request = LLMRequest(tool_set=ToolSet())
    await plugin.inject_tools(event, blocked_request)
    assert not blocked_request.tool_set.tools
    with pytest.raises(PermissionError, match="not allowed"):
        await spawn.execute(event, task="inspect", preset_name=preset["name"])
    with pytest.raises(PermissionError, match="not allowed"):
        await manager.spawn("inspect", parent_id=parent.internal_id, preset_id=preset["id"])
    await manager.presets.replace_scopes({preset["id"]: {"allow": [parent.sid]}})
    info = agent_fields(await spawn.execute(
        event,
        task="inspect",
        preset_name=preset["name"],
    ))
    await manager.wait(info["id"], timeout=2)
    assert info["title"] == "Reviewer"
    assert manager._agents[info["id"]].executor.context.event.supported_elements == ["text"]
    used_request = model.chat.await_args.args[0]
    assert used_request.messages[0].content == "Focus only on performance" + "\n\n" + build_workspace_prompt(parent.sid)
    assert not used_request.tool_set.tools
    saved = await sessions.resolve_session(info["id"])
    assert saved.data["subagent"]["settings"]["max_steps"] == 2
    await manager.presets.save(SubAgentPreset(
        instruction_source="custom",
        name="Changed",
        instruction="new",
        enabled=False,
    ), preset["id"])
    manager._agents.clear()
    followup_event = _source_batch(parent, ["text", "image"])
    followup_request = LLMRequest(tool_set=ToolSet([RecordingTool()]))
    await plugin.inject_tools(followup_event, followup_request)
    assert {tool.name for tool in followup_request.tool_set.tools} == (
        (SUBAGENT_TOOL_NAMES - {"spawn_agent"}) | {"record"}
    )
    await followup_request.tool_set.get("followup_task").execute(
        followup_event,
        agent_id=info["id"],
        message="again",
    )
    assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
    assert manager._agents[info["id"]].executor.context.event.supported_elements == ["text", "image"]
    assert model.chat.await_args.args[0].messages[0].content == "Focus only on performance" + "\n\n" + build_workspace_prompt(parent.sid)
    await manager.presets.delete(preset["id"])
    await manager.followup(info["id"], "after deletion", caller_id=parent.internal_id)
    result = await manager.wait(info["id"], timeout=2)
    assert result["status"] == "error"
    assert "Subagent preset is unavailable" in result["error"]
    assert model.chat.await_count == 2
    with pytest.raises(ValueError, match="Unknown subagent preset"):
        await spawn.execute(
            event,
            task="missing",
            preset_name=preset["name"],
        )


@pytest.mark.anyio
async def test_management_tools_follow_stored_session_scope_without_presets(agents, tmp_path):
    from core.agent.subagent_presets import SubAgentPresetStore
    from core.plugin.builtin_plugins.subagents.main import SubAgentsPlugin
    from core.provider import LLMRequest

    manager, sessions, parent, _ = agents
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    child = await sessions.create_subagent_session(
        data={"subagent": {"scope_id": parent.internal_id}},
    )
    plugin = SubAgentsPlugin(SimpleNamespace(session_mgr=sessions, subagent_mgr=manager), {})
    caller = Session(parent.adapter_name, parent.session_type, parent.peer_id)
    request = LLMRequest(tool_set=ToolSet())
    await plugin.inject_tools(_source_batch(caller, ["text"]), request)
    assert {tool.name for tool in request.tool_set.tools} == SUBAGENT_TOOL_NAMES - {"spawn_agent"}
    assert [agent["id"] for agent in await manager.list_agents(caller_id=parent.internal_id)] == [child.internal_id]

    other = await sessions.get_session("platform:dm:other", ensure_session=True)
    unrelated_request = LLMRequest(tool_set=ToolSet())
    await plugin.inject_tools(_source_batch(other, ["text"]), unrelated_request)
    assert not unrelated_request.tool_set.tools


@pytest.mark.anyio
@pytest.mark.parametrize(("mode", "tools", "child_names"), [
    ("custom", ["record"], {"record"}),
    ("custom", [], set()),
    ("exclude", ["other"], {"record"}),
    ("inherit", [], {"record", "other"}),
])
async def test_excluding_preset_tools_keeps_them_available_on_spawn_and_followup(
    agents, tmp_path, mode, tools, child_names,
):

    from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
    from core.config import KiraConfig
    from core.plugin.builtin_plugins.subagents.main import SubAgentsPlugin
    from core.provider import LLMRequest

    manager, sessions, parent, model = agents
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    await manager.presets.save(SubAgentPreset(
        name="Worker",
        instruction_source="custom",
        tool_mode=mode,
        tools=tools,
        exclude_tools_from_main=True,
    ))
    class OtherTool(RecordingTool):
        name = "other"

    event = _source_batch(parent, ["text"])
    from core.agent.func_tool_manager import FuncToolManager

    plugin = SubAgentsPlugin(SimpleNamespace(
        config=dict.__new__(KiraConfig),
        session_mgr=sessions,
        subagent_mgr=manager,
        tool_mgr=FuncToolManager(),
        mcp_mgr=None,
    ), {})

    async def build_main_request():
        request = LLMRequest(tool_set=ToolSet([RecordingTool(), OtherTool()]))
        await plugin.inject_tools(event, request)
        assert {tool.name for tool in request.tool_set.tools} == (
            ({"record", "other"} - child_names) | SUBAGENT_TOOL_NAMES
        )
        return request

    request = await build_main_request()
    info = agent_fields(await request.tool_set.get("spawn_agent").execute(
        event, task="first", preset_name="Worker",
    ))
    assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
    assert {tool["function"]["name"] for tool in model.chat.await_args.args[0].tools} == child_names

    request = await build_main_request()
    await request.tool_set.get("followup_task").execute(event, agent_id=info["id"], message="again")
    assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
    assert model.chat.await_count == 2
    assert {tool["function"]["name"] for tool in model.chat.await_args.args[0].tools} == child_names


@pytest.mark.anyio
async def test_native_preset_cannot_bypass_disabled_state_or_custom_tool_permissions(agents, tmp_path):
    from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
    from core.config import KiraConfig
    from core.plugin.builtin_plugins.subagents.tools import SpawnAgentTool

    manager, sessions, parent, model = agents
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    preset = await manager.presets.save(SubAgentPreset(
        instruction_source="custom",
        name="Custom",
        tool_mode="custom",
        tools=["record"],
    ))
    ctx = SimpleNamespace(
        config=dict.__new__(KiraConfig),
        session_mgr=sessions,
        subagent_mgr=manager,
        tool_mgr=SimpleNamespace(build_tool_set=lambda: ToolSet([RecordingTool()])),
        mcp_mgr=SimpleNamespace(
            get_tool_server_map=lambda: {"record": "blocked"},
            is_server_allowed=lambda *_: False,
        ),
    )
    spawn = SpawnAgentTool(
        ctx=ctx,
        source=parent,
        parent_tools=ToolSet(),
    )
    with pytest.raises(PermissionError, match="not allowed"):
        await spawn.execute(
            None,
            task="denied",
            preset_name=preset["name"],
        )
    with pytest.raises(TypeError, match="unexpected keyword argument"):
        await spawn.execute(
            None,
            task="override",
            preset_name=preset["name"],
            tools=[],
        )
    await manager.presets.save(SubAgentPreset(
        instruction_source="custom",
        name=preset["name"],
        enabled=False,
    ), preset["id"])
    with pytest.raises(ValueError, match="disabled"):
        await spawn.execute(
            None,
            task="disabled",
            preset_name=preset["name"],
        )
    assert not await manager.list_agents()
    model.chat.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("restored", [False, True])
async def test_preset_model_is_resolved_for_each_turn_without_persisting_it(agents, tmp_path, restored):

    from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
    from core.config import KiraConfig
    from core.plugin.builtin_plugins.subagents.tools import SpawnAgentTool
    from core.provider import ModelType

    manager, sessions, parent, model = agents
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    preset = await manager.presets.save(SubAgentPreset(
        instruction_source="custom",
        name="Selected model",
        model="test:test",
    ))
    providers = manager.provider_manager
    providers.get_model_client = Mock(return_value=model)
    default = SimpleNamespace(model=model.model, chat=AsyncMock(return_value=LLMResponse("default")))
    providers.get_default_llm = Mock(return_value=default)
    ctx = SimpleNamespace(
        config=dict.__new__(KiraConfig),
        session_mgr=sessions,
        subagent_mgr=manager,
    )
    tool = SpawnAgentTool(
        ctx=ctx,
        source=parent,
        parent_tools=ToolSet(),
    )
    info = agent_fields(await tool.execute(
        None,
        task="first",
        preset_name=preset["name"],
    ))
    await manager.wait(info["id"], timeout=2)
    child = await sessions.resolve_session(info["id"])
    assert child.data["subagent"]["preset_id"] == preset["id"]
    assert "models" not in child.data["subagent"]
    assert preset["id"] not in info.values()
    model.chat.assert_awaited_once()
    providers.get_model_client.assert_called_with("test", "test", ModelType.LLM)
    providers.get_default_llm.assert_not_called()
    await manager.presets.save(SubAgentPreset(
        instruction_source="custom",
        name="Renamed model preset",
    ), preset["id"])
    if restored:
        manager._agents.clear()
        await manager.presets.initialize()
    await manager.followup(info["id"], "resumed", caller_id=parent.internal_id)
    assert (await manager.wait(info["id"], timeout=2))["result"] == "default"
    model.chat.assert_awaited_once()
    default.chat.assert_awaited_once()
    providers.get_default_llm.assert_called_once_with()
    assert "models" not in (await sessions.resolve_session(info["id"])).data["subagent"]


@pytest.mark.anyio
async def test_queued_subagent_turn_reads_model_changes_after_submission(agents, tmp_path):
    from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
    from core.provider import ModelType

    manager, _, parent, model = agents
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    preset = await manager.presets.save(SubAgentPreset(name="Live model"))
    replacement = SimpleNamespace(model=model.model, chat=AsyncMock(return_value=LLMResponse("replacement")))
    manager.provider_manager.get_model_client = Mock(return_value=replacement)
    entered, release = asyncio.Event(), asyncio.Event()

    async def chat(request):
        entered.set()
        await release.wait()
        return LLMResponse("original")

    model.chat.side_effect = chat
    info = await manager.spawn(
        "first",
        parent_id=parent.internal_id,
        preset_id=preset["id"],
    )
    await asyncio.wait_for(entered.wait(), 2)
    await manager.followup(info["id"], "second")
    await manager.presets.save(SubAgentPreset(
        name=preset["name"],
        model="provider:replacement",
    ), preset["id"])
    release.set()
    result = await manager.wait(info["id"], timeout=2)
    assert result["turn"] == 2 and result["result"] == "replacement"
    model.chat.assert_awaited_once()
    replacement.chat.assert_awaited_once()
    manager.provider_manager.get_model_client.assert_called_once_with("provider", "replacement", ModelType.LLM)


@pytest.mark.anyio
@pytest.mark.parametrize("unavailable", [None, ValueError("Provider is disabled")])
async def test_unavailable_preset_model_does_not_silently_use_the_default(agents, tmp_path, unavailable):
    from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
    from core.config import KiraConfig
    from core.plugin.builtin_plugins.subagents.tools import SpawnAgentTool

    manager, sessions, parent, model = agents
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    preset = await manager.presets.save(SubAgentPreset(
        instruction_source="custom",
        name="Unavailable",
        model="provider:missing",
    ))
    providers = manager.provider_manager
    providers.get_model_client = Mock(
        return_value=None,
        side_effect=unavailable,
    )
    providers.get_default_llm = Mock(return_value=model)
    tool = SpawnAgentTool(
        ctx=SimpleNamespace(
            config=dict.__new__(KiraConfig),
            session_mgr=sessions,
            subagent_mgr=manager,
        ),
        source=parent,
        parent_tools=ToolSet(),
    )
    with pytest.raises(ValueError, match="disabled|unavailable"):
        await tool.execute(
            None,
            task="unavailable",
            preset_name=preset["name"],
        )
    providers.get_default_llm.assert_not_called()
    assert not await manager.list_agents()


@pytest.mark.anyio
async def test_archive_records_link_to_child_memory_and_usage_is_recorded(agents):
    manager, _, parent, _ = agents
    info = await manager.spawn("input", parent_id=parent.internal_id)
    await manager.wait(info["id"], timeout=2)
    page = await manager.message_history.list_messages(info["sid"])
    assert {message.direction for message in page.messages} == {"incoming", "outgoing"}
    for message in page.messages:
        assert message.platform == "subagent"
        linked = await manager.message_history.get_linked_memory(message)
        assert linked["content"] in {"input", "result"}


@pytest.mark.anyio
@pytest.mark.parametrize(("content", "archived_text"), [
    ({"task": "检查"}, '{"task": "检查"}'),
    ({"type": "text", "text": "check"}, "check"),
    ([{"type": "image_url", "image_url": {}}], None),
])
async def test_archive_content_conversion_preserves_completion_notice(agents, content, archived_text):
    manager, sessions, parent, _ = agents
    info = await manager.spawn(
        OpenAIMessage(role="user", content=content),
        parent_id=parent.internal_id,
    )
    result = await manager.wait(info["id"], timeout=2)

    assert result["status"] == "done"
    manager.event_bus.publish.assert_awaited_once()
    assert manager.event_bus.publish.await_args.args[0].payload == result
    saved = await sessions.resolve_session(info["id"])
    assert saved.content[0][0]["content"] == content
    page = await manager.message_history.list_messages(info["sid"])
    archived = {message.direction: message.chain[0].text for message in page.messages}
    assert archived["outgoing"] == "result"
    assert archived.get("incoming") == archived_text


@pytest.mark.anyio
async def test_resume_uses_default_for_ephemeral_model_and_requires_reauthorized_tools(agents):
    manager, sessions, parent, model = agents
    tool = RecordingTool()
    info = await manager.spawn(
        "first",
        parent_id=parent.internal_id,
        model_group=[model],
        config=SubAgentConfig(tool_mode="custom", tool_names=("record",)),
        tools=ToolSet([tool]),
    )
    await manager.wait(info["id"], timeout=2)
    child = await sessions.resolve_session(info["id"])
    assert "models" not in child.data["subagent"]
    assert "preset_id" not in child.data["subagent"]
    default = SimpleNamespace(model=model.model, chat=AsyncMock(return_value=LLMResponse("default")))
    provider = SimpleNamespace(
        get_model_client=Mock(return_value=model),
        get_default_llm=Mock(return_value=default),
    )
    restored = SubAgentManager(
        sessions,
        provider,
        message_history=manager.message_history,
        event_bus=manager.event_bus,
    )
    try:
        with pytest.raises(ValueError, match="tool set"):
            await restored.followup(info["id"], "missing tools")
        await restored.followup(info["id"], "second", tools=ToolSet([tool]))
        assert (await restored.wait(info["id"], timeout=2))["result"] == "default"
        provider.get_model_client.assert_not_called()
        provider.get_default_llm.assert_called_once_with()
        assert len((await sessions.resolve_session(info["id"])).content) == 2
    finally:
        await restored.shutdown(timeout=0)


@pytest.mark.anyio
async def test_event_bus_uses_child_target_instead_of_permission_sid(agents):
    from core.event_bus import EventBus

    manager, sessions, parent, _ = agents
    info = await manager.spawn("first", parent_id=parent.internal_id)
    await manager.wait(info["id"], timeout=2)
    child = await sessions.resolve_session(info["id"])
    router = MessageRouter(sessions)
    router.register_route(SubAgentRoute(manager))
    bus = EventBus(Mock(), asyncio.Queue())
    im_handler = AsyncMock()
    bus.subscribe(KiraMessageBatchEvent, im_handler)
    bus.subscribe(SubAgentEvent, router.handle_event)
    event = SubAgentEvent(session=parent, agent_session=child, source_session=parent, content="next")
    await bus.publish(event)
    await bus._process_event(bus.event_queue.get_nowait())
    await manager.wait(info["id"], timeout=2)
    im_handler.assert_not_awaited()
    assert event.sid == parent.sid
    assert len((await sessions.resolve_session(info["id"])).content) == 2


@pytest.mark.anyio
async def test_new_turn_recomputes_tool_choice_when_inherited_tools_change(agents):
    manager, _, parent, model = agents
    info = await manager.spawn("no tools", parent_id=parent.internal_id)
    await manager.wait(info["id"], timeout=2)
    await manager.followup(info["id"], "tools available", parent_tools=ToolSet([RecordingTool()]))
    await manager.wait(info["id"], timeout=2)
    assert model.chat.await_args.args[0].tool_choice == "auto"


@pytest.mark.anyio
async def test_forged_session_snapshot_does_not_bypass_owner_check(agents):
    from dataclasses import replace

    manager, sessions, parent, _ = agents
    other = await sessions.get_session("platform:dm:other", ensure_session=True)
    info = await manager.spawn("task", parent_id=other.internal_id)
    await manager.wait(info["id"], timeout=2)
    child = await sessions.resolve_session(info["id"])
    forged = replace(child, parent_id=parent.internal_id, data={"subagent": {"scope_id": parent.internal_id}})
    with pytest.raises(PermissionError):
        await manager.get(forged, caller_id=parent.internal_id)


@pytest.mark.anyio
async def test_startup_preserves_malformed_legacy_im_data_and_marks_unfinished_children(agents):
    manager, sessions, parent, model = agents
    await sessions.db.save_chat_session("platform:dm:legacy", data=["original malformed data"])
    child = await sessions.create_subagent_session(
        parent_id=parent.internal_id,
        data={"subagent": {"status": "running"}},
    )
    await manager.initialize()
    assert (await sessions.resolve_session(child.internal_id)).data["subagent"]["status"] == "interrupted"
    assert (await sessions.db.get_chat_session("platform:dm:legacy"))["data"] == ["original malformed data"]
    model.chat.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("failed", [False, True])
async def test_completed_turn_publishes_persisted_result_for_parent(agents, failed):
    manager, sessions, parent, model = agents
    if failed:
        model.chat.side_effect = ValueError("complete failure details")
    info = await manager.spawn("task", parent_id=parent.internal_id)
    result = await manager.wait(info["id"], timeout=2)
    manager.event_bus.publish.assert_awaited_once()
    event = manager.event_bus.publish.await_args.args[0]
    assert event.event_name == SUBAGENT_COMPLETED_EVENT
    assert event.source_plugin == "subagents"
    assert event.payload == result
    saved = await sessions.resolve_session(info["id"])
    assert saved.content
    assert saved.data["subagent"]["status"] == result["status"]
    assert result["status"] == ("error" if failed else "done")
    if failed:
        assert "complete failure details" in event.payload["error"]
    else:
        assert event.payload["result"] == "result"
        await manager.followup(info["id"], "next task")
        await manager.wait(info["id"], timeout=2)
        assert manager.event_bus.publish.await_count == 2
        assert [call.args[0].payload["turn"] for call in manager.event_bus.publish.await_args_list] == [1, 2]


@pytest.mark.anyio
async def test_root_agent_does_not_notify_its_permission_session(agents):
    manager, _, parent, _ = agents
    info = await manager.spawn("independent task", permission_session=parent, source="user")
    assert (await manager.wait(info["id"], timeout=2))["status"] == "done"
    manager.event_bus.publish.assert_not_awaited()


@pytest.mark.anyio
async def test_completion_notice_reaches_parent_through_event_bus_and_router(agents, monkeypatch):
    from core.chat.im_message_route import IMMessageRoute
    from core.chat.message_utils import KiraMessageEvent
    from core.event_bus import EventBus
    from core.plugin.builtin_plugins.subagents.main import SubAgentsPlugin
    from core.plugin.handlers import EventType, event_handler_reg
    from core.plugin.plugin_context import PluginContext

    manager, sessions, parent, _ = agents
    bus = EventBus(Mock(), asyncio.Queue())
    manager.event_bus = bus
    adapter = SimpleNamespace(
        info=SimpleNamespace(name="platform", platform="platform"),
        config={"self_id": "bot"},
        get_capability=Mock(side_effect=ValueError("No IM metadata")),
    )
    ctx = object.__new__(PluginContext)
    ctx.session_mgr = sessions
    ctx.adapter_mgr = SimpleNamespace(get_adapter=lambda name: adapter)
    ctx.event_bus = bus
    plugin = SubAgentsPlugin(ctx, {})
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(handler=plugin.notify_parent, exec_handler=plugin.notify_parent)]
        if event_type == EventType.ON_CUSTOM_EVENT else []
    ))
    workflow = SimpleNamespace(handle_event=AsyncMock())
    router = MessageRouter(sessions)
    router.register_route(IMMessageRoute(Mock(), ctx.adapter_mgr, workflow))
    bus.subscribe(KiraMessageEvent, router.handle_event)
    info = await manager.spawn("task", parent_id=parent.internal_id)
    await manager.wait(info["id"], timeout=2)
    await bus._process_event(bus.event_queue.get_nowait())
    assert bus.event_queue.qsize() == 1
    notice = bus.event_queue.get_nowait()
    assert isinstance(notice, KiraMessageEvent)
    assert notice.session.internal_id == parent.internal_id
    assert notice.is_notice and notice.is_mentioned
    assert info["id"] in notice.message_repr
    assert "result" in notice.message_repr
    await bus._process_event(notice)
    workflow.handle_event.assert_awaited_once_with(notice)
    assert bus.event_queue.empty()


@pytest.mark.anyio
async def test_pending_notice_is_ignored_after_parent_deletion(agents):
    from core.plugin.builtin_plugins.subagents.main import SubAgentsPlugin

    manager, sessions, parent, _ = agents
    info = await manager.spawn("task", parent_id=parent.internal_id)
    await manager.wait(info["id"], timeout=2)
    event = manager.event_bus.publish.await_args.args[0]
    await sessions.delete_session(parent.sid)
    ctx = SimpleNamespace(session_mgr=sessions, publish_notice=AsyncMock())
    await SubAgentsPlugin(ctx, {}).notify_parent(event)
    ctx.publish_notice.assert_not_awaited()


@pytest.mark.anyio
async def test_notice_failure_preserves_completed_state_and_result(agents):
    manager, sessions, parent, _ = agents
    manager.event_bus.publish.side_effect = RuntimeError("notice queue failed")
    info = await manager.spawn("task", parent_id=parent.internal_id)
    result = await manager.wait(info["id"], timeout=2)
    assert result["status"] == "done" and result["result"] == "result"
    assert (await sessions.resolve_session(info["id"])).data["subagent"]["status"] == "done"


@pytest.mark.anyio
async def test_subagent_default_has_no_step_limit_and_restores_it_for_followups(agents):
    manager, sessions, parent, model = agents
    tool = RecordingTool()
    model.chat.side_effect = [
        LLMResponse("", tool_calls=[{
            "id": f"call-{index}",
            "function": {"name": "record", "arguments": "{}"},
        }]) for index in range(7)
    ] + [LLMResponse("complete"), LLMResponse("follow-up complete")]
    assert SubAgentConfig().execution.max_steps == -1
    assert AgentExecutionConfig().max_steps == 5
    info = await manager.spawn(
        "task",
        parent_id=parent.internal_id,
        parent_tools=ToolSet([tool]),
    )
    result = await manager.wait(info["id"], timeout=2)
    assert result["status"] == "done"
    assert result["step_index"] == 8
    assert len(tool.events) == 7
    manager._agents.clear()
    await manager.followup(
        info["id"],
        "another task",
        caller_id=parent.internal_id,
        parent_tools=ToolSet([tool]),
    )
    result = await manager.wait(info["id"], timeout=2)
    assert result["result"] == "follow-up complete"
    child = await sessions.resolve_session(info["id"])
    assert child.data["subagent"]["settings"]["max_steps"] == -1
    assert result["step_index"] == 1


@pytest.mark.anyio
async def test_native_spawn_accepts_preset_step_limits_above_fifty(agents, tmp_path):

    from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
    from core.config import KiraConfig
    from core.plugin.builtin_plugins.subagents.tools import SpawnAgentTool

    manager, sessions, parent, _ = agents
    manager.presets = SubAgentPresetStore(tmp_path / "presets.json")
    tool = SpawnAgentTool(
        ctx=SimpleNamespace(
            config=dict.__new__(KiraConfig),
            session_mgr=sessions,
            subagent_mgr=manager,
        ),
        source=parent,
        parent_tools=ToolSet(),
    )
    preset = await manager.presets.save(SubAgentPreset(
        instruction_source="custom",
        name="Long task",
        max_steps=100,
    ))
    info = agent_fields(await tool.execute(
        None,
        task="task",
        preset_name=preset["name"],
    ))
    await manager.wait(info["id"], timeout=2)
    child = await sessions.resolve_session(info["id"])
    assert child.data["subagent"]["settings"]["max_steps"] == 100


@pytest.mark.anyio
async def test_user_input_does_not_notify_parent_and_restored_agent_input_does(agents):
    manager, sessions, parent, _ = agents
    original = OpenAIMessage(role="user", content="direct input", _extra={"custom": "kept"})
    info = await manager.spawn(original, parent_id=parent.internal_id, source="user")
    await manager.wait(info["id"], timeout=2)
    manager.event_bus.publish.assert_not_awaited()
    saved = await sessions.resolve_session(info["id"])
    message = saved.content[0][0]
    assert original.extra == {"custom": "kept"}
    assert message["_extra"]["custom"] == "kept"
    assert message["_extra"]["subagent_input"] == {"source": "user"}
    assert message["_extra"]["subagent_turn"] == 1
    identity = message["_extra"]["llm_message_id"]
    manager._agents.clear()
    await manager.followup(info["id"], "agent followup", caller_id=parent.internal_id)
    await manager.wait(info["id"], timeout=2)
    manager.event_bus.publish.assert_awaited_once()
    saved = await sessions.resolve_session(info["id"])
    assert saved.content[0][0]["_extra"]["llm_message_id"] == identity
    assert saved.content[1][0]["_extra"]["subagent_turn"] == 2
    assert saved.content[1][0]["_extra"]["subagent_input"]["source"] == "agent"


@pytest.mark.anyio
@pytest.mark.parametrize("first_source", ["agent", "user"])
async def test_mixed_input_sources_preserve_steering_and_queue_notifications(agents, first_source):
    manager, sessions, parent, model = agents
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def chat(request):
        nonlocal calls
        calls += 1
        assert all("_extra" not in message.to_dict() for message in request.messages)
        if calls == 1:
            entered.set()
            await release.wait()
        return LLMResponse("result")

    model.chat.side_effect = chat
    info = await manager.spawn("initial", parent_id=parent.internal_id, source=first_source)
    await asyncio.wait_for(entered.wait(), 2)
    other_source = "user" if first_source == "agent" else "agent"
    await manager.followup(info["id"], "steering", source=other_source, steer=True, caller_id=parent.internal_id)
    await manager.followup(info["id"], "queued", source="user", caller_id=parent.internal_id)
    release.set()
    result = await manager.wait(info["id"], timeout=2)
    assert result["turn"] == 2
    manager.event_bus.publish.assert_awaited_once()
    assert manager.event_bus.publish.await_args.args[0].payload["turn"] == 1
    saved = await sessions.resolve_session(info["id"])
    inputs = [message for chunk in saved.content for message in chunk if message["role"] == "user"]
    assert [message["_extra"]["subagent_input"]["source"] for message in inputs] == [first_source, other_source, "user"]
    assert [message["_extra"]["subagent_turn"] for message in inputs] == [1, 1, 2]
    assert len({message["_extra"]["llm_message_id"] for message in inputs}) == 3


@pytest.mark.anyio
async def test_user_created_root_agent_can_notify_agent_followup_source(agents):
    from core.plugin.builtin_plugins.subagents.main import SubAgentsPlugin

    manager, sessions, parent, _ = agents
    info = await manager.spawn("user task", permission_session=parent, source="user")
    await manager.wait(info["id"], timeout=2)
    manager.event_bus.publish.assert_not_awaited()
    await manager.followup(info["id"], "user followup", source="user")
    await manager.wait(info["id"], timeout=2)
    manager.event_bus.publish.assert_not_awaited()
    saved = await sessions.resolve_session(info["id"])
    assert saved.content[1][0]["_extra"]["subagent_input"] == {"source": "user"}
    await manager.followup(info["id"], "agent task", caller_id=parent.internal_id)
    await manager.wait(info["id"], timeout=2)
    event = manager.event_bus.publish.await_args.args[0]
    assert event.payload["parent_id"] is None
    ctx = SimpleNamespace(session_mgr=sessions, publish_notice=AsyncMock())
    await SubAgentsPlugin(ctx, {}).notify_parent(event)
    assert ctx.publish_notice.await_args.args[0] == parent.internal_id
